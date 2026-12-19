# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Exercise actual IPR sync/reset/sampling in background mode, without a window or screenshots."""
import argparse
import json
from pathlib import Path
import sys
import time
import traceback

import bpy
from bpy.app.translations import pgettext_iface as tr
import _cycles
from cycles import viewport
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input

parser = argparse.ArgumentParser()
parser.add_argument('--output-dir', type=Path, required=True)
parser.add_argument('--device', choices=('CPU', 'OPTIX'), default='CPU')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output_dir.mkdir(parents=True, exist_ok=True)
assert bpy.app.background
scene = bpy.context.scene
scene.cycles.preview_samples = 4
scene.cycles.use_preview_adaptive_sampling = False
scene.cycles.use_preview_denoising = False
scene.cycles.preview_pause = False
scene.render.preview_pixel_size = '8'
scene.render.resolution_x = scene.render.resolution_y = 32
scene.render.use_compositing = False
if args.device == 'OPTIX':
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    prefs.get_device_list('OPTIX')
    for device in prefs.devices:
        device.use = device.type == 'OPTIX'
    scene.cycles.device = 'GPU'
else:
    scene.cycles.device = 'CPU'
view = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
space = view.spaces.active
region = next(region for region in view.regions if region.type == 'WINDOW')
space.region_3d.view_perspective = 'CAMERA'
settings = space.shading.cycles
tree = bpy.data.node_groups.new('IPR pass routing', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeWorld')
resident = tree.nodes.new('LPENodeOutput')
resident.output_mode = 'ALWAYS'
resident.path_items.clear()
temporary = tree.nodes.new('LPENodeOutput')
temporary.path_items.clear()
for output, name, event in ((resident, 'CachedA', 'Total Light'), (resident, 'CachedB', 'Diffuse'),
                            (temporary, 'TempA', 'Glossy'), (temporary, 'TempB', 'Transmission')):
    output.path_items.new(name)
    tree.links.new(source.outputs[event], item_input(output, len(output.path_items) - 1))

light = tree.nodes.new('LPENodeLight')
item_input(light).default_value = bpy.data.objects['Light']
edit = tree.nodes.new('LPENodeSceneEdit')
tree.links.new(light.outputs['Total Light'], item_input(edit))
edit_key = f'E:{edit.node_identifier}:{item_input(edit).identifier}'

report = {'device': args.device, 'states': {}, 'passed': False}
failure = []


class HeadlessIPR(bpy.types.RenderEngine):
    bl_idname = 'GZ_HEADLESS_IPR_TEST'
    bl_label = 'Headless IPR regression'
    bl_use_preview = False

    def render(self, depsgraph):
        pointer = None
        try:
            pointer = _cycles.create(
                self.as_pointer(), bpy.context.preferences.as_pointer(), bpy.data.as_pointer(),
                view.id_data.as_pointer(), region.as_pointer(), space.as_pointer(),
                space.region_3d.as_pointer(), False)
            _cycles.reset(pointer, bpy.data.as_pointer(), depsgraph.as_pointer())
            display = _cycles.viewport_debug_display(pointer)

            def state():
                result = _cycles.viewport_debug_state(pointer)
                assert not result['error'], result
                result.update(_cycles.viewport_debug_display(pointer, display))
                return result

            def synchronize(timeout=30):
                # Flush the graph as the viewport event loop does. Reusing its
                # initial render recalc flags would re-export every object.
                depsgraph.update()
                deadline = time.monotonic() + timeout
                while True:
                    error = _cycles.sync(pointer, depsgraph.as_pointer())
                    assert error is None, error
                    info = state()
                    if not info['resample_pending']:
                        break
                    assert time.monotonic() < deadline, info
                    time.sleep(0.02)
                while state()['progress'] < 1:
                    assert time.monotonic() < deadline, state()
                    time.sleep(0.02)
                return state()

            def select(name, reset, native=None):
                before = state()
                with bpy.context.temp_override(area=view, region=region):
                    if viewport.catalog(bpy.context).get(name):
                        settings.lpe_overlay = name
                    elif settings.lpe_overlay_output and settings.display_pass == name:
                        settings.lpe_overlay = 'OFF'
                    else:
                        settings.display_pass = name
                pending = state()
                assert pending['resample_pending'] == reset, (name, before, pending)
                if reset:
                    assert pending['update_requested'], (name, pending)
                # Exercise a subsequent depsgraph sync too: a display-only
                # selection must not defer its reset until the next UI update.
                after = synchronize()
                deadline = time.monotonic() + 30
                while (after['updates'] <= before['updates'] or after['progress'] < 1 or
                       (reset and after['resets'] == before['resets'])):
                    assert time.monotonic() < deadline, (name, before, after)
                    time.sleep(0.02)
                    after = state()
                assert (after['resets'] > before['resets']) == reset, (name, before, after)
                assert after['selected'] == name, (name, after)
                # The normal draw path publishes this text to the viewport's upper-left statistics.
                status = _cycles.viewport_debug_display(pointer, display, False, None, False, True)
                base = settings.lpe_display_output or tr(
                    settings.bl_rna.properties['render_pass'].enum_items[settings.render_pass].name)
                assert tr('Render Pass') + ' · ' + base in status, status
                assert (tr('LPE Preview Overlay') + ' · ' in status) == bool(settings.lpe_overlay_output), status
                after['status'] = status
                if name == edit_key:
                    assert status.endswith(tr('LPE Preview Overlay') + ' · ' + item_input(edit).name), status
                elif settings.lpe_overlay_output:
                    assert name in status, status
                assert after['checksum'] != before['checksum'], (name, before, after)
                assert after['progress'] == 1, (name, after)
                if not reset:
                    assert after['sample'] == before['sample'], (name, before, after)
                if native:
                    assert after['native_pass'] == native, (name, after)
                report['states'][str(len(report['states'])) + ':' + name] = after
                print('IPR_PASS', name, 'reset', reset, 'states', after, flush=True)
                return after

            # A cold OptiX pipeline can spend minutes compiling before sample 1.
            baseline = synchronize(timeout=600)
            assert baseline['device'] == args.device, baseline
            assert baseline['native_pass'] == 'combined', baseline
            resident_count = len(baseline['raw_passes'])
            assert 'LPE_TempA' not in baseline['outputs'], baseline
            selected_edit = select(edit_key, False)
            assert edit_key not in selected_edit['outputs']
            restored = select('N:COMBINED', False)
            assert restored['checksum'] == baseline['checksum']
            select('LPE_CachedA', False)
            select('LPE_CachedB', False)
            restored = select('N:COMBINED', False, 'combined')
            assert restored['checksum'] == baseline['checksum'], (baseline, restored)
            normal = select('N:NORMAL', True, 'normal')
            select('LPE_CachedA', False)
            restored = select('N:NORMAL', False, 'normal')
            assert restored['checksum'] == normal['checksum'], (normal, restored)
            first = select('LPE_TempA', True)
            assert len(first['raw_passes']) == resident_count + 1 and 'LPE_TempA' in first['outputs'], first
            assert 'LPE_TempB' not in first['outputs'], first
            second = select('LPE_TempB', True)
            assert len(second['raw_passes']) == resident_count + 1 and 'LPE_TempB' in second['outputs'], second
            # Viewer creation and removal while observing an on-demand pass. Exercise
            # the event ordering where RNA selects the Viewer before graph sync.
            viewer = tree.nodes.new('LPENodeViewer')
            tree.links.new(edit.outputs[0], viewer.inputs[0])
            with bpy.context.temp_override(area=view, region=region):
                viewport.sync_viewer(bpy.context)
            observing = synchronize()
            assert observing['resets'] == second['resets'] and observing['selected'] == 'LPE Viewer', observing
            status = _cycles.viewport_debug_display(pointer, display, False, None, False, True)
            assert status.endswith(f"LPE_TempB / {tr('LPE Preview Overlay')} · {tr('LPE Viewer')} ({item_input(edit).name})"), status
            assert observing['raw_passes'] == second['raw_passes'], observing
            # Mute also tags node parameters. A subsequent depsgraph sync must
            # retain the sampled passes when the Viewer only changes display.
            for muted in (True, False):
                viewer.mute = muted
                with bpy.context.temp_override(area=view, region=region):
                    viewport.sync_viewer(bpy.context)
                cached = synchronize()
                for key in ('resets', 'sample', 'raw_passes'):
                    assert cached[key] == second[key], (muted, key, second, cached)
            tree.links.new(light.outputs['Total Light'], viewer.inputs[0])
            with bpy.context.temp_override(area=view, region=region):
                viewport.sync_viewer(bpy.context)
            observing = synchronize()
            assert observing['resets'] == second['resets'] and observing['raw_passes'] == second['raw_passes']
            tree.nodes.remove(viewer)
            with bpy.context.temp_override(area=view, region=region):
                viewport.sync_viewer(bpy.context)
            restored_viewer = synchronize()
            assert restored_viewer['resets'] == second['resets'] and restored_viewer['sample'] == second['sample']
            assert restored_viewer['selected'] == 'LPE_TempB' and settings.lpe_overlay_output == ''
            deadline = time.monotonic() + 30
            while state()['checksum'] != second['checksum']:
                assert time.monotonic() < deadline, state()
                time.sleep(.02)
            assert 'LPE_TempA' not in second['outputs'], second
            back = select('LPE_CachedA', False)
            # Observing a resident pass retains the current on-demand buffer.
            assert len(back['raw_passes']) == resident_count + 1 and 'LPE_TempB' in back['outputs'], back
            select('LPE_CachedB', False)
            restored = select('LPE_TempB', False)
            assert restored['checksum'] == second['checksum'], (second, restored)
            select('LPE_CachedA', False)
            select('LPE_TempA', True)
            select('LPE_CachedB', False)
            # The previously sampled native pass is also still available.
            select('N:NORMAL', False, 'normal')
            native = select('N:COMBINED', True, 'combined')
            assert len(native['raw_passes']) == resident_count, native
            assert not any(name.startswith('LPE_Temp') for name in native['outputs']), native
            select('N:CAUSTICS', True, 'caustics')
            # Cache observation must also work with the renderer paused.
            scene.cycles.preview_pause = True
            synchronize()
            select('LPE_CachedA', False)
            select('LPE_CachedB', False)
            select('N:CAUSTICS', False, 'caustics')
            scene.cycles.preview_pause = False
            assert temporary.output_mode == 'RENDER_ONLY'
            report['passed'] = True
        except BaseException:
            failure.append(traceback.format_exc())
            print(failure[-1], flush=True)
        finally:
            if pointer:
                _cycles.free(pointer)
            result = self.begin_result(0, 0, 32, 32)
            self.end_result(result)


bpy.utils.register_class(HeadlessIPR)
try:
    scene.render.engine = HeadlessIPR.bl_idname
    bpy.ops.render.render()
finally:
    scene.render.engine = 'CYCLES'
    bpy.utils.unregister_class(HeadlessIPR)
(args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
assert report['passed'] and not failure, failure
print('HEADLESS_IPR_PASS_SWITCH_PASSED', args.device, flush=True)
