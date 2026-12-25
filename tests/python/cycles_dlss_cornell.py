# SPDX-License-Identifier: Apache-2.0
"""F12 linear comparisons for the closed five-sided two-sphere Cornell box.

blender -b --factory-startup --debug-cycles --log cycles --log-level debug
  --python-exit-code 1 -P cycles_dlss_cornell.py -- DIR off|lt|photon smoke|all|ref|tests
Use a separate invocation per solver so photon preset state cannot leak into LT.
"""
from pathlib import Path
import json
import math
import sys
import time

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes

out, solver, job, *extra = sys.argv[sys.argv.index('--') + 1:]
out = Path(out).resolve()
folder = out / ('smoke' if job == 'smoke' else 'renders')
folder.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
for dev in prefs.devices:
    dev.use = dev.type == 'OPTIX' and '5070' in dev.name
assert sum(d.use for d in prefs.devices) == 1
s = bpy.context.scene
r, c = s.render, s.cycles
r.engine = 'CYCLES'
r.resolution_percentage = 100
r.use_compositing = r.use_sequencer = r.use_persistent_data = False
s.world = bpy.data.worlds.new('Black outside')
s.world.color = (0, 0, 0)
s.view_settings.view_transform = 'AgX'
s.view_settings.exposure = 0
c.device = 'GPU'
c.use_animated_seed = c.use_adaptive_sampling = False
c.time_limit = 0
c.max_bounces = 12
c.glossy_bounces = c.transmission_bounces = 10
c.diffuse_bounces = 6
c.blur_glossy = 0
c.sample_clamp_direct = c.sample_clamp_indirect = 0
c.caustics_method = dict(off='MNEE', lt='LIGHT_TRACING', photon='PHOTON')[solver]
c.caustics_reflective = c.caustics_refractive = solver != 'off'
if solver == 'photon':
    preset = Path(bpy.utils.resource_path('LOCAL')) / 'scripts/presets/cycles/photon/High_Precision.py'
    assert preset.is_file(), preset
    assert bpy.ops.script.execute_preset(filepath=str(preset), menu_idname='CYCLES_PT_photon_presets') == {'FINISHED'}
    assert c.use_photon_guiding and c.use_photon_adaptive_radius
    assert c.photon_caustics_sampling_budget == 'INDEPENDENT' and c.photon_caustics_samples == 256
if solver == 'off':
    c.photon_caustics_separate_sampling = False
if solver == 'lt':
    assert c.light_tracing_paths == 65536 and c.photon_caustics_sampling_budget == 'SHARED'
c.denoiser = 'DLSS'
c.dlss_denoise_passes = False
bpy.context.view_layer.cycles.use_pass_caustics = True


def material(name, kind, rgb):
    m = bpy.data.materials.new(name)
    if kind != 'Diffuse':
        m.cycles.caustics_reflective = m.cycles.caustics_refractive = True
    m.use_nodes = True
    tree = m.node_tree
    tree.nodes.clear()
    shader = tree.nodes.new('ShaderNodeBsdf' + kind)
    shader.inputs['Color'].default_value = (*rgb, 1)
    shader.inputs['Roughness'].default_value = 0
    if kind == 'Glass':
        shader.inputs['IOR'].default_value = 1.5
    dst = tree.nodes.new('ShaderNodeOutputMaterial')
    dst.location.x = 300
    tree.links.new(shader.outputs[0], dst.inputs['Surface'])
    return m


white = material('Matte white', 'Diffuse', (.73, .73, .73))
green = material('Matte green', 'Diffuse', (.065, .46, .085))
red = material('Matte red', 'Diffuse', (.63, .052, .038))
pi = math.pi
for name, pos, rot, mat in (
        ('Floor', (0, 0, 0), (0, 0, 0), white),
        ('Ceiling', (0, 0, 5.5), (pi, 0, 0), white),
        ('Back', (0, 2.75, 2.75), (pi/2, 0, 0), white),
        ('Left green', (-2.75, 0, 2.75), (0, pi/2, 0), green),
        ('Right red', (2.75, 0, 2.75), (0, -pi/2, 0), red)):
    bpy.ops.mesh.primitive_plane_add(size=5.5, location=pos, rotation=rot)
    ob = bpy.context.object
    ob.name = name
    ob.data.materials.append(mat)
    ob.cycles.is_caustics_receiver = True
for name, pos, mat in (
        ('Mirror', (-1.22, .15, 1), material('Ideal mirror', 'Anisotropic', (.96,)*3)),
        ('Glass', (1.18, -.58, 1), material('Clear glass IOR 1.5', 'Glass', (1,)*3))):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=256, ring_count=128, radius=1, location=pos)
    ob = bpy.context.object
    ob.name = name
    bpy.ops.object.shade_smooth()
    ob.data.materials.append(mat)
    ob.cycles.is_caustics_caster = True
bpy.ops.object.light_add(type='AREA', location=(0, .78, 5.48))
light = bpy.context.object
light.name = 'Square ceiling emitter'
light.data.shape = 'SQUARE'
light.data.size = 1.20
light.data.energy = 235
light.data.normalize = True
light.data.cycles.is_caustics_light = solver != 'off'
# Native Area lights already appear in specular rays. Show their aperture to
# primary rays only. Keep the proxy out of the light sampler and all bounces.
bpy.ops.mesh.primitive_plane_add(size=light.data.size, location=(0, .78, 5.499), rotation=(pi, 0, 0))
panel = bpy.context.object
panel.name = 'Ceiling aperture (camera only)'
panel_material = white.copy()
panel_material.name = 'Visible aperture'
panel_material.cycles.emission_sampling = 'NONE'
nt = panel_material.node_tree
em = nt.nodes.new('ShaderNodeEmission')
em.inputs['Strength'].default_value = light.data.energy / (pi * light.data.size**2)
mix = nt.nodes.new('ShaderNodeMixShader')
nt.links.new(nt.nodes.new('ShaderNodeLightPath').outputs['Is Camera Ray'], mix.inputs[0])
nt.links.new(next(n for n in nt.nodes if n.type == 'BSDF_DIFFUSE').outputs[0], mix.inputs[1])
nt.links.new(em.outputs[0], mix.inputs[2])
nt.links.new(mix.outputs[0], next(n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL').inputs[0])
panel.data.materials.append(panel_material)
bpy.ops.object.camera_add(location=(0, -11, 2.75))
s.camera = bpy.context.object
s.camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
s.camera.data.lens = 53.8
s.camera.data.sensor_width = 36
for area in bpy.context.screen.areas:
    if area.type == 'VIEW_3D':
        area.spaces.active.region_3d.view_perspective = 'CAMERA'
        area.spaces.active.overlay.show_overlays = False
bpy.ops.object.select_all(action='DESELECT')


def exr_format():
    r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    r.image_settings.color_depth = '32'
    r.image_settings.exr_codec = 'ZIP'


def setup(side, spp, density, mode, seed):
    exr_format()
    r.resolution_x = r.resolution_y = side
    c.dlss_animation_first_samples = spp
    c.samples, c.seed = spp, seed
    c.use_denoising = mode != 'raw'
    c.dlss_render_density = density


def run(case, side, spp, density, mode, seed):
    tag = f'{solver}_{case}_{mode}_{seed}'
    target = folder / (tag + '.exr')
    if target.exists() and target.with_suffix('.json').exists():
        return
    assert not target.exists(), target
    setup(side, spp, density, mode, seed)
    r.filepath = str(target)
    rounds = 0 if solver == 'off' else (
        c.photon_caustics_samples if mode == 'raw' and c.photon_caustics_sampling_budget == 'INDEPENDENT' else spp)
    paths = dict(off=0, lt=c.light_tracing_paths, photon=c.photon_caustics_count)[solver]
    info = dict(tag=tag, solver=solver, case=case, mode=mode, side=side, spp=spp, seed=seed,
                density=density, rounds=rounds, paths=paths, guiding=c.use_photon_guiding,
                order=c.photon_cache_order, auto_tile=c.use_auto_tile, tile=c.tile_size,
                cache=c.use_photon_cache, device=next(d.name for d in prefs.devices if d.use))
    print('BOX BEGIN', json.dumps(info), flush=True)
    wall, cpu = time.perf_counter(), time.process_time()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    info.update(wall=time.perf_counter()-wall, cpu=time.process_time()-cpu)
    r.image_settings.media_type = 'IMAGE'
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_depth = '8'
    bpy.data.images['Render Result'].save_render(str(target.with_suffix('.png')), scene=s)
    p = read_passes(target)
    assert p['Combined'].shape == (side, side, 3)
    assert 'Caustics' in p or solver == 'off', p.keys()
    caustic = p.get('Caustics', np.zeros(1))
    info.update(caustic=float(caustic.mean()), mean=float(p['Combined'].mean()),
                maximum=float(p['Combined'].max()), passes=list(p))
    print('BOX RESULT', tag, info['wall'], info['caustic'], info['mean'], info['passes'], flush=True)
    assert info['mean'] > 0 and (info['caustic'] > 0 if rounds else not np.any(caustic))
    if mode != 'raw':
        assert np.any(p['Combined'] != p['Noisy Image'])
    target.with_suffix('.json').write_text(json.dumps(info, indent=2))
    print('BOX END', tag, flush=True)


if job == 'smoke':
    c.photon_caustics_samples = 8
    run('gate', 320, 8, 50, 'scene', 41)
else:
    setup(1024, 512, 75, 'scene', 41)
    r.filepath = f'//Cornell_{solver}.exr'
    blend = out / f'Cornell_{solver}.blend'
    if not blend.exists():
        bpy.ops.wm.save_as_mainfile(filepath=str(blend), copy=True)
    if job in ('ref', 'all'):
        run('ref4096', 4096, 512, 100, 'raw', 211)
    if job in ('tests', 'all', 'raw', 'dlss'):
        seed = int(extra[0]) if extra else 41
        # Avoid assigning OptiX initialization and first DLSS load to a single test.
        budget = c.photon_caustics_samples
        c.photon_caustics_samples = 2
        setup(160, 2, 50, 'scene', seed)
        start = time.perf_counter()
        assert bpy.ops.render.render() == {'FINISHED'}
        print('BOX WARM', solver, time.perf_counter()-start, flush=True)
        c.photon_caustics_samples = budget
        if job != 'dlss':
            for side in (512, 1024):
                run('native'+str(side), side, 512, 100, 'raw', seed)
        if job != 'raw':
            for case, spp, density in [('sr50', 512, 50), ('sr75', 512, 75),
                                       ('full256', 256, 100), ('full384', 384, 100),
                                       ('full512', 512, 100), ('small512', 512, 100)]:
                run(case, 512 if case == 'small512' else 1024, spp, density, 'scene', seed)
print('BOX DONE', solver, job, flush=True)
