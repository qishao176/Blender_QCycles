# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Compare the native LPE shadow input to Cycles' own catcher estimator."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup, render, close
from cycles_lpe_passes import item_input


def run(directory, device):
    scene, material, shader, shader_output, light, ground = setup(device)
    ground.visible_camera = True
    ground.is_shadow_catcher = True
    layer = bpy.context.view_layer
    layer.cycles.use_pass_shadow_catcher = True
    reference = render(directory, 'native_shadow_reference')
    tree = bpy.data.node_groups.new('Native Shadow Input', 'LPENodeTree')
    layer.lpe_node_tree = tree
    shadow = tree.nodes.new('LPENodeShadowCatcher')
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.new('Shadow')
    tree.links.new(shadow.outputs['Shadow'], item_input(output))
    output.path_items.new('Mask')
    tree.links.new(shadow.outputs['Shadow Mask'], item_input(output, 1))
    viewer = tree.nodes.new('LPENodeViewer')
    tree.links.new(shadow.outputs['Shadow Mask'], viewer.inputs[0])
    assert tree.state_count == 0 and not tree.state_error, tree.state_error
    result = render(directory, 'lpe_shadow')
    close(result['Combined'], reference['Combined'], 'Shadow input preserves native Combined')
    close(result['LPE_Shadow'], result['Shadow Catcher'], 'Same-frame native RGB factor')
    # Independent GPU renders can differ slightly in atomic accumulation order;
    # the catcher ratio magnifies this near a low-energy denominator. The exact
    # same-frame comparison above is the estimator equivalence assertion.
    np.testing.assert_allclose(result['Shadow Catcher'], reference['Shadow Catcher'],
                               rtol=2e-4, atol=2e-4, err_msg='Native buffer remains equivalent')
    expected = 1 - np.clip(result['LPE_Shadow'].mean(axis=2), 0, 1)
    mask = result['LPE_Mask']
    assert mask.ndim == 2, mask.shape
    assert mask.max() > 0.01, 'Scene must contain an actual shadow'
    close(mask, expected, 'Float mask uses native approximate shadow strength')
    close(result['LPE Viewer'], np.repeat(mask[:, :, None], 3, axis=2), 'Float Viewer')
    layer.cycles.use_pass_shadow_catcher = False
    standalone = render(directory, 'lpe_shadow_without_native_output')
    np.testing.assert_allclose(standalone['LPE_Shadow'], result['LPE_Shadow'],
                               rtol=2e-4, atol=2e-4,
                               err_msg='LPE declares dependencies without native pass toggle')
    # A disabled native pass leaves its public name available for shader AOVs.
    for name, value in (('Shadow Catcher', 0.75), ('Shadow Catcher_001', 0.25)):
        slot = layer.aovs.add()
        slot.name, slot.type = name, 'COLOR'
        node = material.node_tree.nodes.new('ShaderNodeOutputAOV')
        node.aov_name = name
        node.inputs['Color'].default_value = (value, 0, 0, 1)
    layer.update_render_passes()
    layer.update()
    assert all(slot.is_valid for slot in layer.aovs)
    aliased = render(directory, 'lpe_shadow_catcher_aov')
    close(aliased['Shadow Catcher'].max(), 0.75, 'Public AOV keeps its name and value')
    close(aliased['Shadow Catcher_001'].max(), 0.25, 'Numbered AOV must also be preserved')
    for name in ('Combined', 'LPE_Shadow', 'LPE_Mask', 'LPE Viewer'):
        np.testing.assert_allclose(aliased[name], standalone[name], rtol=2e-4, atol=2e-4,
                                   err_msg='Shadow Catcher AOV must not affect ' + name)
    ground.is_shadow_catcher = False
    neutral = render(directory, 'lpe_no_catcher')
    close(neutral['LPE_Shadow'], np.ones_like(result['LPE_Shadow']),
          'No receiver means neutral multiplicative factor')
    close(neutral['LPE_Mask'], np.zeros_like(mask), 'No receiver means zero shadow mask')
    print('Native shadow catcher LPE regressions passed:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args.device)
