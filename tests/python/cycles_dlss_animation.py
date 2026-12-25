# SPDX-License-Identifier: Apache-2.0
"""Run on Cornell_off.blend from cycles_dlss_cornell.py.

blender -b Cornell_off.blend --python-exit-code 1 -P cycles_dlss_animation.py -- DIR history
Use a fresh process per case. The first six frames pan past moving glass, frame 7 cuts.
"""
import json
import os
from pathlib import Path
import sys
import time

import bpy
from mathutils import Vector
import OpenImageIO as oiio


root, case, *args = sys.argv[sys.argv.index('--') + 1:]
root = Path(root).resolve()
out = root / case
out.mkdir(parents=True, exist_ok=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
for dev in prefs.devices:
    dev.use = dev.type == 'OPTIX' and '5070' in dev.name
assert sum(d.use for d in prefs.devices) == 1
s = bpy.context.scene
r, c = s.render, s.cycles
assert (c.dlss_animation_first_samples, c.dlss_animation_next_samples) == (64, 8)
cam = s.camera
glass = s.objects['Glass']
for frame, x, g in ((1, -.16, .94), (6, .16, 1.64), (9, .24, 1.32)):
    cam.location.x = x
    glass.location.x = g
    cam.keyframe_insert('location', frame=frame)
    glass.keyframe_insert('location', frame=frame)
second = cam.copy()
second.animation_data_clear()
second.name = 'Cut'
second.location = (1.35, -10.2, 3.25)
second.rotation_euler = (Vector((0, 0, 2.5)) - second.location).to_track_quat('-Z', 'Y').to_euler()
s.collection.objects.link(second)
s.timeline_markers.new('Pan', frame=1).camera = cam
s.timeline_markers.new('Cut', frame=7).camera = second
s.frame_start, s.frame_end, s.frame_step = 1, 9, 1
s.frame_set(1)
r.use_persistent_data = False
r.use_motion_blur = False
r.use_overwrite = True
r.resolution_percentage = 100
r.resolution_x = r.resolution_y = 512
r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
r.image_settings.color_depth = '32'
r.image_settings.exr_codec = 'ZIP'
c.device = 'GPU'
c.use_auto_tile = False
c.use_adaptive_sampling = False
c.samples = 64
c.seed = int(args[0]) if args else 41
c.use_animated_seed = False
c.use_denoising = True
c.denoiser = 'DLSS'
c.dlss_render_density = 50
r.filepath = str(out / 'frame_')
counts = [64 if i in (1, 7) else 8 for i in range(1, 10)]
if case == 'fresh':
    # Identical animation budget and number of NGX calls. Reset the NGX history only.
    assert os.getenv('CYCLES_DLSS_TEST_HISTORY_RESET') == '1'
elif case == 'history16':
    c.dlss_animation_next_samples = 16
    counts = [64 if i in (1, 7) else 16 for i in range(1, 10)]
elif case == 'history':
    r.filepath = '//preview/frame_'
    bpy.ops.wm.save_as_mainfile(filepath=str(root / 'DLSS_Animation.blend'),
                                copy=True, relative_remap=False)
    r.filepath = str(out / 'frame_')
elif case in {'reset', 'full', 'ref'}:
    c.use_animated_seed = True
    r.use_persistent_data = True
    if case == 'reset':
        for frame, budget in enumerate(counts, start=1):
            c.dlss_animation_first_samples = budget
            c.keyframe_insert('dlss_animation_first_samples', frame=frame)
    elif case == 'ref':
        c.samples, c.use_denoising, c.seed = 512, False, 211
        r.resolution_x = r.resolution_y = 1024
        counts = [512] * 9
    else:
        counts = [64] * 9
elif case in {'smoke', 'gap', 'still', 'tile', 'restart', 'light', 'joint', 'shutter', 'timed'}:
    c.samples = 5
    bpy.context.view_layer.samples = 3
    c.use_adaptive_sampling = True
    c.dlss_animation_first_samples = 4
    c.dlss_animation_next_samples = 2
    r.resolution_x = r.resolution_y = 192
    s.frame_start, s.frame_end = 5, 8
    s.frame_set(5)
    counts = [4, 2, 4, 2]
    if case == 'gap':
        s.frame_step, counts = 2, [4, 4]
        s.frame_start, s.frame_end = 2, 4
    elif case == 'still':
        counts = [4]
    elif case == 'tile':
        c.use_auto_tile, c.tile_size = True, 96
        s.frame_end, counts = 6, [4, 2]
    elif case == 'timed':
        c.time_limit = 60
    elif case == 'shutter':
        r.use_motion_blur = True
        c.dlss_denoise_passes = True
        s.frame_end, counts = 6, [4, 2]
    elif case == 'restart':
        r.use_persistent_data = True
        s.frame_end, counts = 5, [4, 4, 4]
    elif case == 'light':
        c.use_auto_tile, c.tile_size = True, 96
        c.photon_cache_order = 'AFTER'
        c.photon_caustics_separate_sampling = True
        c.photon_caustics_sampling_budget = 'INDEPENDENT'
        assert not hasattr(c, "dlss_caustics_reconstruction")
        # Read-only render indicators must leave the scene's saved preferences alone.
        for prop, expected in (("ui_dlss_tiling", False), ("ui_dlss_tile_size", c.tile_size),
                               ("ui_dlss_separate", False), ("ui_tiled_separate", True),
                               ("ui_dlss_cache", False), ("ui_dlss_order", "SIMULTANEOUS")):
            rna = c.bl_rna.properties[prop]
            assert rna.is_readonly and rna.is_skip_save and getattr(c, prop) == expected
        assert c.use_auto_tile and c.photon_caustics_separate_sampling
        c.photon_caustics_samples = 3
        c.dlss_denoise_passes = True
        layer = bpy.context.view_layer
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from cycles_lpe_state_limits import connect
        from cycles_lpe_path_segment import select, whole_event
        from cycles_sss_passes import read_passes
        import numpy as np
        layer.cycles.use_pass_caustics = True
        tree = bpy.data.node_groups.new('Animation LPE', 'LPENodeTree')
        layer.lpe_node_tree = tree
        node = tree.nodes.new('LPENodeOutput')
        node.path_items.clear()
        lamp = next(o for o in s.objects if o.type == 'LIGHT')
        source = select(tree, lamp, 'Total Light', match='DEFAULT')
        connect(tree, node, 'Lamp', source)
        connect(tree, node, 'Regular', whole_event(tree, source, 'CAUSTICS', count=0))
        connect(tree, node, 'Focus', whole_event(tree, source, 'CAUSTICS'))
        layer.update()
        assert not tree.state_error, tree.state_error
    elif case == 'joint':
        c.dlss_denoise_passes = True
else:
    raise ValueError(case)


def still():
    r.filepath = str(out / 'still.exr')
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}


def animation():
    assert bpy.ops.render.render(animation=True) == {'FINISHED'}


start = time.perf_counter()
if case == 'still':
    still()
elif case in {'reset', 'full'}:
    # Independent renders deliberately get no previous-frame history.
    for frame in range(s.frame_start, s.frame_end + 1):
        s.frame_set(frame)
        r.filepath = str(out / f'frame_{frame:04}.exr')
        assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
else:
    animation()
    if case == 'restart':
        s.frame_start = s.frame_end = 6
        animation()
        still()
elapsed = time.perf_counter() - start
rows = []
for path in sorted(out.glob('*.exr')):
    image = oiio.ImageInput.open(str(path))
    spec = image.spec()
    rows.append(dict(file=path.name, samples=int(spec.get_string_attribute('cycles.ViewLayer.samples')),
                     render_time=spec.get_string_attribute('RenderTime'), width=spec.width,
                     camera=spec.get_string_attribute('Camera')))
    image.close()
    if case == 'light':
        passes = read_passes(path)
        assert passes['Caustics'].mean() > 0
        np.testing.assert_allclose(passes['Caustics'], passes['LPE_Focus'], rtol=2e-4, atol=5e-5)
        diff = passes['LPE_Lamp'] - passes['LPE_Focus'] - passes['LPE_Regular']
        print('ANIMATION_LPE', path.name, np.abs(diff).max(), flush=True)
        np.testing.assert_allclose(passes['LPE_Lamp'], passes['LPE_Focus'] + passes['LPE_Regular'],
                                   rtol=2e-4, atol=5e-5)
result = dict(case=case, seconds=elapsed, device=[d.name for d in prefs.devices if d.use], rows=rows)
(out / 'run.json').write_text(json.dumps(result, indent=2))
print('ANIMATION_RESULT', result, flush=True)
assert [row['samples'] for row in rows] == counts, (rows, counts)
assert all(row['width'] == r.resolution_x for row in rows)
