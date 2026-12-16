# SPDX-License-Identifier: Apache-2.0
"""Workspace Blender F12 compatibility checks. Run with QCYCLES_LT_FG=gather."""
import json
import math
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, render
from point_probe import fixture as plate
from cycles_lpe_path_segment import select, segment, whole_event
from cycles_lpe_state_limits import connect
from cycles_photon_caustics import material, configure_scene

assert os.environ.get('QCYCLES_LT_FG') == 'gather'
case = sys.argv[sys.argv.index('--') + 1]
out = BASE/'fg_plus'/'compat'/case
out.mkdir(parents=True, exist_ok=True)
report = {'case': case, 'frames': {}, 'checks': {}}


def record():
    (out/'results.json').write_text(json.dumps(report, indent=2), encoding='utf8')


def check(label, actual, expected=0, tol=3e-5):
    value = float(actual)
    ok = bool(abs(value - expected) <= tol)
    report['checks'][label] = dict(value=value, expected=expected, tolerance=tol, passed=ok)
    print('CHECK', label, value, expected, ok, flush=True)
    record()


def energy(x):
    return float(x.sum(dtype=np.float64))


def diff(a, b):
    return energy(np.abs(a-b)) / max(energy(np.abs(b)), 1e-10)


def setup(s, lamps, photon=False):
    c = s.cycles
    c.integrator_method = 'PATH_TRACING'
    c.caustics_method = 'PHOTON' if photon else 'LIGHT_TRACING'
    c.seed = 41
    c.use_auto_tile = c.use_gpu_guiding = c.use_photon_cache = False
    c.use_denoising = c.use_adaptive_sampling = c.use_animated_seed = False
    c.caustics_reflective = c.caustics_refractive = True
    c.photon_caustics_separate_sampling = False
    c.photon_cache_order = 'BEFORE'
    c.light_tracing_reflections = True
    c.use_photon_guiding = c.use_photon_adaptive_radius = c.use_photon_neural_bandwidth = False
    c.light_tracing_paths = c.photon_caustics_count = 16384
    c.light_tracing_radius = c.photon_caustics_radius = .018
    c.photon_caustics_update_interval = 1
    c.photon_caustics_footprint = 'FIXED'
    c.time_limit = 0
    s.render.use_persistent_data = s.render.use_compositing = False
    s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    s.render.image_settings.color_depth = '32'
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    layer.use_pass_diffuse_direct = True
    t = bpy.data.node_groups.new('Compatibility', 'LPENodeTree')
    layer.lpe_node_tree = t
    o = t.nodes.new('LPENodeOutput')
    o.path_items.clear()
    total = t.nodes.new('LPENodeTotalLighting')
    connect(t, o, 'All', total.outputs['Caustics'])
    for key, lamp in zip('AB', lamps):
        lamp.data.cycles.is_caustics_light = True
        src = select(t, lamp, 'Total Light', match='DEFAULT')
        connect(t, o, key, whole_event(t, src, 'CAUSTICS'))
        connect(t, o, key+'Full', src)
    return t, o


def shot(s, name, n=32, save=False):
    layer = bpy.context.view_layer
    s.cycles.samples = n
    layer.update()
    assert not layer.lpe_node_tree.state_error, layer.lpe_node_tree.state_error
    path = out/(name+'.exr')
    s.render.filepath = str(path)
    if save:
        bpy.ops.wm.save_as_mainfile(filepath=str(path.with_suffix('.blend')), copy=True, relative_remap=False)
    print('BEGIN', name, flush=True)
    t0 = time.perf_counter()
    assert 'FINISHED' in bpy.ops.render.render(write_still=True)
    wall = time.perf_counter()-t0
    a = {k.removeprefix('LPE_'): v for k, v in render.read_passes(path).items()}
    assert all(np.isfinite(v).all() for v in a.values())
    c = s.cycles
    paths = c.light_tracing_paths if c.caustics_method == 'LIGHT_TRACING' else c.photon_caustics_count
    report['frames'][name] = dict(spp=n, seed=c.seed, method=c.caustics_method, paths=paths,
                                  guide=c.use_photon_guiding, wall=wall,
                                  rgb={k: energy(v) for k, v in a.items()})
    print('FRAME', name, {k: round(energy(v), 5) for k,v in a.items()}, flush=True)
    check(name+'.all', diff(a['All'], a['Caustics']))
    check(name+'.lamps', diff(a['A']+a.get('B',0), a['Caustics']))
    return a


def scene():
    s = plate(SimpleNamespace(case='plate', mode='pt', radius=0.))
    s.cycles.max_bounces = 5
    s.camera.data.clip_start = .0005
    lamp = s.objects['A Point']
    recv = s.objects['C Receiver']
    return s, lamp, recv


def pane():
    mat = material('Eye only', 'ShaderNodeBsdfRefraction', (1,1,1))
    mat.cycles.caustics_reflective = mat.cycles.caustics_refractive = False
    next(n for n in mat.node_tree.nodes if n.type == 'BSDF_REFRACTION').inputs['IOR'].default_value = 1.0001
    return render.mesh('Eye', [render.quad(-.002,.002,-.002,.002,.797)], mat)


def link(ob, kind, target, exclude=False):
    col = bpy.data.collections.new(kind)
    col.objects.link(target)
    if exclude:
        col.collection_objects[0].light_linking.link_state = 'EXCLUDE'
    setattr(ob.light_linking, kind+'_collection', col)


def mirror(name, lo, hi):
    ob = render.mesh(name, [render.quad(lo,hi,-.05,.05,2)[::-1]],
                     render.material(name, (.95,)*3, roughness=0, raytrace=False))
    ob.cycles.is_caustics_caster = True
    return ob


def links(through):
    s, a, recv = scene()
    if through:
        pane()
    recv.location.x = -2.
    render.mesh('Right', [render.quad(0,2,-2,2,0)], recv.active_material)
    left = mirror('Left mirror', -.055, 0)
    mirror('Right mirror', 0, .055)
    b = a.copy()
    b.data = a.data.copy()
    b.name = 'Other'
    s.collection.objects.link(b)
    b.data.energy = 17.5
    setup(s, [a,b])
    # The outbound and return images of the same blocker are disjoint.
    block = render.mesh('Stop', [render.quad(-.012,-.004,-.025,.025,1.75)],
                        render.material('black', (0,0,0), raytrace=False))
    block.hide_render = True
    base = shot(s, 'open')
    block.hide_render = False
    blocked = shot(s, 'blocked')
    link(a, 'blocker', block, True)
    skip = shot(s, 'exclude_blocker', save=True)
    link(a, 'blocker', block)
    include = shot(s, 'include_blocker')
    a.light_linking.blocker_collection = None
    block.hide_render = True
    link(a, 'receiver', left)
    one = shot(s, 'include_left', save=True)
    link(a, 'receiver', left, True)
    two = shot(s, 'exclude_left')
    link(a, 'receiver', recv)
    zero = shot(s, 'only_receiver')
    # Virtual emitter is at z=2.35. On the return segment the opaque stop
    # must remain visible even when excluded on the edge adjacent to A.
    x = ((np.arange(96)+.5)/96-.5)*.84
    margin = .84/192 + (.0181 if through else 0)
    on_return = ((x >= -.012*2.35/.60-margin) & (x <= -.004*2.35/.60+margin))[None,:]
    on_return = on_return & (abs(x[:,None]) <= .025*2.35/.60+margin)
    check('shadow restores A outside return', diff(skip['A'][~on_return], base['A'][~on_return]))
    check('return shadow remains', float(energy(skip['A'][on_return]) < energy(base['A'][on_return])), 1)
    check('shadow include A', diff(include['A'], blocked['A']))
    check('shadow keeps B', diff(skip['B'], blocked['B']))
    check('shadow has effect', float(0 < energy(blocked['A']) < .95*energy(base['A'])), 1)
    check('receiver partition', diff(one['A']+two['A'], base['A']))
    check('left on right pixels', energy(one['A'][:,48:]))
    check('right on left pixels', energy(two['A'][:,:48]))
    check('both halves active', float(min(energy(one['A']),energy(two['A']))>0), 1)
    check('light keeps B', diff(one['B'],base['B']))
    check('ground only', energy(zero['A']))
    a.light_linking.receiver_collection = None
    link(a, 'blocker', block, True)
    block.hide_render = False
    a.data.cycles.is_caustics_light = b.data.cycles.is_caustics_light = False
    pt = shot(s, 'pt')
    check('PT residual', diff(skip['Combined'] - skip['Caustics'], pt['Combined']))
    check('unmarked', energy(pt['Caustics']))
    # Remove the mirror strip that can send a ray through the stop on return.
    a.data.cycles.is_caustics_light = b.data.cycles.is_caustics_light = True
    for vertex in left.data.vertices:
        if vertex.co.x == 0:
            vertex.co.x = -.011
    left.data.update()
    slot = shot(s, 'gap_excluded')
    block.hide_render = True
    gap = shot(s, 'gap_open')
    check('shadow restores A full image with gap', diff(slot['A'], gap['A']))
    check('B still blocked with gap', float(energy(slot['B'])<.95*energy(gap['B'])), 1)


def reference_area(shape, degrees):
    """Integral on the plate via the virtual source across z=2. No Cycles sampling."""
    pi = math.pi
    h = 2.35
    # Symmetric source and ground. Integrate ground x,y>0 against the whole source.
    area = .18*.12*(pi/4 if shape == 'ELLIPSE' else 1)
    if not degrees:
        # Both emitter shapes include the entire .12 x .10 mirror.
        irradiance_integral = 35*.12*.10/area
    else:
        p = (np.arange(80)+.5)*.42/80
        x = p[:,None,None]
        y = p[None,:,None]
        u = (np.arange(72)+.5)/72-.5
        qx,qy = np.meshgrid(.18*u,.12*u)
        if shape == 'ELLIPSE':
            keep = (qx/.09)**2+(qy/.06)**2 <= 1
            qx,qy = qx[keep],qy[keep]
        qx,qy = qx.ravel(),qy.ravel()
        result = 0.
        for start in range(0, qx.size, 64):
            a,b = qx[start:start+64],qy[start:start+64]
            valid = (abs(.35*x+2*a) < .06*h) & (abs(.35*y+2*b) < .05*h)
            r2 = (x-a)**2+(y-b)**2
            attenuation = 1
            if degrees < 180:
                half = math.radians(degrees/2)
                attenuation = np.maximum(0, math.tan(half)-np.sqrt(r2)/h)/(math.tan(half)-half)
            result += (valid*attenuation*h*h/(h*h+r2)**2).sum()
        irradiance_integral = 35/pi*result/(qx.size*p.size**2)*.84**2
    return float(irradiance_integral*.95*(.65+.72+.83)/pi*(96/.84)**2)


def area():
    s, a, recv = scene()
    mirror('Mirror', -.06, .06)
    a.data.type = 'AREA'
    a.rotation_euler.x = math.pi
    lamp = a.data
    setup(s, [a])
    s.cycles.light_tracing_paths = 4096
    for shape in ('RECTANGLE','ELLIPSE'):
        lamp.shape = shape
        lamp.size, lamp.size_y = .18, .12
        for degrees in (180, 35, 0):
            lamp.spread = math.radians(degrees)
            key = shape.lower()+str(degrees)
            lamp.normalize = True
            normal = shot(s, key, 16, save=degrees==35)
            ref = reference_area(shape,degrees)
            report['frames'][key]['reference'] = ref
            check(key+'.mirror integral', energy(normal['A'])/ref, 1, .045)
            lamp.normalize = False
            raw = shot(s, key+'_raw', 16)
            factor = .18*.12*(math.pi/4 if shape=='ELLIPSE' else 1)
            check(key+'.active', float(energy(normal['A']) > 0), 1)
            check(key+'.area factor', diff(raw['A'], normal['A']*factor))
    lamp.normalize = True
    lamp.spread = math.radians(35)
    lamp.energy *= 2
    twice = shot(s, 'ellipse35_twice', 16)
    check('double energy', diff(twice['A'], 2*render.read_passes(out/'ellipse35.exr')['Caustics']))
    lamp.energy *= .5
    a.data.cycles.is_caustics_light = False
    pt = shot(s, 'ellipse35_pt', 16)
    check('finite PT sample exists', float(energy(pt['Combined']) > 0), 1)
    lit = render.read_passes(out/'ellipse35.exr')
    check('finite PT partition', diff(lit['Combined'],lit['Caustics']))
    # Shadow linking introduces a dedicated PT hit path for a finite source.
    a.data.cycles.is_caustics_light = True
    block = render.mesh('Stop', [render.quad(-.12,.12,-.12,.12,1.85)],
                        render.material('black', (0,0,0), raytrace=False))
    link(a, 'blocker', block, True)
    block.location.x = 3
    linked = shot(s, 'dedicated', 16)
    check('dedicated PT partition', diff(linked['Combined'],linked['Caustics']))
    check('dedicated flux', diff(linked['A'],lit['Caustics']))
    block.location.x = 0
    # An opaque plate on the *return* segment must still occlude the caustic.
    blocked = shot(s, 'return_blocked', 16)
    check('return edge not skipped', energy(blocked['A']))


def gain(through):
    s, a, recv = scene()
    if through:
        pane()
    mirror('Mirror', -.055, .055)
    setup(s, [a])
    orig = shot(s, 'unit')
    for key, value in [('half',.5), ('double',2.), ('reset',1.)]:
        a.data.cycles.photon_strength = value
        cur = shot(s, key)
        check(key+'.gain', diff(cur['Caustics'], orig['Caustics']*value))
        check(key+'.native', diff(cur['Combined']-cur['Caustics'], orig['Combined']-orig['Caustics']))
    check('gain has signal', float(energy(orig['Caustics'])>0), 1)
    a.cycles.visible_photon = False
    muted = shot(s, 'muted')
    check('visibility', energy(muted['Caustics']))


def finite_rough():
    # Native PT has both a continuous BSDF hit and NEE at this rough reflector.
    # Enabling the projected family must transfer BOTH contributions.
    s, a, recv = scene()
    target = mirror('Polished', -.06, .06)
    mat = target.active_material
    bsdf = next(node for node in mat.node_tree.nodes if 'Roughness' in node.inputs)
    a.data.type = 'AREA'
    a.rotation_euler.x = math.pi
    a.data.shape = 'RECTANGLE'
    a.data.size, a.data.size_y = .18,.12
    a.data.spread = math.radians(35)
    setup(s,[a])
    s.cycles.light_tracing_paths = 4096
    s.cycles.diffuse_bounces = 1
    ideal = shot(s,'ideal')
    bsdf.inputs['Roughness'].default_value = .25
    native = shot(s,'native')
    target.cycles.photon_caustics_zero_roughness = True
    forced = shot(s,'forced')
    mat.cycles.caustics_reflective = False
    rejected = shot(s,'rejected')
    check('nonempty PT',float(energy(native['Combined'])>0),1)
    check('native outside projection',energy(native['A']))
    check('transfer NEE and hit',diff(forced['Combined'],forced['A']))
    check('same ideal',diff(forced['A'],ideal['A']))
    check('rejected caustic',energy(rejected['A']))
    check('rejected preserves PT',diff(rejected['Combined'],native['Combined']))


def reference_glass(reflect):
    """Integrate the point source over each glass patch. Both footprints fit on the plate."""
    lo,hi,b = (-.06,-.008,.056) if reflect else (.014,.11,.10)
    u = (np.arange(512)+.5)/512
    x,y = (lo+u*(hi-lo))[:,None], (2*u-1)*b
    h,eta = .35,1.5
    d = np.sqrt(x*x+y*y+h*h)
    ci = h/d
    ct = np.sqrt(1-(1-ci*ci)/(eta*eta))
    f = .5*(((ci-eta*ct)/(ci+eta*ct))**2+((eta*ci-ct)/(eta*ci+ct))**2)
    scale = 2.35/h if reflect else 1+1.3/(d*eta*ct)
    assert np.max(np.maximum(abs(x*scale), abs(y*scale))) < .42
    omega = np.mean((f if reflect else 1-f)*ci/(d*d))*(hi-lo)*2*b
    return float(35/(4*math.pi)*omega*(.65+.72+.83)/math.pi*(96/.84)**2)


def events(through, photon):
    s, a, recv = scene()
    eye_event = 'Transmission'
    if case.endswith('_mirror'):
        through = True
        s.camera.rotation_euler.y = math.pi
        eye_event = 'Glossy'
        eye = render.mesh('Eye mirror', [render.quad(-.002,.002,-.002,.002,.803)[::-1]],
                          render.material('Eye mirror', (1,1,1),roughness=0,raytrace=False))
        eye.active_material.cycles.caustics_reflective = False
        eye.active_material.cycles.caustics_refractive = False
    else:
        eye = pane() if through else None
    recv.cycles.is_caustics_receiver = photon
    # Both faces share a single glass datablock. Opposite half-spaces separate
    # a single reflection and a single transmission on the ground.
    mat = material('Shared glass', 'ShaderNodeBsdfGlass', (1,1,1))
    glass = render.mesh('Splitter', [render.quad(-.06,-.008,-.056,.056,2)[::-1],
                                     render.quad(.014,.11,-.10,.10,1.3)], mat)
    glass.cycles.is_caustics_caster = True
    t, o = setup(s, [a], photon)
    a.data.cycles.max_bounces = 2 if through else 1
    src = select(t, a, 'Total Light')
    for key, event in [('R','Glossy'),('T','Transmission')]:
        route = select(t,recv,'Diffuse', select(t,glass,event,src,match='CASTER'))
        if through:
            route = select(t,eye,eye_event,route)
        connect(t,o,key,whole_event(t,route,'CAUSTICS'))
    if case.endswith('_flux'):
        refs = {k:reference_glass(k=='R') for k in 'RT'}
        report['reference'] = refs
        for seed in (41,137):
            s.cycles.seed = seed
            values = shot(s, 'full_'+str(seed),512)
            for k in 'RT':
                check(k+str(seed)+'.Fresnel',energy(values[k])/refs[k],1,.08 if k=='R' else .025)
        return
    frames = {}
    for name in ('RT', 'R', 'T', 'off'):
        mat.cycles.caustics_reflective = 'R' in name
        mat.cycles.caustics_refractive = 'T' in name
        cur = frames[name] = shot(s, name, 64, save=name=='RT')
        check(name+'.event partition', diff(cur['R']+cur['T'], cur['Caustics']))
        for k in 'RT':
            if k not in name:
                check(name+'.reject '+k,energy(cur[k]))
            else:
                check(name+'.keep '+k, float(energy(cur[k])>0), 1)
    for k in 'RT':
        check(k+'.invariance', diff(frames[k][k], frames['RT'][k]))
    check('additivity', diff(frames['T']['Caustics']+frames['R']['Caustics'], frames['RT']['Caustics']))
    check('PT unchanged', diff(frames['RT']['Combined']-frames['RT']['Caustics'], frames['off']['Combined']))


def controls():
    s, lamp, recv = configure_scene(SimpleNamespace(device='OPTIX', samples=32, resolution=80,
                                                     light_type='POINT',light_radius=0.))
    s.camera.data.type = 'PERSP'
    s.camera.data.lens = 65
    ob = s.objects['Glass Caster']
    ob.modifiers.new('Smooth subdivision','SUBSURF').render_levels = 1
    recv.cycles.is_caustics_receiver = False
    a = s.objects['Caustic Light']
    t,o = setup(s, [a])
    receiver = select(t,recv,'Total Light',select(t,a,'Total Light',match='DEFAULT'))
    connect(t,o,'Direct', whole_event(t,receiver,'CAUSTICS'))
    connect(t,o,'Indirect', whole_event(t,segment(t,receiver,'ANY','ONE_OR_MORE'),'CAUSTICS'))
    mat = ob.active_material
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_GLASS')
    ob.cycles.photon_caustics_geometry_normal = False
    orig = shot(s, 'smooth')
    node = nt.nodes.new('ShaderNodeNormalMap')
    node.inputs['Color'].default_value = (.65,.55,.96,1)
    nt.links.new(node.outputs['Normal'], bsdf.inputs['Normal'])
    mapped = shot(s, 'map', save=True)
    ob.cycles.photon_caustics_geometry_normal = True
    geom = shot(s, 'ignore_map')
    ob.cycles.photon_caustics_geometry_normal = False
    mat.cycles.photon_caustics_geometry_normal = True
    geom_mat = shot(s, 'ignore_map_mat')
    mat.cycles.photon_caustics_geometry_normal = False
    restore = shot(s, 'restore_map')
    check('map changes projection', float(diff(mapped['A'], orig['A'])>.1), 1)
    check('geometry normal', diff(geom['Direct'], orig['Direct']))
    check('material normal', diff(geom_mat['Direct'], orig['Direct']))
    check('geometry controls agree', diff(geom_mat['A'],geom['A']))
    check('geometry reset', diff(restore['Combined'],mapped['Combined']))
    check('map native', diff(geom['Combined']-geom['A'],mapped['Combined']-mapped['A']))
    nt.nodes.remove(node)
    for p in ob.data.polygons:
        p.use_smooth = False
    flat = shot(s,'flat')
    check('different from flat', float(diff(flat['Direct'],geom['Direct'])>.05), 1)
    for p in ob.data.polygons:
        p.use_smooth = True
    bsdf.inputs['Roughness'].default_value = .3
    rough = shot(s, 'rough')
    ob.cycles.photon_caustics_zero_roughness = True
    forced = shot(s, 'forced', save=True)
    ob.cycles.photon_caustics_zero_roughness = False
    mat.cycles.photon_caustics_zero_roughness = True
    forced_mat = shot(s,'forced_mat')
    mat.cycles.photon_caustics_zero_roughness = False
    restored = shot(s,'restore_rough')
    check('rough signal', energy(rough['A']))
    check('forced', diff(forced['Direct'],orig['Direct']))
    check('material forced', diff(forced_mat['Direct'],orig['Direct']))
    check('rough controls agree', diff(forced_mat['A'],forced['A']))
    for key, image in [('smooth',orig),('normal',geom),('forced',forced)]:
        check(key+'.projection split',diff(image['Direct']+image['Indirect'],image['A']))
    check('restore rough', diff(restored['Combined'],rough['Combined']))
    check('native direct rough', diff(forced['Diffuse Direct'], rough['Diffuse Direct']))
    check('projected', float(energy(orig['A'])>0), 1)


def regression():
    from glass_render import fixture
    s = fixture('pt','still',out)
    a = s.objects['Light']
    glass = s.objects['Cube']
    ground = s.objects['Plane']
    ground.cycles.is_caustics_receiver = False
    mirror_ob = next(o for o in s.objects if o.name.startswith('Bézier'))
    def add(name, kind, pos, watts):
        lamp = bpy.data.lights.new(name,kind)
        lamp.energy = watts
        ob = bpy.data.objects.new(name,lamp)
        s.collection.objects.link(ob)
        ob.location = pos
        ob.rotation_euler = (glass.location-ob.location).to_track_quat('-Z','Y').to_euler()
        return ob
    b = add('Side','POINT',(-1.52,1.4,2.9),300)
    b.data.shadow_soft_size = 0
    fill = add('Fill','AREA',(1,-2,3),50)
    fill.data.size = 1
    fill.data.cycles.is_caustics_light = False
    t,o = setup(s, [a,b])
    recv = select(t,ground,'Total Light',select(t,a,'Total Light',match='DEFAULT'))
    for key,route in [('Direct',recv),('Indirect',segment(t,recv,'ANY','ONE_OR_MORE')),
                      ('Mirror',select(t,mirror_ob,'Glossy',recv)),
                      ('Transmission',segment(t,recv,'TRANSMISSION','ONE_OR_MORE'))]:
        connect(t,o,key,whole_event(t,route,'CAUSTICS'))
    s.cycles.use_photon_guiding = True
    s.cycles.light_tracing_paths = 9216
    s.cycles.light_tracing_radius = .02
    original = render.read_passes(BASE/'fg_plus/validation/multi/both_128.exr')
    cur = shot(s,'both_128',128)
    for k in ('Combined','Caustics','A','B','Direct','Indirect','Mirror','Transmission'):
        check('old.'+k, diff(cur[k], original.get('LPE_'+k,original.get(k))), tol=.001)


if case.startswith('links'):
    links(case.endswith('_fg'))
elif case.startswith('events'):
    events(case.endswith('_fg'), 'photon' in case)
elif case.startswith('gain'):
    gain(case.endswith('_fg'))
elif case=='area':
    area()
elif case=='finite_rough':
    finite_rough()
elif case=='controls':
    controls()
elif case=='regression':
    regression()
else:
    raise ValueError(case)
failed = [k for k,v in report['checks'].items() if not v['passed']]
print('DONE', case, failed, flush=True)
assert not failed, failed
