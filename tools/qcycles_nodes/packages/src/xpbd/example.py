# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild the portable, baked example. This file is never embedded in the scene."""
import math
from pathlib import Path
import time
import bpy
import numpy as np
from mathutils import Vector


def material(name, color, roughness=.4, metal=0., sheen=0.):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.)
    if not mat.node_tree:
        mat.use_nodes = True
    shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    shader.inputs['Base Color'].default_value = mat.diffuse_color
    shader.inputs['Roughness'].default_value = roughness
    shader.inputs['Metallic'].default_value = metal
    shader.inputs['Sheen Weight'].default_value = sheen
    mat.roughness = roughness
    mat.metallic = metal
    return mat


def decorate(ob, name, mat):
    ob.name = name
    ob.data.name = name
    ob.data.materials.append(mat)
    ob.color = mat.diffuse_color
    for face in ob.data.polygons:
        face.use_smooth = True
    return ob


def sphere(name, point, radius, mat):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=radius, location=point)
    return decorate(bpy.context.active_object, name, mat)


def cylinder(name, point, radius, height, mat, bevel=.015):
    bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=radius, depth=height, location=point)
    ob = decorate(bpy.context.active_object, name, mat)
    trim = ob.modifiers.new('圆边', 'BEVEL')
    trim.width = bevel
    trim.segments = 4
    trim.harden_normals = True
    ob.modifiers.new('法线', 'WEIGHTED_NORMAL')
    return ob


def aim(ob, target):
    ob.rotation_euler = (Vector(target)-ob.location).to_track_quat('-Z','Y').to_euler()


def light(name, point, target, size, power, color):
    bpy.ops.object.light_add(type='AREA', location=point)
    source = bpy.context.active_object
    source.name = name
    source.data.energy = power
    source.data.shape = 'DISK'
    source.data.size = size
    source.data.color = color
    aim(source, target)


def cable_display(ob, tree_for, mat):
    tree, src, dst, _ = tree_for(ob, '显示 · 绳索截面')
    link = tree.links.new
    spine = tree.nodes.new('GeometryNodeMeshToCurve')
    profile = tree.nodes.new('GeometryNodeCurvePrimitiveCircle')
    sweep = tree.nodes.new('GeometryNodeCurveToMesh')
    paint = tree.nodes.new('GeometryNodeSetMaterial')
    soft = tree.nodes.new('GeometryNodeSetShadeSmooth')
    for n, x, y in ((src,-740,200),(spine,-525,200),(profile,-520,-40),
                    (sweep,-290,200),(paint,-45,200),(soft,190,200),(dst,425,200)):
        n.location = (x, y)
    profile.inputs['Resolution'].default_value = 12
    profile.inputs['Radius'].default_value = .026
    sweep.inputs['Fill Caps'].default_value = True
    paint.inputs['Material'].default_value = mat
    link(src.outputs[0], spine.inputs[0])
    link(spine.outputs[0], sweep.inputs['Curve'])
    link(profile.outputs[0], sweep.inputs['Profile Curve'])
    link(sweep.outputs[0], paint.inputs[0])
    link(paint.outputs[0], soft.inputs[0])
    link(soft.outputs[0], dst.inputs[0])


def check_assets():
    expected = {'XPBD · 布料模拟': 'cloth', 'XPBD · 绳索模拟': 'rope'}
    assets = {g.name: g for g in bpy.data.node_groups if g.asset_data}
    assert set(assets) == set(expected), list(assets)
    for name, effect in expected.items():
        group = assets[name]
        assert not group.library and group.asset_data.description == group.description
        assert len([n for n in group.nodes if n.get('qx_effect') == effect]) == 1
    print('PASS two native XPBD assets in standalone example', flush=True)


def build(folder, grid, obj, add, tree_for, mesh):
    ctx = bpy.context
    scene = ctx.scene
    scene.frame_start, scene.frame_end = 1, 48
    scene.render.fps = 24
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 32
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 5
    scene.render.resolution_x = 1104
    scene.render.resolution_y = 672
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = '//XPBD_'
    scene.render.film_transparent = False
    scene.world.color = (.14,.17,.22)
    if scene.world.node_tree:
        background = next(n for n in scene.world.node_tree.nodes if n.type == 'BACKGROUND')
        background.inputs['Color'].default_value = (.13,.17,.24,1)
        background.inputs['Strength'].default_value = .45
    cloth_mat = material('海松蓝 · 缎面', (.008,.165,.245), .31, .06, .25)
    hem = material('纱线 · 象牙白', (.73,.66,.5), .43, .02, .12)
    cable = material('朱橙 · 绳索', (.95,.12,.025), .36, 0, .15)
    porcelain = material('雾白 · 陶瓷', (.47,.52,.56), .29, .05)
    metal = material('暖金 · 锚点', (.61,.34,.1), .24, .72)
    graphite = material('石墨 · 展台', (.036,.049,.067), .31, .12)
    base = material('深蓝 · 底板', (.018,.025,.038), .63)
    floor = grid('底板', 2, 2, 80, 80, -.01)
    floor.data.materials.append(base)
    floor.color = base.diffuse_color
    left, right = -1.13, 1.19
    for x in (left, right):
        cylinder('展台', (x,0,.085), 1.12, .17, graphite, .023)
        cylinder('金属嵌线', (x,0,.05), 1.121, .008, metal, .002)
    cloth_wall = sphere('碰撞 · 布料', (left,0,.855), .685, porcelain)
    rope_wall = sphere('碰撞 · 绳索', (right,0,.737), .567, porcelain)
    n = 37
    cloth = grid('01 · XPBD 布料', n, n, 2.08, 1.98, 1.92)
    cloth.location = (left-.04, .008, 0)
    cloth.rotation_euler.z = math.radians(14.)
    cloth.data.materials.append(cloth_mat)
    cloth.data.materials.append(hem)
    cloth.color = cloth_mat.diffuse_color
    for face in cloth.data.polygons:
        x, y = face.index%(n-1), face.index//(n-1)
        face.material_index = int(min(x,y,n-2-x,n-2-y) == 1)
        face.use_smooth = True
    tree, group, md = add(cloth, 'cloth', cloth_wall)
    group.inputs['质量'].default_value = .003
    group.inputs['阻尼'].default_value = 3.6
    group.inputs['碰撞间距'].default_value = .022
    group.inputs['摩擦'].default_value = .61
    group.inputs['弯曲刚度'].default_value = .018
    group.inputs['子步'].default_value = 6
    group.inputs['迭代'].default_value = 5
    subd = cloth.modifiers.new('显示 · 细分', 'SUBSURF')
    subd.levels = 1
    subd.render_levels = 2
    solid = cloth.modifiers.new('显示 · 厚度', 'SOLIDIFY')
    solid.thickness = .006
    cloth.modifiers.active = md

    span, height, count = .932, .78, 53
    def sample(i):
        t = i/(count-1)
        return ((2*t-1)*span, 0, height+.91*math.sin(math.pi*t))
    rope = obj('02 · XPBD 绳索', [sample(i) for i in range(count)],
               edges=[(i,i+1) for i in range(count-1)])
    rope.location.x = right
    rope.color = cable.diffuse_color
    _, controls, rope_md = add(rope, 'rope', rope_wall, [0, count-1])
    controls.inputs['子步'].default_value = 8
    controls.inputs['迭代'].default_value = 6
    controls.inputs['碰撞间距'].default_value = .032
    controls.inputs['阻尼'].default_value = 4.
    controls.inputs['摩擦'].default_value = .65
    cable_display(rope, tree_for, cable)
    rope.modifiers.active = rope_md
    for offset in (-span, span):
        x = right + offset
        cylinder('锚柱', (x,0,(height+.17)/2), .033, height-.17, metal, .005)
        cylinder('锚座', (x,0,.188), .082, .036, metal, .006)
        sphere('固定点', (x,0,height), .056, metal)
    bpy.ops.object.camera_add(location=(2.65,-9.4,4.2))
    cam = ctx.active_object
    cam.name = '相机 · 双台'
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = 5.36
    aim(cam, (0,0,.82))
    scene.camera = cam
    light('左上柔光', (-2.8,-3,5.5), (-.7,0,.7), 3.8, 520, (1,.9,.79))
    light('正面填光', (3.7,-2,3.4), (.8,0,.67), 3., 235, (.83,.91,1))
    light('轮廓光', (-.8,3.2,4.6), (0,0,1), 2.4, 655, (.65,.8,1))
    bpy.ops.object.select_all(action='DESELECT')
    ctx.view_layer.objects.active = cloth
    cloth.select_set(True)
    rope.select_set(True)
    for area in ctx.window.screen.areas:
        if area.type == 'VIEW_3D':
            space = area.spaces.active
            space.region_3d.view_perspective = 'CAMERA'
            space.region_3d.view_camera_zoom = 8
            space.shading.color_type = 'MATERIAL'
            space.shading.show_cavity = True
            space.shading.cavity_type = 'WORLD'
            space.overlay.show_overlays = False
    scene.frame_set(1)
    start = time.perf_counter()
    assert bpy.ops.object.simulation_nodes_cache_bake(selected=True) == {'FINISHED'}
    print('Native bake time', time.perf_counter()-start, flush=True)
    assert len(md.bakes) == len(rope_md.bakes) == 1
    # Check the final subdivided, thickened cloth and swept rope as displayed.
    # Nominal radii are slightly larger than the triangulated sphere surfaces.
    minimum = [1.e6, 1.e6]
    for f in range(1, scene.frame_end+1):
        scene.frame_set(f)
        for i, (target, obstacle, radius) in enumerate(((cloth, cloth_wall, .685), (rope, rope_wall, .567))):
            data = mesh(target)
            center = target.matrix_world.inverted() @ obstacle.location
            coords = np.empty(len(data.vertices)*3, dtype=np.float32)
            data.vertices.foreach_get('co', coords)
            gap = np.linalg.norm(coords.reshape(-1,3)-np.asarray(center), axis=1).min() - radius
            assert np.isfinite(gap)
            minimum[i] = min(minimum[i], float(gap))
    print('Minimum display vertex gap to nominal sphere over 48 frames', minimum, flush=True)
    assert min(minimum) >= -.002
    for f in (1, 7, 14, 28, 48, 37):
        scene.frame_set(f)
        cloth_data, rope_data = mesh(cloth), mesh(rope)
        def bounds(data):
            return tuple(round(fn(v.co.z for v in data.vertices), 4) for fn in (min,max))
        print('FRAME', f, 'cloth', len(cloth_data.vertices), bounds(cloth_data),
              'rope', len(rope_data.vertices), bounds(rope_data), flush=True)
    assert len(cloth_data.vertices) > 10000 and len(rope_data.vertices) == 12*count
    check_assets()
    assert bpy.ops.wm.save_as_mainfile(filepath=str(folder/'qx_xpbd.blend'), compress=True) == {'FINISHED'}
    print('PASS example', flush=True)


def open_and_render(folder, offline):
    result = bpy.ops.wm.open_mainfile(filepath=str(folder/'qx_xpbd.blend'), use_scripts=False, load_ui=False)
    assert result == {'FINISHED'}
    scene = bpy.context.scene
    assert not bpy.data.libraries and not bpy.data.texts and not any(im.filepath for im in bpy.data.images)
    check_assets()
    if offline:
        assert not bpy.qcycles_nodes.is_trusted()
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8 if offline else 16
    scene.render.resolution_percentage = 50 if offline else 100
    scene.render.use_motion_blur = offline
    scene.render.motion_blur_shutter = .2
    cloth, rope = scene.objects['01 · XPBD 布料'], scene.objects['02 · XPBD 绳索']
    for f in (1, 37, 48, 4, 37):
        scene.frame_set(f)
        deps = bpy.context.evaluated_depsgraph_get()
        c = cloth.evaluated_get(deps).data
        r = rope.evaluated_get(deps).data
        z = min(v.co.z for v in c.vertices)
        print('PACKED', f, 'cloth z', z, 'rope count', len(r.vertices), flush=True)
        assert len(c.vertices) > 10000 and len(r.vertices) == 12*53
        assert (z > 1.85 if f == 1 else z < 1.35 if f > 20 else True)
    images = []
    for frame in ((3, 37) if offline else (37,)):
        scene.frame_set(frame)
        out = ((Path.cwd() / f'offline_{frame}.png') if offline else (folder / 'qx_xpbd.png'))
        scene.render.filepath = str(out)
        assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
        image = bpy.data.images.load(str(out), check_existing=False)
        pixels = np.empty(len(image.pixels), np.float32)
        image.pixels.foreach_get(pixels)
        rgba = pixels.reshape((-1, 4))
        assert np.isfinite(rgba).all() and np.all(rgba[:,3] > .999) and np.ptp(rgba[:,0]) > .15
        images.append(rgba[:,:3].copy())
        bpy.data.images.remove(image)
    if offline:
        delta = np.abs(images[0]-images[1])
        changed = int((delta.max(axis=1) > .04).sum())
        print('Motion blur render pixels differing by >0.04 linear', changed, len(delta), flush=True)
        assert changed > .03*len(delta)
    print('PASS Cycles', 'offline with motion blur' if offline else 'installed package', flush=True)
