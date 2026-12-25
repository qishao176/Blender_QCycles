# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Distinguish stored photon events from camera-side bounces in the same render."""

import argparse
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_path_segment import whole_event
from cycles_lpe_state_limits import connect
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, _, receiver, _, tree, _, output = setup(
        SimpleNamespace(device=args.device, samples=12, photons=16384))
    c = scene.cycles
    c.diffuse_bounces = 4
    c.use_auto_tile = False
    c.use_photon_guiding = False
    # The light hits an ideal mirror and then a diffuse ceiling. A side wall
    # adds a real second diffuse event on paths reaching the camera indirectly.
    bpy.ops.mesh.primitive_plane_add(size=4, location=(1.15, 0, 2),
                                    rotation=(0, -np.pi / 2, 0))
    bpy.context.object.data.materials.append(receiver.data.materials[0])
    source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
    total = tree.nodes.new('LPENodeTotalLighting')
    photon = total.outputs['Photon']
    output.path_items.clear()
    twice = whole_event(tree, photon, 'DIFFUSE', 2)
    for name, socket in (
            ('All', photon),
            ('Zero', whole_event(tree, photon, 'DIFFUSE', 0)),
            ('Once', whole_event(tree, photon, 'DIFFUSE', 1)),
            ('Twice', twice),
            ('TwiceAndPresent', whole_event(tree, twice, 'DIFFUSE', presence=True)),
            ('Present', whole_event(tree, photon, 'DIFFUSE', presence=True)),
            ('Mirror', whole_event(tree, source.outputs['Photon'], 'GLOSSY', 1)),
            ('NoMirror', whole_event(tree, source.outputs['Photon'], 'GLOSSY', 0)),
            ('FullOnce', whole_event(tree, total.outputs['Caustics'], 'DIFFUSE', 1)),
            ('FullTwice', whole_event(tree, total.outputs['Caustics'], 'DIFFUSE', 2)),
    ):
        connect(tree, output, name, socket)
    assert not tree.state_error, tree.state_error
    for order in ('BEFORE', 'SIMULTANEOUS'):
        c.photon_cache_order = order
        c.use_photon_cache = order == 'BEFORE'
        passes = render(args.output_dir, order.lower())
        # Counting on Caustics includes camera-side scattering after the photon receiver.
        assert passes['LPE_FullOnce'].max() > 1e-5, 'No single diffuse path'
        assert passes['LPE_FullTwice'].max() > 1e-5, 'No indirect control path'
        assert passes['LPE_FullOnce'].sum() < passes['Caustics'].sum(), order
        assert passes['LPE_All'].max() > 1e-5
        for name in ('Zero', 'Twice', 'TwiceAndPresent', 'NoMirror'):
            assert not np.any(passes['LPE_' + name]), (order, name)
        for name in ('Once', 'Present', 'Mirror', 'All'):
            np.testing.assert_allclose(passes['LPE_' + name], passes['Caustics'],
                                       atol=1e-6, rtol=1e-5, err_msg=order + ' ' + name)
        print('Photon event counts passed', args.device, order, flush=True)


if __name__ == '__main__':
    main()
