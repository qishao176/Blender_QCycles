# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a test-only extension and run it in a clean, offline QCycles Blender."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import zipfile


SRC = Path(__file__).resolve().parent
ROOT = SRC.parents[3]
KEY = 'qx_variable_test@0.1.0'
CASES = dict(re.findall(r'^QX_CASE\((\w+), "([^"]+)"\)$', (SRC / 'faults.inc').read_text('utf8'), re.M))
assert next(iter(CASES)) == 'Good'
EFFECTS = ('mesh', 'points', 'read', 'point_read', 'step', 'point_move',
           'grid_int', 'grid_bool', 'grid_float', 'grid_vector', 'mixed_controls', 'copy_controls', 'route_refs', 'private_refs',
           'write_curves', 'read_curves', 'write_instances', 'remap_instances')
EFFECTS += tuple(f'{prefix}_{kind}' for prefix in ('create', 'volume')
                 for kind in ('float', 'vector', 'int', 'bool'))
SUITES = ('valid', 'invalid', 'inputs', 'transaction', 'stress', 'lifecycle',
          'native_io', 'controls', 'grids', 'references', 'components', 'packed')
MANIFEST = """schema_version = "1.0.0"
id = "qx_variable_test"
version = "0.1.0"
name = "Variable Geometry Test"
tagline = "Isolated regression fixtures for the geometry worker protocol"
maintainer = "QCycles"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-2.0-or-later"]
platforms = ["windows-x64"]
"""
INIT = """# SPDX-License-Identifier: GPL-2.0-or-later
import bpy

def register():
    bpy.qcycles_nodes.register_node_module(__package__, __file__)

def unregister():
    bpy.qcycles_nodes.unregister_node_module(__package__)
"""


def descriptor():
    columns = [dict(name=name, domain=domain, type=typ) for name, domain, typ in (
        ('id', 'POINT', 'INT'), ('velocity', 'POINT', 'VECTOR'), ('marked', 'EDGE', 'BOOL'),
        ('ratio', 'FACE', 'FLOAT'), ('uvtest', 'CORNER', 'VECTOR'))]

    def geom(name, points, attrs):
        return dict(id=name, name=name.title(), type='NodeSocketGeometry',
                    structure='POINTS' if points else 'MESH',
                    attributes=columns[:2 if points else 5] if attrs else [])

    def scalar(name, suffix, default):
        return dict(id=name, name=name.replace('_', ' ').title(), structure='SINGLE',
                    type='NodeSocket' + suffix, default=default)

    def native(name, kind):
        socket = geom(name, True, False)
        socket['structure'] = kind
        if kind == 'CURVES':
            socket['attributes'] = [dict(name='radius', domain='POINT', type='FLOAT'),
                                    dict(name='cyclic', domain='CURVE', type='BOOL')]
        else:
            socket['attributes'] = [dict(name='id', domain='INSTANCE', type='INT')]
            if name == 'result':
                socket['from'] = 'source'
        return socket

    def reference(name, kind='Bundle', **options):
        return dict(id=name, name=name.title(), type='NodeSocket' + kind, structure='SINGLE', **options)

    nodes = []
    for effect in EFFECTS:
        inputs = [geom('source', effect == 'point_read', effect in ('read', 'point_read')),
                  scalar('count', 'Int', 3), scalar('fault', 'Int', 0), scalar('enabled', 'Bool', True),
                  scalar('delta_time' if effect == 'step' else 'offset', 'Float', 0.0)]
        outputs = [geom('result', effect in ('points', 'point_read'), True)]
        if effect == 'point_move':
            key = dict(name='ctrl_id', domain='POINT', type='INT')
            vector = dict(name='displace', domain='POINT', type='VECTOR')
            inputs = [geom('source', True, False), scalar('gain', 'Float', 1.0)]
            outputs = [geom('result', True, False)]
            inputs[0]['attributes'] = [key, vector]
            outputs[0]['attributes'] = [key]
        if effect in ('write_curves', 'write_instances'):
            inputs = [geom('source', True, False), scalar('fault', 'Int', 0)]
            outputs = [native('result', 'CURVES' if effect == 'write_curves' else 'INSTANCES')]
        if effect == 'route_refs':
            inputs = [reference('a'), reference('b'), reference('fn', 'Closure'), scalar('pick', 'Int', 0)]
            outputs = [reference('chosen', mute='a'), reference('call', 'Closure')]
        if effect == 'private_refs':
            inputs = [reference('resource', private_type='opaque', version=1)]
            outputs = [reference('result', private_type='opaque', version=1)]
        if effect.startswith(('create_', 'volume_')):
            prefix, kind = effect.split('_')
            inputs = [scalar('count', 'Int', 3), scalar('fault', 'Int', 0)]
            out = dict(id='result', name='Result', grid_name='density', voxel_size=0.5)
            if prefix == 'volume':
                out.update(type='NodeSocketGeometry', structure='VOLUME', grid_type=kind.upper())
            else:
                out.update(type='NodeSocket' + kind.title(), structure='GRID')
            outputs = [out]
        if effect.startswith('grid_'):
            typ = 'NodeSocket' + effect[5:].title()
            inputs = [dict(id='source', name='Source', type=typ, structure='GRID'),
                      scalar('gain', 'Float', 2.0)]
            outputs = [dict(id='result', name='Result', type=typ, structure='GRID', **{'from': 'source'})]
        if effect in ('mixed_controls', 'copy_controls'):
            cols = [dict(name=k, domain=d, type=t) for d, t, names in (
                ('POINT', 'VECTOR', ('handle_left', 'handle_right')),
                ('POINT', 'INT', ('handle_type_left', 'handle_type_right')),
                ('POINT', 'FLOAT', ('nurbs_weight', 'radius', 'tilt')),
                ('CURVE', 'INT', ('nurbs_order', 'knots_mode', 'resolution')),
                ('CURVE', 'BOOL', ('cyclic',)), ('KNOT', 'FLOAT', ('nurbs_knots',)))
                for k in names]
            outputs = [dict(native('result', 'CURVES'), attributes=cols)]
            inputs = ([dict(native('source', 'CURVES'), attributes=cols)] if effect == 'copy_controls'
                      else [geom('source', True, False), scalar('fault', 'Int', 0)])
        if effect == 'read_curves':
            inputs = [native('source', 'CURVES')]
            outputs = [geom('result', True, False)]
        if effect == 'remap_instances':
            inputs = [native('source', 'INSTANCES')]
            outputs = [native('result', 'INSTANCES')]
        schema = dict(version=1, tree='GeometryNodeTree', inputs=inputs, outputs=outputs)
        node = dict(id=effect, label=effect.replace('_', ' ').title(), schema=schema)
        if effect == 'step':
            node['simulation'] = 'step'
        nodes.append(node)
    # One million points through both writer and reader needs about 229 MiB including
    # the host's staging estimate. The 4M-point rejected declaration never allocates it.
    return dict(id='qx_variable_test', version='0.1.0', protocol=1, platform='windows-x64',
                worker='worker.exe', dependencies={}, budget_mb=248, worker_memory_mb=128,
                timeout_ms=2000, nodes=nodes)


def build(folder, vsdevcmd, env, *, replay=False):
    cmd = ['cl', '/nologo', '/std:c++17', '/utf-8', '/O2', '/MT', '/EHsc', '/W3',
           '/I' + str(ROOT / 'tools/qcycles_nodes'), '/I' + str(ROOT / 'source/blender/nodes'),
           str(SRC / 'worker.cc'), '/Fe:worker.exe']
    if replay:
        cmd[-2:] = [str(ROOT / 'tools/qcycles_nodes/replay/replay.cc'), '/Fe:qx_replay.exe']
    if vsdevcmd:
        # Batch files live in the disposable build directory, including all object files.
        batch = folder / 'build.cmd'
        batch.write_text('@echo off\ncall "%QX_TEST_VSDEV%" -arch=x64 -host_arch=x64 || exit /b 1\n' +
                         subprocess.list2cmdline(cmd) + '\n', encoding='utf8')
        env['QX_TEST_VSDEV'] = str(vsdevcmd.resolve(strict=True))
        cmd = ['cmd.exe', '/d', '/c', 'build.cmd']
    subprocess.run(cmd, cwd=folder, env=env, check=True, timeout=120)
    if replay:
        return
    archive = folder / 'qx_variable_test.zip'
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as z:
        z.writestr('blender_manifest.toml', MANIFEST)
        z.writestr('__init__.py', INIT)
        z.writestr('nodes.json', json.dumps(descriptor()))
        z.write(folder / 'worker.exe', 'worker.exe')
    return archive


def launch():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('blender', type=Path)
    parser.add_argument('workdir', type=Path)
    parser.add_argument('--vsdevcmd', type=Path, help='VsDevCmd.bat, optional if x64 cl.exe is on PATH')
    parser.add_argument('--suite', choices=(*SUITES, 'all', 'capture'), default='all')
    parser.add_argument('--example', type=Path, help='Save the components example in a new directory')
    args = parser.parse_args()
    blender = args.blender.resolve(strict=True)
    print('HOST SHA256', hashlib.sha256(blender.read_bytes()).hexdigest(), flush=True)
    args.workdir.mkdir(parents=True, exist_ok=True)
    if args.example and args.suite != 'components':
        parser.error('--example requires --suite components')
    if args.example:
        args.example = args.example.resolve()
        args.example.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=args.workdir.resolve(), prefix='qx_variable_') as tmp:
        wd = Path(tmp)
        env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   PYTHONDONTWRITEBYTECODE='1', OPENBLAS_NUM_THREADS='1', QCYCLES_NODE_STAGING_MB='256')
        for name in ('CONFIG', 'EXTENSIONS', 'SCRIPTS', 'DATAFILES'):
            env['BLENDER_USER_' + name] = str(wd / name.lower())
        for name in ('QCYCLES_NODE_DEPS', 'BLENDER_USER_EXTENSIONS_REPOS'):
            env.pop(name, None)
        archive = build(wd, args.vsdevcmd, env)
        if args.suite == 'capture':
            build(wd, args.vsdevcmd, env, replay=True)
            env['QCYCLES_NODE_CAPTURE_DIR'] = str(wd / 'capture')
        if args.example:
            env['QX_TEST_EXAMPLE'] = str(args.example)
        else:
            env.pop('QX_TEST_EXAMPLE', None)
        try:
            subprocess.run([blender, '-b', '--factory-startup', '--offline-mode', '--disable-autoexec',
                        '-t', '2', '--python-exit-code', '2', '-P', Path(__file__).resolve(),
                        '--', args.suite, archive], cwd=wd, env=env, check=True, timeout=180)
        finally:
            for crash in wd.glob('*.crash.txt'):
                print(crash.read_text('utf8', errors='replace')[:3500], flush=True)


if '--' not in sys.argv:
    launch()
    sys.exit(0)


import bpy

suite, archive = sys.argv[-2], Path(sys.argv[-1])
ctx = bpy.context
scene = ctx.scene
api = bpy.qcycles_nodes
repo = next(r for r in ctx.preferences.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path.cwd().name.startswith('qx_variable_') and Path(repo.directory).resolve().is_relative_to(Path.cwd())
assert archive.resolve().parent == Path.cwd()
assert 'variable_mesh_v1' in api.FEATURES
ctx.preferences.extensions.use_node_extensions = True
assert bpy.ops.extensions.package_install_files(filepath=str(archive), repo=repo.module,
                                               enable_on_install=True) == {'FINISHED'}
package = next(p for p in api.packages() if p['key'] == KEY)
assert tuple(node['id'] for node in package['nodes']) == EFFECTS
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene.frame_start, scene.frame_end = 1, 64
scene.render.fps, scene.render.fps_base = 24, 1
scene.sync_mode = 'NONE'
print('HOST', bpy.app.version_string, bpy.app.build_hash, suite, flush=True)


def geometry(effect='mesh', *, reader=False, simulate=False):
    mesh = bpy.data.meshes.new('Original')
    mesh.from_pydata([(-17, 0, 0), (-16, 0, 0), (-15, 1, 0)], [], [(0, 1, 2)])
    mesh.update()
    mesh.attributes.new('source_tag', 'INT', 'POINT').data[0].value = 1701
    ob = bpy.data.objects.new('Fixture', mesh)
    scene.collection.objects.link(ob)
    tree = bpy.data.node_groups.new('Variable Geometry', 'GeometryNodeTree')
    for direction in ('INPUT', 'OUTPUT'):
        tree.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
    md = ob.modifiers.new('Regression', 'NODES')
    md.node_group = tree
    first = tree.nodes.new('NodeGroupInput').outputs[0]
    dest = tree.nodes.new('NodeGroupOutput').inputs[0]
    link = tree.links.new
    node = api.new(tree, KEY, effect)
    assert [s.bl_idname for s in node.inputs] == [
        'NodeSocketGeometry', 'NodeSocketInt', 'NodeSocketInt', 'NodeSocketBool', 'NodeSocketFloat']
    assert node.inputs[1].default_value == 3 and node.inputs[3].default_value is True
    if simulate:
        begin = tree.nodes.new('GeometryNodeSimulationInput')
        end = tree.nodes.new('GeometryNodeSimulationOutput')
        assert begin.pair_with_output(end)
        end.state_items[0].name = 'State'
        link(first, begin.inputs['State'])
        link(begin.outputs['State'], node.inputs[0])
        link(begin.outputs[0], node.inputs[4])
        link(node.outputs[0], end.inputs['State'])
        current = end.outputs['State']
    else:
        link(first, node.inputs[0])
        current = node.outputs[0]
        node.inputs[4].default_value = 5
    second = None
    if reader:
        second = api.new(tree, KEY, 'point_read' if effect == 'points' else 'read')
        link(current, second.inputs[0])
        current = second.outputs[0]
    if effect == 'points':
        convert = tree.nodes.new('GeometryNodePointsToVertices')
        link(current, convert.inputs[0])
        current = convert.outputs[0]
    link(current, dest)
    return ob, node, second


def remove(ob):
    tree = ob.modifiers[0].node_group
    mesh = ob.data
    bpy.data.objects.remove(ob, do_unlink=True)
    bpy.data.node_groups.remove(tree)
    bpy.data.meshes.remove(mesh)


def evaluated(ob):
    return ob.evaluated_get(ctx.evaluated_depsgraph_get()).data


def check_data(mesh, count, x, *, points=False):
    attrs = mesh.attributes
    assert 'source_tag' not in attrs, api.status(KEY)
    assert len(mesh.vertices) == count, (len(mesh.vertices), count, api.status(KEY))
    triangle = not points and count >= 3
    assert (len(mesh.edges), len(mesh.polygons), len(mesh.loops)) == ((3, 1, 3) if triangle else (0, 0, 0))
    if count:
        assert attrs['id'].domain == 'POINT' and attrs['id'].data_type == 'INT'
        assert attrs['velocity'].domain == 'POINT' and attrs['velocity'].data_type == 'FLOAT_VECTOR'
        for i in {0, count // 2, count - 1}:
            assert tuple(mesh.vertices[i].co) == (x + i, float(i == 2), 0), (i, tuple(mesh.vertices[i].co), x)
            assert attrs['id'].data[i].value == -i - 1
            assert tuple(attrs['velocity'].data[i].vector) == (.125, i, -3)
    if triangle:
        assert tuple(mesh.polygons[0].vertices) == (0, 1, 2)
        assert attrs['marked'].domain == 'EDGE' and attrs['marked'].data_type == 'BOOLEAN'
        assert [b.value for b in attrs['marked'].data] == [False, True, False]
        assert attrs['ratio'].domain == 'FACE' and attrs['ratio'].data[0].value == .625
        assert attrs['uvtest'].domain == 'CORNER'
        assert [tuple(c.vector) for c in attrs['uvtest'].data] == [(i, .5, 2) for i in range(3)]


def check_original(mesh):
    assert len(mesh.vertices) == 3 and 'source_tag' in mesh.attributes, api.status(KEY)
    assert mesh.attributes['source_tag'].data[0].value == 1701
    assert tuple(mesh.vertices[0].co) == (-17, 0, 0)
    assert tuple(mesh.polygons[0].vertices) == (0, 1, 2)


def valid():
    # A mode switch changes the panel without removing links, socket identity or values.
    ob, node, _ = geometry()
    node.inputs[1].default_value = 7
    original = [(s.identifier, s.as_pointer()) for s in (*node.inputs, *node.outputs)]
    api.refresh_panel(node, inputs={'enabled'}, outputs=set())
    assert node.inputs[0].is_linked and not node.inputs[0].hide
    assert node.outputs[0].is_linked and not node.outputs[0].hide
    assert node.inputs[1].hide and not node.inputs[3].hide
    try:
        api.refresh_panel(node, inputs={'count'}, outputs={'unknown'})
    except ValueError:
        assert node.inputs[1].hide
    else:
        raise AssertionError('unknown panel socket accepted')
    api.refresh_panel(node, inputs={s.identifier for s in node.inputs})
    assert original == [(s.identifier, s.as_pointer()) for s in (*node.inputs, *node.outputs)]
    assert not node.inputs[1].hide and node.inputs[1].default_value == 7
    remove(ob)
    for effect in ('mesh', 'points'):
        for reader in (False, True):
            ob, node, second = geometry(effect, reader=reader)
            for n in (0, 1, 2, 3, 13, 0, 3):
                node.inputs[1].default_value = n
                if reader:
                    second.inputs[1].default_value = n
                mesh = evaluated(ob)
                assert api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
                check_data(mesh, n, -12, points=effect == 'points')
            node.inputs[3].default_value = False
            check_data(evaluated(ob), 3, -17, points=effect == 'points')
            target = second if reader else node
            pid = api.status(KEY)['pid']
            target.inputs[2].default_value = tuple(CASES).index('WarningOutput')
            check_data(evaluated(ob), 3, -17, points=effect == 'points')
            info = api.status(KEY)
            assert info['pid'] == pid and CASES['WarningOutput'] in info['message'], info
            target.inputs[2].default_value = 0
            check_data(evaluated(ob), 3, -17, points=effect == 'points')
            assert api.status(KEY)['message'].endswith(' OK')
            print('PASS', effect, 'reader', reader, 'empty, loose, triangle, typed columns, bool, warning', flush=True)
            remove(ob)


def rejected(ob, name, frame=None):
    # Wait on the test worker's lifetime, not a PID comparison (Windows may
    # reuse a PID). This handle confers synchronization rights only.
    initial = api.status(KEY)
    assert initial['pid'] and initial['pid'] != os.getpid(), initial
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x100000, 0, initial['pid']))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        result = inject(ob, name, frame)
        assert kernel.WaitForSingleObject(handle, 3000) == 0, (name, 'worker still alive')
    finally:
        kernel.CloseHandle(handle)
    return result


def inject(ob, name, frame):
    timer = None
    if name == 'FillCancel':
        timer = threading.Timer(.2, api.cancel, (KEY,))
        timer.start()
    start = time.perf_counter()
    try:
        if frame is not None:
            scene.frame_set(frame)
        mesh = evaluated(ob)
    finally:
        if timer:
            timer.join()
    elapsed = time.perf_counter() - start
    state = api.status(KEY)
    assert CASES[name] in state['message'], (name, state)
    check_original(mesh)
    assert not state['pid'], state
    if name == 'FillCancel':
        assert elapsed < 1.8, elapsed
    if name == 'FillTimeout':
        assert 1.7 < elapsed < 5.5, elapsed
    return f'{state["message"]} {elapsed*1000:.1f} ms'


def invalid():
    for effect in ('mesh', 'points'):
        ob, node, _ = geometry(effect)
        check_data(evaluated(ob), 3, -12, points=effect == 'points')
        for i, name in enumerate(CASES):
            if name in ('Good', 'WarningOutput') or (effect == 'points' and name not in {
                    'EdgesWithoutPoints', 'NanPosition', 'InfiniteVelocity', 'OverBudget'}):
                continue
            node.inputs[2].default_value = i
            generation = api.status(KEY)['generation']
            state = rejected(ob, name)
            node.inputs[2].default_value = 0
            check_data(evaluated(ob), 3, -12, points=effect == 'points')
            after = api.status(KEY)
            assert after['message'].endswith(' OK') and after['pid'] and after['generation'] != generation, after
            print('PASS', name, state, 'retired and recovered', flush=True)
        remove(ob)


def inputs():
    ob, node, _ = geometry('read')
    attrs = ob.data.attributes

    def expect(reason):
        ob.data.update()
        initial = api.status(KEY)
        before = initial['requests']
        check_original(evaluated(ob))
        state = api.status(KEY)
        assert reason in state['message'] and state['requests'] == before, state
        assert state['pid'] == initial['pid'] and state['generation'] == initial['generation'], state
        print('PASS input rejected before IPC, worker unchanged', reason, flush=True)

    expect('MISSING_ATTRIBUTE id')
    attrs.new('id', 'INT', 'POINT')
    for i, item in enumerate(attrs['id'].data):
        item.value = -i - 1
    attrs.new('velocity', 'FLOAT_VECTOR', 'POINT')
    for i, item in enumerate(attrs['velocity'].data):
        item.vector = (.125, i, -3)
    attrs.new('marked', 'BOOLEAN', 'FACE')
    expect('MISSING_ATTRIBUTE marked')
    attrs.remove(attrs['marked'])
    # Native field access normally permits implicit type conversion. These
    # wire columns must reject it even if every converted value would be valid.
    attrs.new('marked', 'INT', 'EDGE').data[1].value = 1
    expect('ATTRIBUTE_TYPE_OR_MEMORY marked')
    attrs.remove(attrs['marked'])
    attrs.new('marked', 'BOOLEAN', 'EDGE').data[1].value = True
    attrs.new('ratio', 'BOOLEAN', 'FACE')
    expect('ATTRIBUTE_TYPE_OR_MEMORY ratio')
    attrs.remove(attrs['ratio'])
    attrs.new('ratio', 'FLOAT', 'FACE').data[0].value = .625
    attrs.new('uvtest', 'FLOAT', 'CORNER')
    expect('ATTRIBUTE_TYPE_OR_MEMORY uvtest')
    attrs.remove(attrs['uvtest'])
    attrs.new('uvtest', 'FLOAT_VECTOR', 'CORNER')
    for i, item in enumerate(attrs['uvtest'].data):
        item.vector = (i, .5, 2)
    ob.data.update()
    check_data(evaluated(ob), 3, -12)
    attrs['ratio'].data.foreach_set('value', [float('nan')])
    expect('NON_FINITE_INPUT')
    attrs['ratio'].data[0].value = .625
    ob.data.update()
    check_data(evaluated(ob), 3, -12)
    print('PASS corrected attributes accepted', flush=True)
    remove(ob)


def transaction():
    scene.frame_set(1)
    ob, node, second = geometry('step', reader=True, simulate=True)
    errors = ('DescribeGuard', 'FillGuard', 'EdgeOutside',
              'NotBool', 'NanPosition', 'FillOom', 'FillGpuOom', 'FillExit', 'FillAbort', 'FillCancel', 'FillTimeout')
    fault = second.inputs[2]
    for f in range(1, len(errors) * 2 + 3):
        fault.default_value = tuple(CASES).index(errors[f // 2 - 1]) if f % 2 == 0 and f <= len(errors)*2 else 0
        fault.keyframe_insert('default_value', frame=f)

    def check(f, x):
        scene.frame_set(f)
        check_data(evaluated(ob), 3, x)

    check(1, -17)
    for i, name in enumerate(errors, 1):
        state = rejected(ob, name, frame=i*2)
        # Native Blender clamps a jump to one frame of elapsed time. If the failed
        # frame had leaked into history, x would advance by two instead of one.
        x = -17 + i
        check(i*2 + 1, x)
        ob.update_tag()
        check_data(evaluated(ob), 3, x)
        print('PASS rollback', name, state, 'next x', x, flush=True)
    check(len(errors)*2 + 2, -16 + len(errors))
    for i in (3, 1, len(errors), 0):
        check(i*2 + 1, -17 + i)
    # Reaching frame 1 resets invalid (gapped) simulation history by design.
    check(7, -16)
    print('PASS transaction, same-frame refresh and committed-frame rewind', flush=True)
    remove(ob)


def lifecycle():
    global scene
    for effect in ('mesh', 'points', 'step'):
        simulate = effect == 'step'
        points = effect == 'points'
        scene.frame_set(1)
        ob, node, second = geometry(effect, reader=True, simulate=simulate)
        driver = bpy.data.objects.new('Live driver', None)
        scene.collection.objects.link(driver)
        tree = ob.modifiers[0].node_group
        info = tree.nodes.new('GeometryNodeObjectInfo')
        info.inputs['Object'].default_value = driver
        if simulate:
            split = tree.nodes.new('ShaderNodeSeparateXYZ')
            tree.links.new(info.outputs['Location'], split.inputs[0])
            # Scale the real simulation-zone delta from another object.
            driver.location.x = 1
            factor = tree.nodes.new('ShaderNodeMath')
            factor.operation = 'MULTIPLY'
            tree.links.new(node.inputs[4].links[0].from_socket, factor.inputs[0])
            tree.links.new(split.outputs[0], factor.inputs[1])
            tree.links.new(factor.outputs[0], node.inputs[4])
        else:
            # Ordinary nodes have no clock. Only current inputs may change output.
            translate = tree.nodes.new('GeometryNodeTransform')
            tree.links.new(node.inputs[0].links[0].from_socket, translate.inputs[0])
            tree.links.new(info.outputs['Location'], translate.inputs['Translation'])
            tree.links.new(translate.outputs[0], node.inputs[0])
            for f in range(1, 7):
                node.inputs[4].default_value = f - 1
                node.inputs[4].keyframe_insert('default_value', frame=f)

        def check(x, n=3):
            check_data(evaluated(ob), n, x, points=points)

        for f in (1, 2, 3, 4, 5, 6, 6, 3, 2, 5, 4):
            scene.frame_set(f)
            for _ in range(3):
                check(-18 + f)
        # Marking the object edited, even at the same value, invalidates future
        # simulation frames. Exercise this separately from read-only scrubbing.
        for _ in range(3):
            ob.update_tag()
            check(-14)
        for delta in (1, -.5, 0):
            driver.location.x = (1 if simulate else 0) + delta
            check(-14 + delta)
            check(-14 + delta)
        if simulate:
            # Change an already-visited frame and ensure future history is dropped.
            driver.location.x = 2
            check(-13)
            scene.frame_set(5)
            check(-11)
            scene.frame_set(6)
            check(-9)
            driver.location.x = 1
            scene.frame_set(1)
            check(-17)
            for frame in (2, 3, 4):
                scene.frame_set(frame)
                check(-18 + frame)
        else:
            for delta in (1.5, -2, 0):
                ob.data.vertices[0].co.x = -17 + delta
                ob.data.update()
                check(-14 + delta)
        print('PASS', effect, 'repeated refresh, rewind, current upstream object and edits', flush=True)

        # Push a real Blender undo boundary. RNA objects and evaluated data are
        # deliberately looked up afresh after each restore.
        assert bpy.ops.ed.undo_push(message='Variable geometry initial') == {'FINISHED'}
        assert bpy.ops.ed.undo_push(message='Before input change') == {'FINISHED'}
        node.inputs[1].default_value = second.inputs[1].default_value = 9
        driver.location.x += 2
        check(-12, 9)
        assert bpy.ops.ed.undo_push(message='Resize and edit input') == {'FINISHED'}
        for _ in range(3):
            for action, x, n in ((bpy.ops.ed.undo, -14, 3), (bpy.ops.ed.redo, -12, 9)):
                assert action() == {'FINISHED'}
                scene = bpy.context.scene
                ob = scene.objects['Fixture']
                driver = scene.objects['Live driver']
                assert scene.frame_current == 4
                tree = ob.modifiers[0].node_group
                nodes = [item for item in tree.nodes if item.get('qx_package') == KEY]
                assert len(nodes) == 2 and all(k.inputs[1].default_value == n for k in nodes)
                check(x, n)
                ob.update_tag()
                check(x, n)
        print('PASS', effect, 'three undo/redo cycles at frame 4, topology and coordinates', flush=True)
        remove(ob)
        bpy.data.objects.remove(driver, do_unlink=True)


class ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [('cb', ctypes.c_ulong), ('faults', ctypes.c_ulong)] + [
        (k, ctypes.c_size_t) for k in ('peak_ws', 'ws', 'pp', 'p', 'np', 'n', 'commit', 'peak_commit')]


def peak_mib(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, 0, pid))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        mem = ProcessMemoryCounters()
        mem.cb = ctypes.sizeof(mem)
        if not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(mem), mem.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return mem.peak_ws / 2**20
    finally:
        kernel.CloseHandle(handle)


def stress():
    for effect in ('mesh', 'points'):
        ob, node, second = geometry(effect, reader=True)
        for n in (1000, 10000, 100000, 250000, 500000, 750000, 1000000, 0, 3):
            assert peak_mib(os.getpid()) < 760, 'stop before escalating workload'
            node.inputs[1].default_value = n
            second.inputs[1].default_value = n
            start = time.perf_counter()
            mesh = evaluated(ob)
            ms = (time.perf_counter() - start) * 1000
            info = api.status(KEY)
            assert info['message'].endswith(' OK') and info['pid'], info
            check_data(mesh, n, -12, points=effect == 'points')
            host, worker = peak_mib(os.getpid()), peak_mib(info['pid'])
            print(f'PASS stress {effect} {n} samples {ms:.1f} ms host={host:.1f} worker={worker:.1f} peak MiB',
                  flush=True)
            assert host + worker < 950  # below 1 GB, conservatively adding separate maxima
        remove(ob)


def capture():
    """Opt-in, separate from the default suites so automated runs never enable capture."""
    folder = Path(os.environ['QCYCLES_NODE_CAPTURE_DIR'])
    assert folder == Path.cwd() / 'capture'
    runner = Path.cwd() / 'qx_replay.exe'
    worker = Path.cwd() / 'worker.exe'
    prefs = ctx.preferences.extensions
    assert not prefs.use_node_debug_capture
    ob, node, _ = geometry()
    scene.frame_set(5, subframe=.25)

    def fault(name):
        node.inputs[2].default_value = list(CASES).index(name)
        evaluated(ob)
        assert CASES[name] in api.status(KEY)['message'], api.status(KEY)

    def files():
        return set(folder.glob('*.qxcapture'))

    fault('DescribeOom')
    assert not files()
    prefs.use_node_debug_capture = True
    try:
        fault('Good')
        assert not files()
        for case in ('DescribeOom', 'FillExit', 'FillGuard', 'EdgeOutside'):
            previous = files()
            fault(case)
            new, = files() - previous
            info = subprocess.check_output([runner, new], text=True, timeout=10)
            assert 'effect=mesh frame=5.25 ' in info and 'error=' + CASES[case] in info, info
            check = subprocess.run([runner, new, worker], capture_output=True, text=True, timeout=10)
            if case == 'EdgeOutside':
                assert check.returncode == 3 and 'replay=SAME_CANDIDATE' in check.stdout, check
            else:
                assert check.returncode == 0 and 'replay=' + CASES[case] in check.stdout, check
            damaged = folder / 'truncated.bin'
            damaged.write_bytes(new.read_bytes()[:-1])
            assert subprocess.run([runner, damaged], capture_output=True, timeout=10).returncode == 2
            fault('Good')
            assert files() == previous | {new}
    finally:
        prefs.use_node_debug_capture = False
    previous = files()
    fault('FillOom')
    assert files() == previous
    remove(ob)


def references():
    """Route complete host-owned bundles and closures, then evaluate them on the native graph."""
    global scene
    assert 'native_references_v1' in api.FEATURES
    ob, old, _ = geometry()
    tree = ob.modifiers[0].node_group
    tree.nodes.remove(old)
    source = next(n for n in tree.nodes if n.type == 'GROUP_INPUT').outputs[0]
    dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT').inputs[0]
    new, link = tree.nodes.new, tree.links.new
    route = api.new(tree, KEY, 'route_refs')
    route.name = 'Route'
    assert [s.bl_idname for s in route.outputs] == ['NodeSocketBundle', 'NodeSocketClosure']
    for i, x in enumerate((3, 7)):
        combine = new('NodeCombineBundle')
        combine.bundle_items.new('FLOAT', 'Value')
        combine.inputs['Value'].default_value = x
        link(combine.outputs['Bundle'], route.inputs[i])
    separate = new('NodeSeparateBundle')
    separate.bundle_items.new('FLOAT', 'Value')
    link(route.outputs[0], separate.inputs['Bundle'])
    begin, end = new('NodeClosureInput'), new('NodeClosureOutput')
    assert begin.pair_with_output(end)
    evaluate = new('NodeEvaluateClosure')
    for node in (end, evaluate):
        node.input_items.new('FLOAT', 'X')
        node.output_items.new('FLOAT', 'Y')
    mul = new('ShaderNodeMath')
    mul.operation = 'MULTIPLY'
    link(begin.outputs['X'], mul.inputs[0])
    mul.inputs[1].default_value = 2
    link(mul.outputs[0], end.inputs['Y'])
    link(end.outputs['Closure'], route.inputs[2])
    link(route.outputs[1], evaluate.inputs['Closure'])
    link(separate.outputs['Value'], evaluate.inputs['X'])
    xyz = new('ShaderNodeCombineXYZ')
    link(evaluate.outputs['Y'], xyz.inputs[0])
    transform = new('GeometryNodeTransform')
    link(xyz.outputs[0], transform.inputs['Translation'])
    link(source, transform.inputs['Geometry'])
    link(transform.outputs['Geometry'], dest)

    def check(pick, expected):
        route.inputs[3].default_value = pick
        result = evaluated(ob)
        status = api.status(KEY)
        if expected is None:
            assert 'INVALID_NATIVE_REFERENCE' in status['message'], status
            assert result.vertices[0].co.x == -17
        else:
            assert status['message'].endswith(' OK'), status
            assert result.vertices[0].co.x == expected, (result.vertices[0].co.x, expected, status)

    check(0, -11)
    assert all(l.is_valid for l in tree.links)
    check(1, -3)
    for fault in (3, 4, 5, 6, 99, -1):
        check(fault, None)
        check(0, -11)
    private = api.new(tree, KEY, 'private_refs')
    other = api.new(tree, KEY, 'private_refs')
    good = link(private.outputs[0], other.inputs[0])
    evaluated(ob)
    assert good.is_valid
    tree.nodes.remove(other)
    bad = link(route.outputs[0], private.inputs[0])
    evaluated(ob)
    assert not bad.is_valid
    tree.links.remove(bad)
    requests = api.status(KEY)['requests']
    bad = link(private.outputs[0], route.inputs[1])
    evaluated(ob)
    assert not bad.is_valid
    assert api.status(KEY)['requests'] == requests
    tree.nodes.remove(private)
    check(1, -17)  # Absent input maps to a null reference.
    check(2, None)  # The ordinal of a null input cannot be forged.
    check(0, -11)
    path = str(Path.cwd() / 'native_refs.blend')
    name = ob.name
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=False, load_ui=False) == {'FINISHED'}
    scene = bpy.context.scene
    ob = scene.objects[name]
    route = ob.modifiers[0].node_group.nodes['Route']
    check(0, -11)
    route.inputs[0].links[0].from_node.inputs['Value'].default_value = 11
    check(0, 5)
    remove(ob)


def grids():
    import runpy
    runpy.run_path(str(SRC / 'grid_test.py'))['test'](api, KEY, geometry, evaluated, bpy)


def controls():
    import runpy
    geo = runpy.run_path(str(SRC / 'native_components.py'))['geometry']
    ob, old, _ = geometry()
    tree = ob.modifiers[0].node_group
    tree.nodes.remove(old)
    source = next(n for n in tree.nodes if n.type == 'GROUP_INPUT').outputs[0]
    dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT').inputs[0]
    make = api.new(tree, KEY, 'mixed_controls')
    copy = api.new(tree, KEY, 'copy_controls')
    link = tree.links.new
    link(source, make.inputs[0])
    link(make.outputs[0], copy.inputs[0])
    link(copy.outputs[0], dest)
    result = geo(ob)
    assert result.curves and api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
    attrs = result.curves.attributes
    for name, expected in {'curve_type': (2, 3), 'nurbs_order': (3, 3), 'knots_mode': (0, 4),
                           'resolution': (8, 12), 'cyclic': (True, False),
                           'nurbs_weight': (1, 1, 1, 1, 2, 1),
                           'handle_type_left': (0, 1, 2, 0, 0, 0)}.items():
        assert tuple(c.value for c in attrs[name].data) == expected, name
    assert attrs['handle_left'].data[0].vector.x == -17.25
    assert attrs['handle_right'].data[0].vector.x == -16.75
    # Force evaluation of the custom basis and handles by a native consumer.
    sample = tree.nodes.new('GeometryNodeCurveToPoints')
    sample.mode = 'EVALUATED'
    link(copy.outputs[0], sample.inputs[0])
    link(sample.outputs[0], dest)
    result = geo(ob)
    points = result.pointcloud
    assert points and len(points.points) > 12, api.status(KEY)
    assert any(abs(p.co.y - 2) < .001 and abs(p.co.x + 16.75) < .001 for p in points.points)
    # Rational quadratic midpoint with weights (1, 2, 1).
    assert any(abs(p.co.y - 10/3) < .001 and abs(p.co.x + 15.75) < .001 for p in points.points)
    link(make.outputs[0], dest)
    for fault in range(1, 7):
        make.inputs[1].default_value = fault
        check_original(evaluated(ob))
        status = api.status(KEY)
        assert not status['pid'] and ' OK' not in status['message'], (fault, status)
        print('PASS rejected', fault, status['message'])
        make.inputs[1].default_value = 0
        assert geo(ob).curves and api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
    remove(ob)


def native_io():
    """Round-trip native components through fresh worker results, without POINTS adapters."""
    global scene
    import runpy
    support = runpy.run_path(str(SRC / 'native_components.py'))
    geo, values = support['geometry'], support['values']
    assert {'variable_curves_v1', 'variable_instances_v1'} <= set(api.FEATURES)
    for side in ('inputs', 'outputs'):
        invalid = next(n for n in descriptor()['nodes'] if n['id'] == 'remap_instances')
        invalid['schema'][side][0]['attributes'][0]['type'] = 'FLOAT'
        try:
            api._schema(invalid, registration=True)
        except ValueError as exc:
            assert 'attribute column' in str(exc)
        else:
            raise AssertionError('Non-integer instance ID accepted')
    for kind, reader, errors in (
        ('curves', 'read_curves', ('BAD_CURVE_OFFSETS', 'UNSUPPORTED_CURVE_TYPE',
                                   'INVALID_ATTRIBUTE radius', 'INVALID_ATTRIBUTE cyclic')),
        ('instances', 'remap_instances', ('BAD_INSTANCE_REFERENCE', 'BAD_INSTANCE_REFERENCE',
                                          'NON_AFFINE_INSTANCE_TRANSFORM',
                                          'NON_FINITE_INSTANCE_TRANSFORM')),
    ):
        ob, unused, _ = geometry()
        tree = ob.modifiers[0].node_group
        tree.nodes.remove(unused)
        source = next(n for n in tree.nodes if n.type == 'GROUP_INPUT').outputs[0]
        dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT').inputs[0]
        write = api.new(tree, KEY, 'write_' + kind)
        read = api.new(tree, KEY, reader)
        link = tree.links.new
        link(source, write.inputs[0])
        link(write.outputs[0], dest)
        for fault, reason in enumerate((*errors, 'BAD_GEOMETRY_COUNTS'), 1):
            write.inputs[1].default_value = fault
            check_original(evaluated(ob))
            info = api.status(KEY)
            assert reason in info['message'] and not info['pid'], (kind, reason, info)
            write.inputs[1].default_value = 0
            result = geo(ob)
            assert api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
            if kind == 'curves':
                curves = result.curves
                assert tuple(c.value for c in curves.curve_offset_data) == (0, 3, 6)
                assert values(curves.attributes, 'curve_type') == (1, 0)
                assert values(curves.attributes, 'cyclic') == (True, False)
            else:
                assert len(result.instance_references()) == 1
                assert values(result.instances_pointcloud().attributes, 'id') == (-17, 20000001)
        # Select just the requested component from a mixed set.
        join = tree.nodes.new('GeometryNodeJoinGeometry')
        link(source, join.inputs[0])
        link(write.outputs[0], join.inputs[0])
        link(join.outputs[0], read.inputs[0])
        link(read.outputs[0], dest)
        result = geo(ob)
        assert api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
        if kind == 'curves':
            pts = result.pointcloud
            assert [p.co.z for p in pts.points] == [i//3 + (i+1)/8 for i in range(6)]
        else:
            cloud = result.instances_pointcloud()
            attrs = cloud.attributes
            assert values(attrs, 'id') == (20000001, -17)
            mats = [m.value.copy() for m in attrs['instance_transform'].data]
            assert [tuple(m.translation) for m in mats] == [(10, 0, 4), (0, 0, 4)]
            assert all(m[0][1] == .25 for m in mats)
            realize = tree.nodes.new('GeometryNodeRealizeInstances')
            link(read.outputs[0], realize.inputs[0])
            link(realize.outputs[0], dest)
            mesh = evaluated(ob)
            assert len(mesh.vertices) == 6 and len(mesh.polygons) == 2
            assert sorted(v.co.x for v in mesh.vertices) == [-17, -16, -14.75, -7, -6, -4.75]
            assert all(v.co.z == 4 for v in mesh.vertices)
        # Empty outputs remain successful and distinct from failed candidates.
        link(write.outputs[0], dest)
        write.inputs[1].default_value = 6
        result = geo(ob)
        assert api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
        assert result.mesh is None or len(result.mesh.vertices) == 0
        link(write.outputs[0], read.inputs[0])
        link(read.outputs[0], dest)
        result = geo(ob)
        assert api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
        assert result.mesh is None or len(result.mesh.vertices) == 0
        if kind == 'curves':
            assert result.pointcloud is None or not result.pointcloud.points
        else:
            cloud = result.instances_pointcloud()
            assert cloud is None or not cloud.points
        remove(ob)
        print('PASS native component IO', kind, 'mixed input, empty, 5 errors and recovery', flush=True)

    # Two upstream Object Info references. Compare with the actual native graph
    # before the external node, not a specific reference table ordering.
    obj, sources = support['make_instances']()
    graph = support['Graph'](obj)
    graph.instance_input(sources)
    graph.link(graph.original, graph.dest)
    names, handles, mats = support['instance_snapshot'](obj)
    expected_refs = tuple(names[h] for h in reversed(handles))
    store = graph.node('GeometryNodeStoreNamedAttribute', 0, 3, data_type='INT', domain='INSTANCE')
    store.inputs['Name'].default_value = 'id'
    graph.link(graph.original, store.inputs[0])
    graph.link(graph.key, store.inputs['Value'])
    remap = api.new(graph.tree, KEY, 'remap_instances')
    graph.link(store.outputs[0], remap.inputs[0])
    graph.link(remap.outputs[0], graph.dest)
    path = str(Path.cwd() / 'native_io.blend')
    for reopen in (False, True):
        if reopen:
            assert bpy.ops.wm.save_as_mainfile(filepath=path, compress=True) == {'FINISHED'}
            assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=False, load_ui=False) == {'FINISHED'}
            scene = bpy.context.scene
        for frame in (1, 4, 2, 1):
            scene.frame_set(frame)
            result = geo(scene.objects[support['INSTANCES']])
            cloud = result.instances_pointcloud()
            assert cloud is not None, api.status(KEY)
            refs = result.instance_references()
            actual = values(cloud.attributes, '.reference_index')
            assert tuple(refs[i].original.name for i in actual) == expected_refs
            assert values(cloud.attributes, 'id') == support['KEYS'][::-1]
            transforms = cloud.attributes['instance_transform'].data
            for mat, after in zip(reversed(mats), transforms, strict=True):
                target = mat.copy()
                target[2][3] += 4
                assert after.value == target
    remove(scene.objects[support['INSTANCES']])
    for name in ('Triangle', 'Quad'):
        ob = scene.objects[name]
        mesh = ob.data
        bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.meshes.remove(mesh)
    print('PASS reordered native Object Info references and instance IDs across save/reopen', flush=True)


def components():
    global scene
    import runpy
    run = runpy.run_path(str(SRC / 'native_components.py'))['run']
    run(api, KEY, os.environ.get('QX_TEST_EXAMPLE'))
    scene = bpy.context.scene


def packed():
    """One frame sequence with three independently recoverable packed outputs."""
    global scene
    from array import array
    scene.frame_start, scene.frame_end = 1, 4
    scene.frame_set(1)
    names = ('Stateless Bake', 'Zone Bake', 'Final Bake')
    objects = []
    for row, label in enumerate(names):
        # Bottom: animated stateless node. Middle: native simulation cache.
        # Top: live zone plus a stateless reader, with only the final Bake packed.
        ob, node, second = geometry('step' if row else 'mesh', reader=row == 2, simulate=bool(row))
        ob.name = label
        ob.location.y = 2 * (row - 1)
        objects.append(ob)
        md = ob.modifiers[0]
        md.bake_target = 'PACKED'
        tree = md.node_group
        if row == 0:
            for f in range(1, 5):
                node.inputs[4].default_value = 4 - f
                node.inputs[4].keyframe_insert('default_value', frame=f)
        if row == 2:
            second.inputs[4].default_value = 1
        if row != 1:
            end = next(k for k in tree.nodes if k.type == 'GROUP_OUTPUT')
            final = tree.nodes.new('GeometryNodeBake')
            if not final.bake_items:
                final.bake_items.new('GEOMETRY', 'Geometry')
            tree.links.new(end.inputs[0].links[0].from_socket, final.inputs[0])
            tree.links.new(final.outputs[0], end.inputs[0])
    scene.frame_set(1)
    bpy.ops.object.select_all(action='DESELECT')
    ctx.view_layer.objects.active = objects[1]
    objects[1].select_set(True)
    assert bpy.ops.object.simulation_nodes_cache_bake(selected=True) == {'FINISHED'}
    objects[1].select_set(False)
    for row in (0, 2):
        scene.frame_set(1)
        ob = objects[row]
        ctx.view_layer.objects.active = ob
        ob.select_set(True)
        md = ob.modifiers[0]
        target = next(item for item in md.bakes if item.node.type == 'BAKE')
        target.bake_mode = 'ANIMATION'
        assert bpy.ops.object.geometry_node_bake_single(
            session_uid=ob.session_uid, modifier_name=md.name, bake_id=target.bake_id) == {'FINISHED'}
        ob.select_set(False)

    bpy.ops.object.camera_add(location=(-14, .5, 8))
    cam = ctx.active_object
    cam.data.type, cam.data.ortho_scale = 'ORTHO', 8
    scene.camera = cam
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 128, 96
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = True
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = .2
    scene.frame_set(1)
    path = str(Path.cwd() / 'baked.blend')
    assert bpy.ops.wm.save_as_mainfile(filepath=path, compress=True) == {'FINISHED'}

    def positions(f):
        return (-17 + 4 - f, -17 + f - 1, -17 + f)

    def raster_centers(image):
        w, h = image.size
        assert (w, h) == (128, 96)
        rgba = array('f', [0]) * len(image.pixels)
        image.pixels.foreach_get(rgba)
        out = []
        for row in range(3):
            weight = weighted_x = 0
            for y in range(32 * row, 32 * row + 32):
                for x in range(w):
                    alpha = rgba[4 * (y*w + x) + 3]
                    assert 0 <= alpha <= 1
                    weight += alpha
                    weighted_x += (x + .5) * alpha
            assert 95 < weight < 160, (row, weight)
            out.append(weighted_x / weight)
        return out

    owner = 'bl_ext.user_default.qx_variable_test'
    for offline in (False, True):
        # Disabling terminates the existing idle worker. Cancelling an idle
        # non-preview operation need not release the process.
        assert bpy.ops.preferences.addon_disable(module=owner) == {'FINISHED'}
        if offline:
            ctx.preferences.extensions.use_node_extensions = False
            assert not api.is_trusted() and not api.packages()
        else:
            assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
        before = api.status(KEY)['requests']
        assert before == 0 and not api.status(KEY)['pid']
        assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=False, load_ui=False) == {'FINISHED'}
        scene = bpy.context.scene
        for f in (4, 1, 3, 2, 2, 1):
            scene.frame_set(f)
            for label, x in zip(names, positions(f)):
                check_data(evaluated(scene.objects[label]), 3, x)
        scene.render.filepath = str(Path.cwd() / ('offline_' if offline else 'enabled_'))
        assert bpy.ops.render.render(animation=True) == {'FINISHED'}
        for f in range(1, 5):
            image = bpy.data.images.load(scene.render.frame_path(frame=f), check_existing=False)
            try:
                centers = raster_centers(image)
            finally:
                bpy.data.images.remove(image)
            # Triangle center x is vertex 0 plus one. The orthographic width
            # spans eight world units over 128 pixels.
            expected = [64 + 16 * (x + 15) for x in positions(f)]
            assert all(abs(a-b) < 1.5 for a, b in zip(centers, expected)), (f, centers, expected)
            print('PASS packed frame', f, 'offline', offline, 'alpha centers',
                  [round(c, 2) for c in centers], flush=True)
        state = api.status(KEY)
        assert state['requests'] == before and not state['pid'], state
        print('PASS packed stateless, native zone, downstream-only bake, Cycles CPU motion blur,',
              'worker requests 0, offline', offline, flush=True)


for name in (('capture',) if suite == 'capture' else SUITES):
    if suite in ('all', name):
        print('RUN', name, flush=True)
        globals()[name]()
        print('PASS suite', name, flush=True)
# Release the worker before Windows removes the disposable extension folder.
if api.is_trusted() and api.status(KEY)['pid']:
    assert bpy.ops.preferences.addon_disable(module='bl_ext.user_default.qx_variable_test') == {'FINISHED'}
    assert not api.status(KEY)['pid']
print('PASS variable geometry', suite, flush=True)
