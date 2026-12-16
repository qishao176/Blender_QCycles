# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Compare persistent and fresh LPE renders when the GPU volume stack changes size."""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_path_segment import assert_close, fixture, whole_event
from cycles_lpe_state_limits import connect
from cycles_sss_passes import render


def add_volume(name, material, center_z, scale):
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, center_z))
    volume = bpy.context.object
    volume.name = name
    volume.scale = scale
    volume.data.materials.append(material)
    return volume


def run(directory, device):
    scene, tree, output, route, _, _ = fixture(device)
    scene.cycles.samples = 32
    connect(tree, output, 'DiffusePresence', whole_event(tree, route, 'DIFFUSE', presence=True))

    medium = bpy.data.materials.new('Absorbing medium')
    medium.use_nodes = True
    medium.node_tree.nodes.clear()
    absorption = medium.node_tree.nodes.new('ShaderNodeVolumeAbsorption')
    absorption.inputs['Color'].default_value = (0.45, 0.25, 0.1, 1.0)
    absorption.inputs['Density'].default_value = 0.9
    surface = medium.node_tree.nodes.new('ShaderNodeOutputMaterial')
    medium.node_tree.links.new(absorption.outputs[0], surface.inputs['Volume'])
    add_volume('Retained volume', medium, 0.65, (1.48, 1.48, 0.4))
    overlap = add_volume('Toggle overlap', medium, 0.62, (1.15, 1.15, 0.34))

    # Keep a volume active so the persistent allocation changes stack size without
    # dropping the volume feature entirely. Then grow the stack again in the same session.
    scene.render.use_persistent_data = True
    original = render(directory, 'overlap')
    overlap.hide_render = True
    shrunk = render(directory, 'persistent_single_volume')
    overlap.hide_render = False
    grown = render(directory, 'persistent_overlap')

    scene.render.use_persistent_data = False
    overlap.hide_render = True
    fresh = render(directory, 'fresh_single_volume')

    assert original['LPE_ABC_Exact'].max() > 0.01
    assert fresh['LPE_ABC_Exact'].max() > 0.01
    checks = {}
    for name in ('Combined', 'LPE_ABC_Exact', 'LPE_WholeCountAfterC', 'LPE_DiffusePresence'):
        assert_close(shrunk[name], fresh[name])
        assert_close(grown[name], original[name])
        contribution_change = float(np.max(np.abs(original[name] - fresh[name])))
        assert contribution_change > 1e-3, (name, contribution_change)
        checks[name] = {
            'overlap_effect': contribution_change,
            'shrink_max_abs': float(np.max(np.abs(shrunk[name] - fresh[name]))),
            'grow_max_abs': float(np.max(np.abs(grown[name] - original[name]))),
        }
    for passes in (original, shrunk, grown, fresh):
        assert_close(passes['LPE_DiffusePresence'], passes['LPE_ABC_Exact'])
    print(f'LPE volume stack regression passed on {device}', flush=True)
    return {'device': device, 'build': bpy.app.build_hash.decode(), 'passes': checks}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    directory = args.output_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    result = run(directory, args.device)
    (directory / 'report.json').write_text(json.dumps(result, indent=2), encoding='utf8')
