# SPDX-License-Identifier: GPL-3.0-or-later
"""Run packaged tests in a temporary profile using a trusted local ZIP."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

KEY = 'qx_xpbd@0.1.0'
if '--' not in sys.argv:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('blender', type=Path)
    ap.add_argument('folder', type=Path, help='Directory with qx_xpbd.zip and the example')
    ap.add_argument('--mode', choices=['assets', 'check', 'example', 'render', 'offline', 'all'], default='check')
    args = ap.parse_args()
    folder = args.folder.resolve(strict=True)
    archive = folder / 'qx_xpbd.zip'
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
    print('ZIP', hashlib.sha256(archive.read_bytes()).hexdigest(), flush=True)
    modes = ('check', 'example', 'render', 'offline') if args.mode == 'all' else [args.mode]
    for mode in modes:
        with tempfile.TemporaryDirectory(dir=folder, prefix='session_') as tmp:
            wd = Path(tmp)
            env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                       PYTHONDONTWRITEBYTECODE='1', OPENBLAS_NUM_THREADS='1')
            for name in ('CONFIG', 'EXTENSIONS', 'SCRIPTS', 'DATAFILES'):
                env['BLENDER_USER_' + name] = str(wd / name.lower())
            for name in ('QCYCLES_NODE_DEPS', 'BLENDER_USER_EXTENSIONS_REPOS'):
                env.pop(name, None)
            subprocess.run([args.blender.resolve(strict=True), '-b', '--factory-startup', '--offline-mode',
                            '--disable-autoexec', '-t', '3', '--python-exit-code', '2', '-P', Path(__file__).resolve(),
                            '--', mode, folder], cwd=wd, env=env, check=True, timeout=300)
    sys.exit(0)

import bpy
import numpy as np

mode, folder = sys.argv[-2], Path(sys.argv[-1])
ctx = bpy.context
scene = ctx.scene
api = bpy.qcycles_nodes
repo = next(r for r in ctx.preferences.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path.cwd().name.startswith('session_') and Path(repo.directory).resolve().is_relative_to(Path.cwd())
print('HOST', bpy.app.version_string, bpy.app.build_hash, mode, flush=True)
if mode != 'offline':
    ctx.preferences.extensions.use_node_extensions = True
    assert bpy.ops.extensions.package_install_files(filepath=str(folder / 'qx_xpbd.zip'),
                                                   repo=repo.module, enable_on_install=True) == {'FINISHED'}
    package = next(p for p in api.packages() if p['key'] == KEY)
    assert [node['id'] for node in package['nodes']] == ['cloth', 'rope']
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene.frame_start, scene.frame_end = 1, 24
scene.render.fps = 24
scene.sync_mode = 'NONE'
scene.render.fps_base = 1


def obj(name, vertices, faces=(), edges=()):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, edges, faces)
    data.update()
    result = bpy.data.objects.new(name, data)
    scene.collection.objects.link(result)
    return result


def grid(name, nx, ny, sx, sy, z):
    points = [((x/(nx-1)-.5)*sx, (y/(ny-1)-.5)*sy, z) for y in range(ny) for x in range(nx)]
    faces = [(i, i+1, i+1+nx, i+nx) for i in range(nx*(ny-1)) if i%nx != nx-1]
    return obj(name, points, faces)


def chain(name, n, width, z):
    return obj(name, [((i/(n-1)-.5)*width, 0, z) for i in range(n)], edges=[(i, i+1) for i in range(n-1)])


def tree_for(ob, name):
    tree = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    for direction in ('INPUT','OUTPUT'):
        tree.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
    md = ob.modifiers.new(name, 'NODES')
    md.node_group = tree
    md.bake_target = 'PACKED'
    start = tree.nodes.new('NodeGroupInput')
    dest = tree.nodes.new('NodeGroupOutput')
    start.location, dest.location = (-490, 290), (445, 290)
    return tree, start, dest, md


def check_group(data, effect, *, exact=False):
    spec = next(n for n in package['nodes'] if n['id'] == effect)
    expected = 'XPBD · ' + spec['label']
    assert data.name == expected if exact else data.name.startswith(expected)
    assert data.bl_idname == 'GeometryNodeTree' and not data.library and not data.animation_data
    assert data.asset_data and data.asset_data.description == spec['description'] == data.description
    assert len([n for n in data.nodes if n.get('qx_effect') == effect and n.get('qx_package') == KEY]) == 1
    assert sum(n.type == 'SIMULATION_OUTPUT' for n in data.nodes) == 1
    assert sum(n.type == 'SIMULATION_INPUT' for n in data.nodes) == 1
    assert all(link.is_valid for link in data.links)


def inspect_library(path):
    with bpy.data.libraries.load(str(path), link=False) as (items, dest):
        names = {'XPBD · ' + n['label'] for n in package['nodes']}
        assert set(items.node_groups) == names, items.node_groups
        for kind in ('objects', 'collections', 'scenes', 'materials', 'images', 'texts', 'meshes', 'actions'):
            assert not getattr(items, kind), kind
    with bpy.data.libraries.load(str(path), link=False, assets_only=True) as (items, dest):
        assert set(items.node_groups) == names, items.node_groups
        dest.node_groups = ['XPBD · ' + n['label'] for n in package['nodes']]
    groups = dest.node_groups
    for spec, data in zip(package['nodes'], groups, strict=True):
        check_group(data, spec['id'], exact=True)
    # An append may leave the source Library ID in memory. The imported data
    # must be local, with no linked IDs or other library references.
    assert all(Path(lib.filepath).resolve() == path.resolve() for lib in bpy.data.libraries)
    assert not any(data.library for data in bpy.data.user_map()) and not bpy.data.texts
    return groups


def export_assets():
    # Generate exactly the groups created by the package menu. Neither a scene
    # nor any object, cached frame or external library belongs in the asset file.
    holders = [grid('Asset cloth', 2, 2, 1, 1, 0), chain('Asset rope', 3, 1, 0)]
    groups = [add(ob, effect)[1].node_tree for ob, effect in zip(holders, ('cloth', 'rope'))]
    path = folder / 'assets.blend'
    assert not bpy.data.libraries and not bpy.data.texts
    bpy.data.libraries.write(str(path), set(groups), path_remap='NONE', fake_user=True, compress=True)
    for ob in holders:
        data, outer = ob.data, ob.modifiers[0].node_group
        bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.node_groups.remove(outer)
        bpy.data.meshes.remove(data)
    for data in groups:
        bpy.data.node_groups.remove(data)
    inspect_library(path)
    print('PASS library export, two local assets, metadata and clean dependency set',
          hashlib.sha256(path.read_bytes()).hexdigest(), flush=True)


def check_assets():
    path = Path(sys.modules['bl_ext.user_default.qx_xpbd'].__file__).parent / 'assets.blend'
    groups = inspect_library(path)
    objects = [grid('Asset cloth', 4, 4, 1, 1, .5), chain('Asset rope', 7, 1, .5)]
    for ob, data in zip(objects, groups):
        tree, start, end, _ = tree_for(ob, 'From assets.blend')
        group = tree.nodes.new('GeometryNodeGroup')
        group.node_tree = data
        tree.links.new(start.outputs[0], group.inputs[0])
        tree.links.new(group.outputs[0], end.inputs[0])
    for frame in range(1, 4):
        scene.frame_set(frame)
        for ob in objects:
            coords, velocity, _, _ = snapshot(ob)
            if frame == 1:
                assert np.all(coords[:, 2] == .5)
            else:
                assert np.all(coords[:, 2] < .5) and np.all(velocity[:, 2] < 0)
    for ob in objects:
        data, outer = ob.data, ob.modifiers[0].node_group
        bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.node_groups.remove(outer)
        bpy.data.meshes.remove(data)
    for data in groups:
        bpy.data.node_groups.remove(data)
    scene.frame_set(1)
    print('PASS installed assets.blend, append only, cloth and rope stepped on frames 1-3', flush=True)


def add(ob, effect, wall=None, pin=None):
    tree, start, dest, md = tree_for(ob, 'XPBD · ' + ('布料' if effect == 'cloth' else '绳索'))
    ctx.view_layer.objects.active = ob
    ob.select_set(True)
    # Run the same operator used by the package submenu, in a pinned editor.
    area = next(a for a in ctx.window.screen.areas if a.type in {'VIEW_3D', 'NODE_EDITOR'})
    area.ui_type = 'GeometryNodeTree'
    space = area.spaces.active
    space.pin = True
    space.node_tree = tree
    with ctx.temp_override(area=area, region=next(r for r in area.regions if r.type == 'WINDOW')):
        assert space.edit_tree == tree
        assert bpy.ops.node.qcycles_add(package=KEY, effect=effect) == {'FINISHED'}
    group = tree.nodes.active
    space.pin = False
    area.type = 'VIEW_3D'
    group.location = (10, 290)
    assert group.type == 'GROUP'
    check_group(group.node_tree, effect)
    link = tree.links.new
    link(start.outputs[0], group.inputs[0])
    if wall is not None:
        info = tree.nodes.new('GeometryNodeObjectInfo')
        info.location = (-315, 120)
        info.transform_space = 'RELATIVE'
        info.inputs['Object'].default_value = wall
        info.label = '碰撞 · 相对空间'
        link(info.outputs['Geometry'], group.inputs[1])
        for socket in info.outputs:
            socket.hide = not socket.is_linked
    if pin is not None:
        mask = ob.data.attributes.new('anchor', 'BOOLEAN', 'POINT')
        for i in pin:
            mask.data[i].value = True
        named = tree.nodes.new('GeometryNodeInputNamedAttribute')
        named.data_type = 'BOOLEAN'
        named.label = '固定 · 点域'
        named.location = (-300, -200)
        named.inputs['Name'].default_value = 'anchor'
        link(named.outputs[0], group.inputs['固定'])
    link(group.outputs[0], dest.inputs[0])
    for n in tree.nodes:
        n.select = n == group
    tree.nodes.active = group
    return tree, group, md


def mesh(ob):
    return ob.evaluated_get(ctx.evaluated_depsgraph_get()).data


def snapshot(ob, frame=None):
    if frame is not None:
        scene.frame_set(frame)
    data = mesh(ob)
    assert 'xpbd_strain' in data.attributes, (ob.name, scene.frame_current, api.status(KEY))
    assert 'qxp_rest' not in data.attributes
    assert len(data.vertices) == len(ob.data.vertices) and len(data.edges) == len(ob.data.edges)
    positions = np.asarray([v.co[:] for v in data.vertices])
    velocity = np.asarray([v.vector[:] for v in data.attributes['velocity'].data])
    touched = np.asarray([v.value for v in data.attributes['xpbd_contact'].data])
    strain = np.asarray([v.value for v in data.attributes['xpbd_strain'].data])
    assert np.isfinite(positions).all() and np.isfinite(velocity).all() and np.isfinite(strain).all()
    return positions, velocity, touched, strain


def identical(a, b):
    for x, y in zip(a, b):
        assert np.array_equal(x, y), (x, y)


def checks():
    global scene
    ctx.preferences.view.language = 'zh_HANS'
    ground = grid('Floor', 2, 2, 6, 6, 0)
    cloth = grid('Cloth', 9, 7, 1.6, 1.2, .25)
    ids = cloth.data.attributes.new('id', 'INT', 'POINT')
    for j, v in enumerate(ids.data):
        v.value = j*7-923
    cloth.data.uv_layers.new(name='UVMap')
    cloth.data.materials.append(bpy.data.materials.new('Fabric'))
    tree, group, md = add(cloth, 'cloth', ground)
    assert group.inputs['子步'].default_value == 5 and group.inputs['迭代'].default_value == 4
    assert group.inputs['启用碰撞'].default_value and group.inputs['加速度'].default_value[2] < -9.
    rope = chain('Rope', 21, 1.4, .32)
    _, rg, _ = add(rope, 'rope', ground, [0, 20])
    free = grid('No collision', 5, 5, 1, 1, .25)
    _, fg, _ = add(free, 'cloth')
    frames = {}
    for f in range(1, 25):
        state = snapshot(cloth, f)
        frames[f] = state
        r = snapshot(rope)
        assert np.array_equal(r[0][[0,-1]], np.asarray([v.co[:] for v in rope.data.vertices])[[0,-1]])
        assert state[0][:,2].min() >= .015-1.e-5
        if f in (1, 2, 8, 12, 24):
            print('frame', f, 'cloth z', state[0][:,2].min(), 'contacts', sum(state[2]),
                  'rope z', r[0][:,2].min(), 'free', snapshot(free)[0][:,2].min(), flush=True)
    assert state[2].all() and abs(state[0][:,2].max()-.015) < 1.e-5 and r[0][:,2].min() < .30
    assert snapshot(free)[0][:,2].max() < -1.0
    data = mesh(cloth)
    assert len(data.uv_layers) == 1 and data.materials[0].name == 'Fabric'
    assert [v.value for v in data.attributes['id'].data] == [j*7-923 for j in range(len(data.vertices))]
    print('PASS add operator, cloth contact, rope anchors, empty collider, UV/material/id', flush=True)
    for f in (24, 24, 11, 2, 17, 24):
        identical(snapshot(cloth, f), frames[f])
    for i in range(3):
        cloth.update_tag()
        identical(snapshot(cloth), frames[24])
    print('PASS rewind and refresh', flush=True)
    ground.location.z = .04
    moved = snapshot(cloth)
    assert abs(moved[0][:,2].min()-.055) < 1.e-5, moved[0][:,2]
    ground.location.z = 0
    identical(snapshot(cloth), frames[24])
    print('PASS moving floor, same-frame restore', flush=True)

    scene.frame_set(1)
    group.inputs['启用碰撞'].default_value = False
    for i in range(1, 11):
        drop = snapshot(cloth, i)
    assert drop[0][:,2].max() < -.3 and not np.any(drop[2])
    group.inputs['启用碰撞'].default_value = True
    scene.frame_set(1)
    for i in range(1, 11):
        identical(snapshot(cloth, i), frames[i])
    print('PASS native Boolean toggle, restore from first frame', flush=True)
    scene.frame_set(1)
    # Sample a real native position field on the upstream mesh and edit edge gains.
    position = tree.nodes.new('GeometryNodeInputPosition')
    tree.links.new(position.outputs[0], group.inputs['加速度'])
    group.inputs['边刚度倍率'].default_value = 0.
    group.inputs['弯曲刚度'].default_value = 0.
    group.inputs['阻尼'].default_value = 0.
    initial = snapshot(cloth, 1)
    driven = snapshot(cloth, 2)
    assert np.max(abs(driven[1]-initial[0]/24)) < 2.e-6, driven[1]
    assert np.max(driven[3]) > 1.e-4
    group.inputs['边刚度倍率'].default_value = 1.
    stiff = snapshot(cloth, 2)
    assert np.max(abs(stiff[3])) < .5*np.max(abs(driven[3]))
    group.inputs['边刚度倍率'].default_value = 0.
    identical(snapshot(cloth, 2), driven)
    edge_weight = cloth.data.attributes.new('edge_weight', 'FLOAT', 'EDGE')
    for i, v in enumerate(edge_weight.data):
        v.value = float(i%3 == 0)
    gain = tree.nodes.new('GeometryNodeInputNamedAttribute')
    gain.data_type = 'FLOAT'
    gain.inputs['Name'].default_value = 'edge_weight'
    tree.links.new(gain.outputs[0], group.inputs['边刚度倍率'])
    varying = snapshot(cloth, 2)
    assert np.ptp(varying[3]) > 1.e-5 and not np.array_equal(varying[3], stiff[3])
    tree.nodes.remove(gain)
    tree.nodes.remove(position)
    group.inputs['边刚度倍率'].default_value = 1.
    group.inputs['弯曲刚度'].default_value = .025
    group.inputs['阻尼'].default_value = 1.25
    print('PASS point field, edge gain, same-frame edit and recovery', flush=True)
    # A second, separately cached modifier follows all input vertices as pins.
    scene.frame_set(1)
    _, follower, second = add(cloth, 'cloth')
    follower.inputs['固定'].default_value = True
    for i in range(1, 9):
        assert np.array_equal(snapshot(cloth, i)[0], frames[i][0])
    cloth.modifiers.remove(second)
    scene.frame_set(1)
    api.cancel(KEY)
    for i in range(1, 9):
        identical(snapshot(cloth, i), frames[i])
    print('PASS two modifiers, previous state on worker restart', flush=True)

    # A controlled malformed rope cannot supply or overwrite a valid simulation.
    scene.frame_set(1)
    bad = obj('Branch', [(0,0,.5), (1,0,.5), (0,1,.5), (-1,0,.5)],
              edges=[(0,1), (0,2), (0,3)])
    _, _, bad_md = add(bad, 'rope')
    assert 'xpbd_strain' not in mesh(bad).attributes
    status = api.status(KEY)
    print('REJECT', status['message'], flush=True)
    assert 'ROPE_BRANCH' in status['message']
    bpy.data.objects.remove(bad, do_unlink=True)
    scene.frame_set(1)
    for i in range(1, 9):
        identical(snapshot(cloth, i), frames[i])
    print('PASS invalid input rejection and clean retry', flush=True)
    bpy.data.objects.remove(free, do_unlink=True)
    bpy.data.objects.remove(rope, do_unlink=True)
    ctx.view_layer.objects.active = cloth
    cloth.select_set(True)
    scene.frame_set(1)
    second_floor = grid('New topology', 3, 3, 6, 6, 0)
    old = ground.data
    ground.data = second_floor.data
    identical(snapshot(cloth, 2), frames[2])
    status = api.status(KEY)
    assert 'WARNING Collider topology changed' in status['message'], status
    ground.data = old
    bpy.data.objects.remove(second_floor, do_unlink=True)
    scene.frame_set(1)
    print('PASS collider topology warning, static fallback', flush=True)
    assert bpy.ops.object.simulation_nodes_cache_bake(selected=False) == {'FINISHED'}
    for i in range(1, 25):
        identical(snapshot(cloth, i), frames[i])
    testfile = str(Path.cwd() / 'test-packed.blend')
    assert bpy.ops.wm.save_as_mainfile(filepath=testfile, compress=True) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=testfile, use_scripts=False, load_ui=False) == {'FINISHED'}
    scene = bpy.context.scene
    cloth = scene.objects['Cloth']
    for i in range(24, 0, -1):
        identical(snapshot(cloth, i), frames[i])
    print('PASS packed 24-frame simulation, reopen, compare backwards', flush=True)
    bpy.data.objects.remove(cloth, do_unlink=True)
    scene.frame_set(1)
    dense = grid('Dense', 101, 101, 2., 2., .4)
    _, controls, _ = add(dense, 'cloth')
    snapshot(dense, 1)
    start = time.perf_counter()
    for f in range(2, 7):
        baseline = snapshot(dense, f)
    print('Dense 10201 vertices, 5 frames incl Python readback', time.perf_counter()-start, flush=True)
    controls.inputs['子步'].default_value = 64
    controls.inputs['迭代'].default_value = 64
    assert 'xpbd_strain' not in mesh(dense).attributes
    assert 'SOLVER_BUDGET' in api.status(KEY)['message']
    controls.inputs['子步'].default_value = 5
    controls.inputs['迭代'].default_value = 4
    identical(snapshot(dense), baseline)
    print('PASS resource rejection and exact same-frame recovery', flush=True)



if mode == 'assets':
    export_assets()
elif mode == 'check':
    check_assets()
    checks()
else:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import example
    if mode == 'example':
        example.build(folder, grid, obj, add, tree_for, mesh)
    else:
        example.open_and_render(folder, mode == 'offline')
