# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Opt-in photon transport checks, run inside Blender on CPU or OptiX.

Examples:
  blender -b --factory-startup --python-exit-code 1 \
      --python cycles_photon_caustics_transport.py -- \
      --case sun --device CPU --output-dir /tmp/photon-sun
  blender -b --factory-startup --python-exit-code 1 \
      --python cycles_photon_caustics_transport.py -- \
      --case mirror --device OPTIX --output-dir /tmp/photon-mirror

The Sun case compares a finite-angle light against high-sample ordinary path tracing
with MNEE disabled for that light. Its 5% criterion measures whole-image energy, NOT
integrated caustic-region flux or pointwise reconstruction accuracy.

The mirror case measures the gain in pixels whose primary rays first hit a mirror.
It checks that a camera-side specular bounce can reach a photon-lit receiver; a
screen-space overlay on primary receivers alone would not pass this check.

Both cases create their own scene and save a PHOTON .blend, scene-linear EXRs,
display PNGs, and report.json. They do not change the default light camera visibility.
Timing includes initialization/JIT and is not a performance comparison.
"""

import argparse
import importlib.util
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np


def load_scene_helpers():
    """Load the sibling test regardless of Blender's current working directory."""
    path = Path(__file__).resolve().with_name('cycles_photon_caustics.py')
    spec = importlib.util.spec_from_file_location('cycles_photon_caustics_scene_helpers', path)
    if spec is None or spec.loader is None:
        raise RuntimeError('Cannot load photon-caustics scene helpers: ' + str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('must be greater than zero')
    return number


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('sun', 'mirror'), required=True)
    parser.add_argument('--device', choices=('CPU', 'OPTIX'), default='OPTIX')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--samples', type=positive_int, default=64)
    parser.add_argument('--photons', type=positive_int, default=131072)
    parser.add_argument('--resolution', type=positive_int, default=128)
    parser.add_argument('--reference-samples', type=positive_int, default=16384,
                        help='Pure-PT Sun reference samples; mirror control uses --samples')
    return parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])


def enable_photons(scene, args):
    if not hasattr(scene.cycles, 'caustics_method'):
        raise RuntimeError('Photon caustics RNA is not installed in this Blender')
    scene.cycles.caustics_method = 'PHOTON'
    scene.cycles.photon_caustics_count = args.photons
    scene.cycles.photon_caustics_radius = 0.08
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir / 'photon_scene.blend'))


def sun_case(test, args, scene, light, report):
    enable_photons(scene, args)
    photon, report['cases']['photon'] = test.render_case(scene, args.output_dir, 'photon')

    # Ordinary PT reference: merely choosing the native mode would still run MNEE.
    scene.cycles.caustics_method = 'MNEE'
    light.cycles.is_caustics_light = False
    scene.cycles.samples = args.reference_samples
    reference, report['cases']['pure_pt'] = test.render_case(scene, args.output_dir, 'pure_pt')

    reference_energy = float(reference.sum(dtype=np.float64))
    difference = float(photon.sum(dtype=np.float64) / reference_energy - 1.0)
    report['reference_samples'] = args.reference_samples
    report['relative_energy_difference'] = difference
    report['relative_l1'] = float(
        np.abs(photon - reference).sum(dtype=np.float64) /
        np.abs(reference).sum(dtype=np.float64))
    report['measurement_scope'] = (
        'Whole-image scene-linear RGB sum; not a caustic ROI total-flux certification. '
        'The fixed-radius estimate can blur peaks while preserving a similar image sum.')
    report['check'] = {'absolute_relative_energy_difference_less_than': 0.05}
    if not math.isfinite(difference) or abs(difference) >= 0.05:
        return 'Whole-image Sun energy differs from pure PT by at least 5%: ' + str(difference)
    return None


def primary_mirror_mask(scene, mirror):
    """Geometrically classify orthographic primary pixel centers, in image pixel order."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    camera = scene.camera
    matrix = camera.matrix_world
    direction = matrix.to_quaternion() @ Vector((0, 0, -1))
    width = scene.render.resolution_x * scene.render.resolution_percentage // 100
    height = scene.render.resolution_y * scene.render.resolution_percentage // 100
    frame = camera.data.view_frame(scene=scene)
    xmin = min(corner.x for corner in frame)
    xmax = max(corner.x for corner in frame)
    ymin = min(corner.y for corner in frame)
    ymax = max(corner.y for corner in frame)
    mask = np.zeros(width * height, dtype=bool)
    for y in range(height):
        for x in range(width):
            local = Vector((xmin + (x + 0.5) / width * (xmax - xmin),
                            ymin + (y + 0.5) / height * (ymax - ymin), 0))
            hit, _, _, _, obj, _ = scene.ray_cast(depsgraph, matrix @ local, direction)
            mask[y * width + x] = hit and obj.original == mirror
    return mask


def mirror_case(test, args, scene, receiver, report):
    bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 1.5, 3), rotation=(math.pi / 2, 0, 0))
    mirror = bpy.context.object
    mirror.name = 'Camera Side Mirror'
    mirror.data.materials.append(test.material('Mirror', 'ShaderNodeBsdfAnisotropic', (1, 1, 1)))
    camera = scene.camera
    camera.location = (0, -4, 3)
    camera.rotation_euler = (Vector((0, 1.5, 0.65)) - camera.location).to_track_quat('-Z', 'Y').to_euler()

    enable_photons(scene, args)
    photon, report['cases']['photon'] = test.render_case(scene, args.output_dir, 'photon')
    # The control preserves materials, lighting, camera, seed, and sample count.
    # With no marked receiver, the host falls back to native rendering without gathering.
    receiver.cycles.is_caustics_receiver = False
    control, report['cases']['control'] = test.render_case(scene, args.output_dir, 'control')

    mask = primary_mirror_mask(scene, mirror)
    report['primary_mirror_pixels'] = int(mask.sum())
    report['control_samples'] = args.samples
    report['measurement_scope'] = (
        'Scene-linear RGB gain over primary pixel centers whose first hit is the mirror; '
        'this tests indirect visibility, not absolute caustic energy.')
    report['check'] = {'mirror_relative_gain_greater_than': 0.005}
    if not mask.any():
        return 'No primary pixel centers hit the camera-side mirror'
    control_energy = float(control[mask].sum(dtype=np.float64))
    if control_energy <= 0:
        return 'The primary mirror region has no positive control energy'
    gain = float((photon[mask] - control[mask]).sum(dtype=np.float64) / control_energy)
    report['mirror_relative_gain'] = gain
    if not math.isfinite(gain) or gain <= 0.005:
        return 'Photon contribution in primary mirror pixels does not exceed 0.5%: ' + str(gain)
    return None


def main():
    args = arguments()
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.light_type = 'SUN' if args.case == 'sun' else 'POINT'
    test = load_scene_helpers()
    scene, light, receiver = test.configure_scene(args)
    report = {
        'version': bpy.app.version_string,
        'build_hash': bpy.app.build_hash.decode(),
        'case': args.case,
        'device': args.device,
        'samples': args.samples,
        'photons_requested': args.photons,
        'radius': 0.08,
        'resolution': args.resolution,
        'light_type': args.light_type,
        'timing_note': 'Render time includes initialization/JIT; not a performance comparison.',
        'cases': {},
    }
    if args.case == 'sun':
        failure = sun_case(test, args, scene, light, report)
    else:
        failure = mirror_case(test, args, scene, receiver, report)
    report['passed'] = failure is None
    if failure is not None:
        report['failure'] = failure
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PHOTON_CAUSTICS_TRANSPORT_RESULT ' + json.dumps(report))
    if failure is not None:
        raise AssertionError(failure)


if __name__ == '__main__':
    main()
