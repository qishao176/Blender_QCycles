# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Read-only source fixtures, saved motion variants, and spectral/motion renders."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes


def disable_dispersion(scene):
    for mat in bpy.data.materials:
        if mat.use_nodes:
            for node in mat.node_tree.nodes:
                for socket in node.inputs:
                    if 'Dispersion' in socket.name and 'Scale' in socket.name:
                        assert not socket.is_linked
                        socket.default_value = 0


def configure(scene, rounds=256, width=512, height=288):
    scene.render.engine = 'CYCLES'
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    prefs.get_device_list('OPTIX')
    selected = next(d for d in prefs.devices if d.type == 'OPTIX')
    for d in prefs.devices:
        d.use = d == selected
    c = scene.cycles
    c.device = 'GPU'
    c.caustics_method = 'PHOTON'
    c.samples = 32
    c.use_denoising = c.use_adaptive_sampling = False
    c.photon_cache_order = 'BEFORE'
    c.use_photon_cache = True
    c.use_auto_tile = False
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = rounds
    c.photon_caustics_count = 65536
    c.photon_caustics_update_interval = 1
    c.photon_caustics_scatter = c.photon_caustics_noise_strength = c.photon_caustics_ellipse_noise_strength = 0
    c.photon_caustics_footprint = 'DIFFERENTIAL'
    c.use_photon_adaptive_radius = True
    c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
    c.photon_adaptive_max_scale = 2
    c.photon_reconstruction_pilot_scale = 4
    c.use_photon_ser = c.use_photon_neighbor_selection = False
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.render.use_border = scene.render.use_compositing = scene.render.use_persistent_data = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    bpy.context.view_layer.cycles.use_pass_caustics = True
    for ob in scene.objects:
        if ob.cycles.is_caustics_caster and hasattr(ob.data, 'materials'):
            for mat in ob.data.materials:
                if mat:
                    mat.cycles.caustics_reflective = mat.cycles.caustics_refractive = True


def linear_keys(obj):
    action = obj.animation_data.action
    for layer in action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(obj.animation_data.action_slot)
            if bag:
                for curve in bag.fcurves:
                    for point in curve.keyframe_points:
                        point.interpolation = 'LINEAR'


def prepare(a):
    a.output_dir.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name in ('Untitled', 'Untitled1'):
        source = a.source_dir / (name + '.blend')
        snapshot = a.output_dir / (name + '_source.blend')
        assert not snapshot.exists(), 'Use a fresh validation directory'
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        shutil.copy2(source, snapshot)
        manifest[name] = dict(source=str(source), sha256=digest, files={})
        variants = ('static', 'comoving', 'relative', 'dispersion') if name == 'Untitled' else ('static', 'comoving', 'relative')
        for variant in variants:
            bpy.ops.wm.open_mainfile(filepath=str(snapshot))
            scene = bpy.context.scene
            configure(scene, 256, 1920, 1080)
            scene.cycles.seed = 151
            scene.frame_start, scene.frame_end = 19, 21
            scene.frame_set(20)
            scene.render.motion_blur_shutter = .5
            scene.render.motion_blur_position = 'CENTER'
            scene.render.use_motion_blur = variant != 'dispersion'
            if variant != 'dispersion':
                disable_dispersion(scene)
            if variant in ('comoving', 'relative'):
                root = bpy.data.objects.new('GZ Validation Motion', None)
                scene.collection.objects.link(root)
                targets = [o for o in scene.objects if o != root and not o.parent] if variant == 'comoving' else [scene.objects['Cube' if name == 'Untitled' else 'Cylinder']]
                for obj in targets:
                    world = obj.matrix_world.copy()
                    obj.parent = root
                    obj.matrix_world = world
                for frame, sign in ((19, -1), (21, 1)):
                    root.location = (sign * (.8 if variant == 'comoving' else .35), 0, 0)
                    root.keyframe_insert(data_path='location', frame=frame)
                    if variant == 'relative':
                        root.rotation_euler.z = sign * .18
                        root.keyframe_insert(data_path='rotation_euler', frame=frame)
                linear_keys(root)
                scene.frame_set(20)
            path = a.output_dir / (name + '_' + variant + '.blend')
            assert not path.exists()
            scene.render.filepath = '//renders/' + path.stem + '.exr'
            scene['GZ_validation'] = ('Frame 20; shutter 0.5 centered. Motion variants disable dispersion to isolate time integration. '
                                      'Comoving: camera, lamps and geometry share one translation. Relative: only main caster moves. '
                                      'Caster material permissions enabled. Source file unchanged.')
            bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
            manifest[name]['files'][variant] = str(path)
        assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    (a.output_dir/'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print('USER_FIXTURES_READY', a.output_dir, flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--prepare', action='store_true')
    p.add_argument('--prepare-spectral-motion', action='store_true')
    p.add_argument('--source-dir', type=Path, default=Path('G:/CODE/blender/gztest'))
    p.add_argument('--scene', type=Path)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--rounds', type=int, default=256)
    p.add_argument('--seed', type=int, default=151)
    p.add_argument('--width', type=int, default=512)
    p.add_argument('--height', type=int, default=288)
    p.add_argument('--legacy-wavelength', action='store_true')
    p.add_argument('--single-wavelength', action='store_true')
    p.add_argument('--wavelength-groups', type=int, choices=(1, 2, 4, 8), default=8)
    p.add_argument('--snapshot-time', type=float)
    p.add_argument('--guiding-off', action='store_true')
    a = p.parse_args(sys.argv[sys.argv.index('--')+1:])
    for key in ('CYCLES_PHOTON_WAVELENGTH_LEGACY', 'CYCLES_PHOTON_WAVELENGTH_SINGLE'):
        os.environ.pop(key, None)
    if a.prepare:
        prepare(a)
        return
    if a.prepare_spectral_motion:
        # Restore the source's dispersion scales in NEW copies of the already
        # validated motion fixtures. Never overwrite a source or existing fixture.
        manifest_path = a.output_dir/'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        source = a.output_dir/'Untitled_source.blend'
        assert hashlib.sha256(source.read_bytes()).hexdigest() == manifest['Untitled']['sha256']
        bpy.ops.wm.open_mainfile(filepath=str(source))
        scales = {}
        for mat in bpy.data.materials:
            if mat.use_nodes:
                for node in mat.node_tree.nodes:
                    for socket in node.inputs:
                        if 'Dispersion' in socket.name and 'Scale' in socket.name:
                            assert not socket.is_linked
                            scales[mat.name, node.name, socket.identifier] = socket.default_value
        for motion in ('comoving', 'relative'):
            path = a.output_dir/f'Untitled_dispersion_{motion}.blend'
            assert not path.exists(), path
            bpy.ops.wm.open_mainfile(filepath=str(a.output_dir/f'Untitled_{motion}.blend'))
            for (material, node, socket), value in scales.items():
                inputs = bpy.data.materials[material].node_tree.nodes[node].inputs
                next(s for s in inputs if s.identifier == socket).default_value = value
            scene = bpy.context.scene
            scene.render.filepath = '//renders/'+path.stem+'.exr'
            scene['GZ_validation'] = 'Frame 20, shutter 0.5; original dispersion restored. '+motion
            bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
            manifest['Untitled']['files']['dispersion_'+motion] = str(path)
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        return
    a.output_dir.mkdir(parents=True, exist_ok=True)
    os.environ['CYCLES_PHOTON_WAVELENGTH_GROUPS'] = str(a.wavelength_groups)
    digest = hashlib.sha256(a.scene.read_bytes()).hexdigest()
    bpy.ops.wm.open_mainfile(filepath=str(a.scene))
    scene = bpy.context.scene
    configure(scene, a.rounds, a.width, a.height)
    scene.cycles.seed = a.seed
    if a.guiding_off:
        scene.cycles.use_photon_guiding = False
    if a.legacy_wavelength:
        os.environ['CYCLES_PHOTON_WAVELENGTH_LEGACY'] = '1'
    if a.single_wavelength:
        os.environ['CYCLES_PHOTON_WAVELENGTH_SINGLE'] = '1'
    if a.snapshot_time is not None:
        scene.render.use_motion_blur = False
        scene.frame_set(math.floor(a.snapshot_time), subframe=a.snapshot_time % 1)
    scene.render.filepath = str(a.output_dir/'render.exr')
    print('VALIDATION_RENDER_BEGIN', a.scene.name, a.rounds, a.seed, flush=True)
    start = time.perf_counter()
    bpy.ops.render.render()
    seconds = time.perf_counter()-start
    bpy.data.images['Render Result'].save_render(scene.render.filepath, scene=scene)
    passes = read_passes(Path(scene.render.filepath))
    for key, values in passes.items():
        if key in ('Combined','Caustics') or key.startswith(('LPE_', 'Combined_')):
            assert np.isfinite(values).all()
            np.save(a.output_dir/(key.replace('/', '_')+'.npy'), values)
    # A single-round wavelength diagnostic may legitimately miss the caustic.
    assert passes['Caustics'].sum() > 0 or a.rounds == 1
    report = dict(scene=str(a.scene), source_sha256=digest, rounds=a.rounds, seed=a.seed,
                  seconds=seconds, width=a.width, height=a.height, legacy=a.legacy_wavelength,
                  single_wavelength=a.single_wavelength, wavelength_groups=a.wavelength_groups,
                  snapshot_time=a.snapshot_time, guiding=scene.cycles.use_photon_guiding,
                  build_hash=bpy.app.build_hash.decode(), rgb_sum=passes['Caustics'].sum(axis=(0,1),dtype=np.float64).tolist())
    assert hashlib.sha256(a.scene.read_bytes()).hexdigest() == digest
    (a.output_dir/'report.json').write_text(json.dumps(report, indent=2),encoding='utf-8')
    print('VALIDATION_RENDER_COMPLETE', json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
