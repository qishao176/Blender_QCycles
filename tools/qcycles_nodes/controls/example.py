# SPDX-License-Identifier: GPL-2.0-or-later
import math
import runpy
import sys
from pathlib import Path

import bpy
from mathutils import Quaternion

ctx = bpy.context
repo = next(r for r in ctx.preferences.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
ctx.preferences.extensions.use_node_extensions = True
ctx.preferences.view.show_splash = False
ctx.preferences.view.language = 'zh_HANS'
ctx.preferences.view.use_translate_new_dataname = False
assert bpy.ops.extensions.package_install_files(filepath=sys.argv[-2], repo=repo.module,
                                               enable_on_install=True) == {'FINISHED'}
key = "qx_controls@0.1.0"
api = bpy.qcycles_nodes
assert any(p['key'] == key for p in api.packages())
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
mesh = bpy.data.meshes.new('Control Points')
coords = [(-3, -1, 0), (-1.5, -2.3, 0), (1.3, -2.4, 0), (3, -.8, 0),
          (-3.3, 1.5, 0), (-1.65, 2.6, 0), (1.75, 2.7, 0), (3, 1.9, 0)]
mesh.from_pydata(coords, [], [])
ids = mesh.attributes.new('id', 'INT', 'POINT')
for i, item in enumerate(ids.data):
    item.value = 101 + i
obj = bpy.data.objects.new('Grove', mesh)
ctx.scene.collection.objects.link(obj)
ctx.view_layer.objects.active = obj
obj.select_set(True)
tree = bpy.data.node_groups.new('Grove', 'GeometryNodeTree')
for direction in ('INPUT', 'OUTPUT'):
    tree.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
obj.modifiers.new('Controls', 'NODES').node_group = tree
new, link = tree.nodes.new, tree.links.new
node = api.new(tree, key, 'scatter')
node.name = 'Scatter'
node.location = (0, 0)
src, dest = new('NodeGroupInput'), new('NodeGroupOutput')
src.location = (-240, 0)
dest.location = (290, 0)
link(src.outputs[0], node.inputs[0])
link(node.outputs[0], dest.inputs[0])
ctx.view_layer.update()
assert api.status(key)['message'] == 'scatter OK', api.status(key)
viewport = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
space = viewport.spaces.active
space.show_gizmo = space.show_gizmo_modifier = True
view = space.region_3d
view.view_perspective = 'ORTHO'
view.view_rotation = Quaternion((0, 0, 1), .39) @ Quaternion((1, 0, 0), .84)
view.view_distance = 10
view.view_location = (0, 0, .75)
# A separate native display modifier keeps the worker's input and output inspectable.
verts, faces, materials = [], [], []


def layer(z, top, radius, tip, slot):
    first = len(verts)
    for h, r in ((z, radius), (top, tip)):
        for i in range(9):
            a = math.tau * i / 9
            verts.append((r * math.cos(a), r * math.sin(a), h))
    for i in range(9):
        a, b = first + i, first + (i + 1) % 9
        faces.append((a, b, b + 9, a + 9))
        materials.append(slot)
    faces.extend([tuple(range(first + 8, first - 1, -1)), tuple(range(first + 9, first + 18))])
    materials.extend([slot, slot])


layer(0, .75, .09, .065, 0)
layer(.38, 1.18, .51, .095, 1)
layer(.77, 1.53, .423, .05, 2)
layer(1.11, 1.91, .31, .013, 3)
pine = bpy.data.meshes.new('Pine')
pine.from_pydata(verts, [], faces)
for name, rgb in [('Bark', (.32, .13, .05)), ('Spruce', (.035, .24, .13)),
                  ('Needles', (.07, .37, .185)), ('Tips', (.18, .52, .24))]:
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    pine.materials.append(mat)
for poly, slot in zip(pine.polygons, materials):
    poly.material_index = slot
asset = bpy.data.objects.new('Pine', pine)
ctx.scene.collection.objects.link(asset)
asset.hide_set(True)
asset.hide_render = True
display = bpy.data.node_groups.new('Instance on Points', 'GeometryNodeTree')
for direction in ('INPUT', 'OUTPUT'):
    display.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
obj.modifiers.new('Trees', 'NODES').node_group = display
new, link = display.nodes.new, display.links.new
info = new('GeometryNodeObjectInfo')
info.inputs['Object'].default_value = asset
info.location = (-270, -170)
instances = new('GeometryNodeInstanceOnPoints')
source = new('NodeGroupInput')
source.location = (-270, 20)
out = new('NodeGroupOutput')
out.location = (440, 0)
realize = new('GeometryNodeRealizeInstances')
realize.location = (230, 0)
link(source.outputs[0], instances.inputs['Points'])
link(info.outputs['Geometry'], instances.inputs['Instance'])
link(instances.outputs[0], realize.inputs[0])
link(realize.outputs[0], out.inputs[0])
obj.modifiers.active = obj.modifiers['Controls']
space.shading.color_type = 'MATERIAL'
space.overlay.show_outline_selected = False
space.overlay.show_cursor = False
space.overlay.show_floor = False
space.overlay.show_axis_x = space.overlay.show_axis_y = False
ctx.view_layer.update()
print('TREES', len(obj.evaluated_get(ctx.evaluated_depsgraph_get()).data.vertices), flush=True)

if sys.argv[-1] in {'--test', '--test-undo', '--test-ipr'}:
    test = Path(__file__).with_name('test_dynamic_gizmos.py')
    if not test.exists():
        test = test.parents[3] / 'tests/qcycles_nodes/test_dynamic_gizmos.py'
    runpy.run_path(str(test))
