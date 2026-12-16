# SPDX-License-Identifier: Apache-2.0
"""Supplementary path and occlusion tests. Set QCYCLES_LT_FG=gather or ris before launch."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import bpy
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture, render
from cycles_lpe_path_segment import select, whole_event, segment
from cycles_lpe_state_limits import connect
from point_probe import fixture as plate, WIDTH, SIZE

pixel_check = '--pixel' in sys.argv
mode = os.environ.get('QCYCLES_LT_FG', 'gather')
out = BASE/'fg_plus'/('pixel/paths' if pixel_check else 'check_'+mode)
out.mkdir(exist_ok=True)
s = fixture('pt','still',out)
ground, lamp, glass = [s.objects[n] for n in ('Plane','Light','Cube')]
mirror = next(o for o in s.objects if o.name.startswith('Bézier'))


def setup(s, lamp):
    lamp.data.cycles.is_caustics_light = True
    c = s.cycles
    c.caustics_method = 'LIGHT_TRACING'
    c.use_auto_tile = c.use_gpu_guiding = False
    c.photon_cache_order = 'BEFORE'
    c.light_tracing_paths = 9216
    c.photon_caustics_radius = .02
    if pixel_check:
        c.light_tracing_radius = .001
    c.light_tracing_reflections = c.use_photon_guiding = True
    c.max_bounces = 12
    c.time_limit = 0
    c.samples,c.seed = 128,41
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    tree = bpy.data.node_groups.new('Projection classification','LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    total = tree.nodes.new('LPENodeTotalLighting')
    connect(tree,output,'LT',total.outputs['Caustics'])
    return tree,output


def frame(s,name):
    bpy.context.view_layer.update()
    assert not tree.state_error,tree.state_error
    s.render.filepath = str(out/(name+'.exr'))
    print('BEGIN',name,flush=True)
    bpy.ops.render.render(write_still=True)
    a = render.read_passes(s.render.filepath)
    print('PATH',name,{k:round(float(v.sum()),6) for k,v in a.items() if k.startswith('LPE_')},flush=True)
    np.testing.assert_allclose(a['Caustics'],a['LPE_LT'],atol=2e-5,rtol=5e-5)
    return a


ground.cycles.is_caustics_receiver = False
tree,output = setup(s,lamp)
receiver = select(tree,ground,'Total Light',select(tree,lamp,'Total Light',match='DEFAULT'))
for name, route in [('Direct',receiver),('Mirror',select(tree,mirror,'Glossy',receiver)),
                    ('TT',select(tree,glass,'Transmission',select(tree,glass,'Transmission',receiver))),
                    ('TransmitOnly',segment(tree,receiver,'TRANSMISSION','ONE_OR_MORE')),
                    ('Indirect',segment(tree,receiver,'ANY','ONE_OR_MORE'))]:
    connect(tree,output,name,whole_event(tree,route,'CAUSTICS'))
if pixel_check:
    s.render.filepath = str(out/'paths.exr')
    bpy.context.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(out/'Suzanne.blend'), copy=True, relative_remap=False)
a = frame(s,'paths')
error = np.linalg.norm(a['LPE_Direct']+a['LPE_Indirect']-a['Caustics'])/np.linalg.norm(a['Caustics'])
print('PARTITION',error,flush=True)
assert error < 1e-5
assert a['LPE_Mirror'].max()>0
assert a['LPE_TransmitOnly'].max()>0
# Same two plates as lt_layers. A tiny ideal transmission interface at the
# camera forces an indirect query. Its projected footprint fits the frame.
s = plate(SimpleNamespace(case='mirror',mode='pt',radius=0.0))
# The synthetic interface is 3 mm from the camera, inside Blender's usual clip range.
s.camera.data.clip_start = .0005
step = WIDTH / SIZE
back = s.objects['C Receiver']
front = render.mesh('Front',[render.quad(24*step*.7,2,-2,2,.24)],back.active_material)
render.mesh('Flag',[render.quad(34*step*.5,37*step*.5,-.07,.07,.4)],
            render.material('black',(0,0,0),raytrace=False))
lamp = s.objects['A Point']
for name in ('B Main','B Rare'):
    s.objects[name].cycles.is_caustics_caster = True
tree,output = setup(s,lamp)
s.cycles.max_bounces = 4
baseline = frame(s,'direct')
ca = baseline['Caustics'].mean(2)
print('DIRECT_LEAK',ca[16:80,67:72].max(),ca[33:63,83].max(),flush=True)
assert ca[16:80,67:72].max()==0
mat = bpy.data.materials.new('Thin test interface')
mat.use_nodes = True
nodes = mat.node_tree.nodes
nodes.clear()
bsdf = nodes.new('ShaderNodeBsdfRefraction')
bsdf.inputs['Color'].default_value = (1,1,1,1)
bsdf.inputs['IOR'].default_value = 1.0001
bsdf.inputs['Roughness'].default_value = 0
mat.node_tree.links.new(bsdf.outputs[0],nodes.new('ShaderNodeOutputMaterial').inputs['Surface'])
pane = render.mesh('Eye',[render.quad(-.002,.002,-.002,.002,.797)],mat)
for name,ob in [('Front',front),('Rear',back)]:
    recv = select(tree,ob,'Total Light',select(tree,lamp,'Total Light',match='DEFAULT'))
    connect(tree,output,name,whole_event(tree,select(tree,pane,'Transmission',recv),'CAUSTICS'))
b = frame(s,'layers')
ca = b['Caustics'].mean(2)
print('LAYER_LEAK',ca[16:80,67:72].max(),ca[16:80,70:72].max(),
      b['LPE_Front'][:,:71].max(),b['LPE_Rear'][:,73:].max(),flush=True)
assert ca.max()>0 and not b['LPE_Front'][:,:71].any() and not b['LPE_Rear'][:,73:].any()
np.testing.assert_allclose(b['LPE_Front']+b['LPE_Rear'],b['Caustics'],atol=2e-5,rtol=3e-5)
print('PATHS_OK',flush=True)
