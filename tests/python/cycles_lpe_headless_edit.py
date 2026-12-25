# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Display-only Light Edit changes in a retained IPR session."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import bpy
import _cycles

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input

p = argparse.ArgumentParser()
p.add_argument('--device', choices=('CPU', 'OPTIX'), default='OPTIX')
p.add_argument('--output', type=Path, required=True)
p.add_argument('--nonlinear', action='store_true')
p.add_argument('--combined', action='store_true')
batch = p.add_mutually_exclusive_group()
batch.add_argument('--photons-in-flight', action='store_true')
batch.add_argument('--held-denoise', action='store_true',
                   help='Edit a nonlinear Viewer while native IPR holds a previous denoised frame')
a = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
if a.held_denoise and a.combined:
    p.error('--held-denoise requires the Viewer output')
a.output.mkdir(parents=True, exist_ok=True)
if a.photons_in_flight or a.held_denoise:
    # Exercise the render session's display driver between completed batches.
    os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(a.output / 'preview')
if a.photons_in_flight:
    from types import SimpleNamespace
    from cycles_photon_caustics import configure_scene
    scene, lamp, _ = configure_scene(SimpleNamespace(device=a.device, samples=128,
                                                      resolution=256, light_type='SUN'))
    scene.cycles.caustics_method = 'PHOTON'
    scene.cycles.photon_caustics_count = 262144
    scene.cycles.photon_caustics_samples = 32 if a.device == 'CPU' else 128
    scene.cycles.use_photon_adaptive_radius = True
    light = next(obj for obj in scene.objects if obj.data == lamp)
else:
    scene = bpy.context.scene
    light = bpy.data.objects['Light']
scene.cycles.preview_samples = scene.cycles.photon_caustics_samples if a.photons_in_flight else 8
scene.cycles.use_preview_adaptive_sampling = scene.cycles.use_preview_denoising = False
scene.render.preview_pixel_size = '1' if a.photons_in_flight else '4'
if a.held_denoise:
    # Volume rendering schedules successive sample batches in a headless viewport.
    # Noise in the fog distinguishes a new raw input from a reused denoised display.
    bpy.ops.mesh.primitive_cube_add(size=10)
    fog = bpy.context.object
    material = bpy.data.materials.new('LPE sampling volume')
    material.use_nodes = True
    material.node_tree.nodes.clear()
    scatter = material.node_tree.nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = .04
    output = material.node_tree.nodes.new('ShaderNodeOutputMaterial')
    material.node_tree.links.new(scatter.outputs[0], output.inputs['Volume'])
    fog.data.materials.append(material)
    scene.cycles.preview_samples = 4096
    scene.cycles.preview_denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.preview_denoising_start_sample = 1
    scene.cycles.preview_denoising_use_gpu = False
    scene.cycles.volume_bounces = 2
scene.render.use_persistent_data = True
scene.render.use_compositing = False
if a.device != 'CPU':
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = a.device
    prefs.get_device_list(a.device)
    for device in prefs.devices:
        device.use = device.type == a.device
    scene.cycles.device = 'GPU'
else:
    scene.cycles.device = 'CPU'
tree = bpy.data.node_groups.new('Headless Light Edit', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeLight')
item_input(source).default_value = light
offset = tree.nodes.new('LPENodeLightOffset')
offset.value = .5
edit = tree.nodes.new('LPENodeSceneEdit')
viewer = tree.nodes.new('LPENodeViewer')
tree.links.new(source.outputs['Total Light'], offset.inputs[0])
tree.links.new(offset.outputs[0], item_input(edit))
tree.links.new(edit.outputs[0], viewer.inputs[0])
if a.nonlinear or a.held_denoise:
    expression = tree.nodes.new('ShaderNodeMath')
    expression.operation = 'POWER'
    expression.inputs[1].default_value = .5
    tree.links.new(edit.outputs[0], expression.inputs[0])
    tree.links.new(expression.outputs[0], viewer.inputs[0])
if a.held_denoise:
    viewer.use_denoising = True
view = next(x for x in bpy.context.screen.areas if x.type == 'VIEW_3D')
space = view.spaces.active
region = next(x for x in view.regions if x.type == 'WINDOW')
space.region_3d.view_perspective = 'CAMERA'
space.shading.cycles.lpe_overlay_output = '' if a.combined else 'LPE Viewer'
pointer = display = graph = None
report = {'device': a.device, 'nonlinear': a.nonlinear or a.held_denoise,
          'held_denoise': a.held_denoise, 'edits': [], 'passed': False}


def state():
    result = _cycles.viewport_debug_state(pointer)
    result.update(_cycles.viewport_debug_display(pointer, display))
    assert not result['error'], result
    return result


class LightEditIPR(bpy.types.RenderEngine):
    bl_idname = 'GZ_HEADLESS_LIGHT_EDIT_TEST'
    bl_label = 'Light Edit headless test'

    def render(self, _):
        global pointer, display
        pointer = _cycles.create(self.as_pointer(), bpy.context.preferences.as_pointer(),
                                 bpy.data.as_pointer(), view.id_data.as_pointer(),
                                 region.as_pointer(), space.as_pointer(),
                                 space.region_3d.as_pointer(), False)
        _cycles.reset(pointer, bpy.data.as_pointer(), graph.as_pointer())
        display = _cycles.viewport_debug_display(pointer)
        deadline = time.monotonic() + 600
        synced = False
        previous_batch = None
        while True:
            if not synced:
                assert _cycles.sync(pointer, graph.as_pointer()) is None
                graph.update()
            current = state()
            synced = (a.photons_in_flight or a.held_denoise) and current['resets'] > 0
            if a.held_denoise and current['updates'] and current['sample'] > 0:
                if previous_batch is None or current['sample'] > previous_batch['sample']:
                    if (previous_batch and current['sample'] >= 20 and
                            current['updates'] > previous_batch['updates'] and
                            current['checksum'] == previous_batch['checksum']):
                        report['held_from'] = previous_batch
                        break
                    previous_batch = current
            if current['updates'] and (current['progress'] == 1 or
                                       (a.photons_in_flight and current['full_size'] and current['sample'] == 1)):
                break
            assert time.monotonic() < deadline, current
            time.sleep(.01)
        result = self.begin_result(0, 0, 32, 32)
        self.end_result(result)


bpy.utils.register_class(LightEditIPR)
try:
    scene.render.engine = LightEditIPR.bl_idname
    graph = bpy.context.evaluated_depsgraph_get()
    bpy.ops.render.render()
    initial = state()
    if a.held_denoise:
        assert 'held_from' in report and initial['progress'] < 1, initial
    if a.photons_in_flight:
        assert initial['progress'] < 1, initial
    report['initial'] = initial
    edit_start = time.monotonic()
    for value in (.8, .2, .8, .5):
        previous = state()
        started = time.monotonic()
        offset.value = value
        # The RNA update publishes the display plan directly; no operator or scene reset.
        publish_ms = (time.monotonic() - started) * 1000
        deadline = started + 30
        while True:
            current = state()
            if current['updates'] > previous['updates'] and current['checksum'] != previous['checksum']:
                break
            assert time.monotonic() < deadline, (previous, current)
            time.sleep(.005)
        assert current['resets'] == initial['resets']
        if not a.photons_in_flight:
            assert current['sample'] == initial['sample'], (initial, current)
        report['edits'].append({'value': value, 'publish_ms': publish_ms,
                                'display_ms': (time.monotonic() - started) * 1000,
                                'previous_sample': previous['sample'], 'state': current})
    if a.photons_in_flight:
        # During one in-flight batch, the same weights must give the exact same pixels.
        first, second, repeated, restored = (e['state'] for e in report['edits'])
        assert first['sample'] == second['sample'] == repeated['sample'] == initial['sample']
        assert first['checksum'] == repeated['checksum'] != second['checksum']
        assert restored['checksum'] == initial['checksum'], (initial, restored)
        # Keep dragging longer than one frame. Intermediate updates must remain visible
        # even when the RNA callback publishes edits faster than the image can be mixed.
        burst_start = time.monotonic()
        intermediate = restored
        n = 0
        while time.monotonic() - burst_start < .25:
            offset.value = .1 + .01 * (n % 70)
            n += 1
            intermediate = state()
            time.sleep(.002)
        assert intermediate['updates'] > restored['updates'] and n > 4, intermediate
        offset.value = .5
        while True:
            current = state()
            if (current['updates'] > intermediate['updates'] and
                    current['checksum'] == restored['checksum']):
                break
            assert time.monotonic() < burst_start + 10, (restored, current)
            time.sleep(.005)
        report['drag_updates'] = intermediate['updates'] - restored['updates']
        report['drag_edits'] = n
        # Render progress and the display snapshot are published independently.
        while current['progress'] < 1 or current['sample'] < scene.cycles.preview_samples:
            assert time.monotonic() < started + 600, current
            time.sleep(.01)
            current = state()
            if current['sample'] != restored['sample'] and 'next_batch_ms' not in report:
                report['next_batch_ms'] = (time.monotonic() - edit_start) * 1000
        assert current['sample'] == scene.cycles.preview_samples, current
        report['finished'] = current
    elif a.held_denoise:
        # The initial checksum is denoised; these two repeated edits are raw
        # replays of the same cached input while the next batch is still tracing.
        first, second, repeated, _ = (e['state'] for e in report['edits'])
        assert first['checksum'] == repeated['checksum'] != second['checksum']
    else:
        assert current['checksum'] == initial['checksum'], (initial, current)
    report['passed'] = True
finally:
    if pointer:
        _cycles.free(pointer)
    scene.render.engine = 'CYCLES'
    bpy.utils.unregister_class(LightEditIPR)
    (a.output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
print('HEADLESS_LIGHT_EDIT_PASSED', a.device, flush=True)
