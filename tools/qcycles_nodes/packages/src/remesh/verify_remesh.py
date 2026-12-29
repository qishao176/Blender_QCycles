# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline acceptance through two independent, disposable Blender profiles."""
import argparse
from array import array
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

HERE = Path(__file__).resolve()
NAME = "qx_quad_remesh"


def run_test():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--existing", type=Path, help="Reopen and render this example only")
    mode.add_argument("--export-asset", action="store_true", help="Internal packaging step")
    mode.add_argument("--stress", action="store_true", help="Also try a 327,680-triangle sphere")
    args = parser.parse_args()
    blender = args.blender.resolve(strict=True)
    package = args.package.resolve(strict=True)
    with ZipFile(package) as z:
        assert z.testzip() is None
        assert json.loads(z.read("nodes.json"))["id"] == NAME
        notices = z.read("THIRD_PARTY.txt")
        for name in (b"Enhancements", b"Boost Software License", b"Apache License", b"Stephan Diederich",
                     b"TensorFlow Authors", b"Intel Corporation", b"Fabian Giesen", b"Willow Garage",
                     b"University of Florida", b"Xerox Corporation", b"SPARSKIT", b"Mozilla Public License"):
            assert name in notices, name
        if not args.export_asset:
            assert z.getinfo("assets.blend").file_size > 0
    out = args.output.resolve()
    out.mkdir(exist_ok=True, parents=True)
    blend = args.existing.resolve(strict=True) if args.existing else out / (NAME + ".blend")
    if args.export_asset:
        blend = out / "assets.blend"
    if not args.existing and blend.exists():
        raise FileExistsError("Choose a fresh output folder or pass --existing")
    phases = ["render"] if args.existing else ["stress" if args.stress else "build", "render"]
    if args.export_asset:
        phases = ["asset"]
    # A Windows worker can hold the process working directory briefly after Blender exits.
    # Keep the working directory outside the disposable profile.
    for phase in phases:
        with tempfile.TemporaryDirectory(prefix="profile-", dir=out) as wd:
            env = dict(os.environ, BLENDER_USER_RESOURCES=wd, TEMP=wd, TMP=wd, TMPDIR=wd,
                       PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2")
            for name in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
                env["BLENDER_USER_" + name] = str(Path(wd) / name.lower())
            for name in ("QCYCLES_NODE_DEPS", "BLENDER_USER_EXTENSIONS_REPOS"):
                env.pop(name, None)
            subprocess.run([blender, "-b", "--factory-startup", "--offline-mode", "--disable-autoexec",
                            "-t", "2", "--python-exit-code", "2", "-P", HERE, "--",
                            phase, package, blend, out], cwd=out, env=env, check=True, timeout=480)
    if not (args.existing or args.export_asset):
        build = json.loads((out / "build.json").read_text("utf8"))
        render = json.loads((out / "render.json").read_text("utf8"))
        assert build["example"]["digest"] == render["example"]["digest"]
        print("PASS identical live output after a fresh install and reopen", flush=True)


if "--" not in sys.argv:
    run_test()
    sys.exit(0)

import bmesh
import bpy
from mathutils.kdtree import KDTree

phase, archive, example, output = sys.argv[sys.argv.index("--") + 1:]
example, output = Path(example), Path(output)
tools = runpy.run_path(str(HERE.with_name("example.py")))
KEY = tools["KEY"]
api = bpy.qcycles_nodes
prefs = bpy.context.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
prefs.extensions.use_node_extensions = True
assert bpy.ops.extensions.package_install_files(
    filepath=archive, repo=repo.module, enable_on_install=True) == {'FINISHED'}
assert KEY in {module["key"] for module in api.packages()}
report = dict(blender=bpy.app.version_string, package=KEY,
              package_sha256=sha256(Path(archive).read_bytes()).hexdigest())


def log(case, **data):
    report[case] = data
    print("PASS", case, json.dumps(data, ensure_ascii=True), flush=True)


def digest(m):
    value = sha256()
    for elements, name, width, code in ((m.vertices, "co", 3, "f"), (m.edges, "vertices", 2, "i"),
                                         (m.loops, "vertex_index", 1, "i"),
                                         (m.loops, "edge_index", 1, "i"),
                                         (m.polygons, "loop_start", 1, "i")):
        data = array(code, [0]) * (width * len(elements))
        if data:
            elements.foreach_get(name, data)
        value.update(data)
    return value.hexdigest()


def kd_tree(vertices):
    tree = KDTree(len(vertices))
    for i, v in enumerate(vertices):
        tree.insert(v.co, i)
    tree.balance()
    return tree


def verify_mesh(m, source, *, is_open=False):
    assert len(m.polygons) and all(face.loop_total == 4 and face.area > 0 for face in m.polygons)
    assert all(math.isfinite(x) for v in m.vertices for x in v.co)
    for name, domain, data_type in (("qx_valence", 'POINT', 'INT'),
                                    ("qx_boundary", 'EDGE', 'BOOLEAN'),
                                    ("qx_quality", 'FACE', 'FLOAT'),
                                    ("qx_source_index", 'POINT', 'INT')):
        attr = m.attributes[name]
        assert (attr.domain, attr.data_type) == (domain, data_type)
    valence = [0] * len(m.vertices)
    incidence = [0] * len(m.edges)
    for edge in m.edges:
        for v in edge.vertices:
            valence[v] += 1
    for loop in m.loops:
        incidence[loop.edge_index] += 1
    assert set(incidence) == ({1, 2} if is_open else {2})
    assert [v.value for v in m.attributes["qx_valence"].data] == valence
    assert [v.value for v in m.attributes["qx_boundary"].data] == [c == 1 for c in incidence]
    quality = [v.value for v in m.attributes["qx_quality"].data]
    for face, q in zip(m.polygons, quality):
        p = [m.vertices[i].co for i in face.vertices]
        area2 = (p[2] - p[0]).cross(p[3] - p[1]).length
        squared = sum((p[i] - p[i-1]).length_squared for i in range(4))
        assert 0 < q <= 1 and abs(q - 2 * area2 / squared) < 2e-5
    nearest = kd_tree(source.vertices)
    for v, index in zip(m.vertices, m.attributes["qx_source_index"].data):
        assert 0 <= index.value < len(source.vertices)
        distance = (v.co - source.vertices[index.value].co).length
        if abs(nearest.find(v.co)[2] - distance) >= 1e-5:
            exact = min(((v.co - u.co).length, u.index) for u in source.vertices)
            assert abs(distance - exact[0]) < 1e-5, (v.index, tuple(v.co), index.value, distance, nearest.find(v.co), exact)
    assert len(m.vertices) - len(m.edges) + len(m.polygons) == (
        len(source.vertices) - len(source.edges) + len(source.polygons))
    return dict(vertices=len(m.vertices), quads=len(m.polygons), boundaries=incidence.count(1),
                quality_min=round(min(quality), 5), quality_mean=round(sum(quality)/len(quality), 5),
                digest=digest(m))


def original_reference(obj):
    native = bpy.data.objects.new("Native reference", obj.data.copy())
    bpy.context.collection.objects.link(native)
    bpy.context.view_layer.objects.active = native
    obj.select_set(False)
    native.select_set(True)
    assert bpy.ops.object.quadriflow_remesh(use_mesh_symmetry=False, use_preserve_boundary=True,
                                           target_faces=500, seed=0) == {'FINISHED'}
    result = native.data
    bpy.data.objects.remove(native, do_unlink=True)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return result


def compare_native(m, native):
    # Native Blender may spatially reorder vertices. Compare position bijection and face sets.
    assert (len(m.vertices), len(m.polygons)) == (len(native.vertices), len(native.polygons))
    kd = kd_tree(native.vertices)
    match = [kd.find(v.co) for v in m.vertices]
    ids = [x[1] for x in match]
    distance = max(x[2] for x in match)
    assert len(set(ids)) == len(ids) and distance < 2e-6, distance
    assert {tuple(sorted(ids[i] for i in f.vertices)) for f in m.polygons} == {
        tuple(sorted(f.vertices)) for f in native.polygons}
    log("native_reference", quads=len(m.polygons), max_error=distance, same_faces=True)


def primitive(name, operator, **kw):
    bm = bmesh.new()
    operator(bm, **kw)
    m = bpy.data.meshes.new(name)
    bm.to_mesh(m)
    bm.free()
    return m


def malformed(points, faces):
    m = bpy.data.meshes.new("Invalid input")
    m.from_pydata(points, [], faces)
    m.update()
    return m


def check_worker():
    status = api.status(KEY)
    assert status["message"] == "remesh OK", status
    assert status["pid"] not in (0, os.getpid()) and status["backend"] == "CPU"
    return status


def export_asset():
    tmp = bpy.data.node_groups.new("Export", "GeometryNodeTree")
    group = api._new_from_menu(tmp, KEY, "remesh", bpy.context.scene)
    asset = group.node_tree
    tools["mark_asset"](asset)
    bpy.data.libraries.write(str(example), {asset}, fake_user=True, compress=True)
    log("asset_export", group=asset.name)


def load_asset():
    path = Path(repo.directory) / NAME / "assets.blend"
    with bpy.data.libraries.load(str(path), link=False) as (src, dst):
        assert len(src.node_groups) == 1 and not src.objects and not src.scenes and not src.materials
    before = set(bpy.data.libraries)
    with bpy.data.libraries.load(str(path), link=False, assets_only=True) as (src, dst):
        assert len(src.node_groups) == 1
        dst.node_groups = src.node_groups
    group = dst.node_groups[0]
    assert group.asset_data and group.bl_idname == "GeometryNodeTree"
    # A local append may leave a Library entry for the source. Check real linked IDs and
    # remove that record before the test to ensure the graph has no external dependency.
    assert not group.library
    for library in set(bpy.data.libraries) - before:
        assert Path(library.filepath).resolve() == path.resolve()
        assert not any(block.library == library for block in bpy.data.user_map())
        bpy.data.libraries.remove(library)
    assert any(n.get("qx_package") == KEY and n.get("qx_effect") == "remesh" for n in group.nodes)
    return group


def regression():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=5, radius=1)
    obj = bpy.context.object
    ico = obj.data
    native = original_reference(obj)
    source_attribute = ico.attributes.new("source_id", 'INT', 'POINT')
    for i, value in enumerate(source_attribute.data):
        value.value = i
    group = tools["attach_solver"](obj, 500)
    assert [s.type for s in group.inputs] == ["GEOMETRY", "INT", "INT", "BOOLEAN", "BOOLEAN", "BOOLEAN"]
    assert [s.type for s in group.outputs] == ["GEOMETRY", "INT", "INT", "BOOLEAN", "VALUE"]
    core = next(n for n in group.node_tree.nodes if n.get("qx_effect") == "remesh")
    assert [s.type for s in core.inputs] == [s.type for s in group.inputs]

    def trial(case, mesh, target=500, seed=0, allow_open=True, sharp=False, adaptive=False,
              is_open=False, error=None):
        if obj.data != mesh:
            obj.data = mesh
        original = digest(mesh)
        for index, value in enumerate((target, seed, allow_open, sharp, adaptive)):
            group.inputs[index + 1].default_value = value
        obj.update_tag()
        start = time.monotonic()
        result = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        seconds = round(time.monotonic() - start, 5)
        assert digest(mesh) == original
        if error:
            message = api.status(KEY)["message"]
            assert "COMPUTATION_FAILED" in message and error in message, message
            assert not result.attributes.get("qx_valence") and digest(result) == original
            log(case, rejected=message, rollback=True)
            return
        check_worker()
        if not len(mesh.vertices):
            assert not len(result.vertices) and not len(result.polygons)
            log(case, empty=True)
            return
        assert not result.attributes.get("source_id")
        stats = verify_mesh(result, mesh, is_open=is_open)
        assert target * 0.5 < stats["quads"] < target * 1.5
        log(case, input_faces=len(mesh.polygons), target=target, seconds=seconds, **stats)
        return result

    base = trial("sphere", ico)
    compare_native(base, native)
    assert all(f.normal.dot(f.center) > 0 for f in base.polygons)
    assert max(abs(v.co.length - 1) for v in base.vertices) < 0.04
    wanted = report["sphere"]["digest"]
    menu_tree = group.node_tree
    asset = load_asset()
    group.node_tree = asset
    trial("packaged_asset", ico)
    assert report["packaged_asset"]["digest"] == wanted
    group.node_tree = menu_tree
    bpy.data.node_groups.remove(asset)
    trial("refresh", ico)
    assert report["refresh"]["digest"] == wanted
    trial("target_changed", ico, target=900)
    assert report["target_changed"]["quads"] > report["sphere"]["quads"]
    trial("seed_changed", ico, seed=7)
    trial("adaptive_scale", ico, adaptive=True)
    assert wanted != report["seed_changed"]["digest"] != report["adaptive_scale"]["digest"]
    backup = [v.co.copy() for v in ico.vertices]
    for v in ico.vertices:
        v.co.z *= 1.3
    ico.update()
    trial("source_changed", ico)
    assert wanted != report["source_changed"]["digest"]
    for v, position in zip(ico.vertices, backup):
        v.co = position
    ico.update()
    trial("source_restored", ico)
    assert wanted == report["source_restored"]["digest"]

    # Use the actual group field output to sample an attribute the worker never sees.
    tree = group.id_data
    source = next(n for n in tree.nodes if n.type == 'GROUP_INPUT')
    dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT')
    attr = tree.nodes.new("GeometryNodeInputNamedAttribute")
    attr.data_type = "INT"
    attr.inputs["Name"].default_value = "source_id"
    sample = tree.nodes.new("GeometryNodeSampleIndex")
    sample.data_type = "INT"
    sample.domain = "POINT"
    write = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    write.data_type = "INT"
    write.domain = "POINT"
    write.inputs["Name"].default_value = "transferred_id"
    link = tree.links.new
    link(source.outputs[0], sample.inputs["Geometry"])
    link(attr.outputs["Attribute"], sample.inputs["Value"])
    link(group.outputs[1], sample.inputs["Index"])
    link(group.outputs[0], write.inputs["Geometry"])
    link(sample.outputs["Value"], write.inputs["Value"])
    link(write.outputs["Geometry"], dest.inputs[0])
    result = trial("sample_index", ico)
    assert [v.value for v in result.attributes["transferred_id"].data] == [
        v.value for v in result.attributes["qx_source_index"].data]
    for item in (attr, sample, write):
        tree.nodes.remove(item)
    link(group.outputs[0], dest.inputs[0])

    cube = primitive("Cube", bmesh.ops.create_cube, size=2)
    trial("sharp_cube", cube, target=216, sharp=True)
    grid = primitive("Grid", bmesh.ops.create_grid, x_segments=29, y_segments=30, size=1)
    trial("open_boundary", grid, target=128, is_open=True)
    generation = check_worker()["generation"]
    trial("open_rejected", grid, target=128, allow_open=False, error="Open surface")
    points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (-1, 0, 0)]
    for case, mesh in (("inconsistent_winding", malformed(points[:4], [(0, 1, 2), (0, 1, 3)])),
                       ("duplicate_face", malformed(points[:3], [(0, 1, 2), (2, 1, 0)])),
                       ("bow_tie", malformed(points, [(0, 1, 2), (0, 4, 3)])),
                       ("loose_vertex", malformed(points, [(0, 1, 2), (1, 0, 3)])),
                       ("degenerate_face", malformed(points[:2] + points[4:], [(0, 1, 2)]))):
        trial(case, mesh, error="oriented manifold")
    trial("empty", bpy.data.meshes.new("Empty"))
    trial("recovered", ico)
    assert report["recovered"]["digest"] == wanted
    assert check_worker()["generation"] != generation
    api.cancel(KEY)  # Idle cancellation invalidates the epoch but may retain a stateless worker.
    trial("after_cancel", ico)
    assert report["after_cancel"]["digest"] == wanted

    group.mute = True
    obj.update_tag()
    muted = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    assert digest(muted) == digest(ico) and not muted.attributes.get('qx_source_index')
    group.mute = False
    trial('unmuted', ico)
    assert report['unmuted']['digest'] == wanted

    # The second node must remesh the first node's output, with independent source indices.
    dg = bpy.context.evaluated_depsgraph_get()
    intermediate = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
    second = api._new_from_menu(tree, KEY, "remesh", bpy.context.scene)
    second.inputs[1].default_value = 250
    link(group.outputs[0], second.inputs[0])
    link(second.outputs[0], dest.inputs[0])
    obj.update_tag()
    result = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    check_worker()
    assert len(result.polygons) < len(intermediate.polygons)
    log("two_nodes", **verify_mesh(result, intermediate))
    tree.nodes.remove(second)
    link(group.outputs[0], dest.inputs[0])
    levels = (7, 8) if phase == "stress" else (7,)
    for level in levels:
        dense = primitive("Dense", bmesh.ops.create_icosphere, subdivisions=level, radius=1)
        trial("dense_" + str(level), dense, target=1500)


def inspect_example():
    obj = bpy.data.objects[tools["RESULT"]]
    source = bpy.data.objects[tools["SOURCE"]]
    assert source.data == obj.data
    result = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    check_worker()
    assert len(result.polygons) < len(source.data.polygons) and len(result.materials)
    assert any(t.asset_data and any(n.get("qx_package") == KEY for n in t.nodes)
               for t in bpy.data.node_groups)
    log("example", input_triangles=len(source.data.polygons), **verify_mesh(result, source.data))


def render_example():
    assert bpy.ops.wm.open_mainfile(filepath=str(example), use_scripts=False, load_ui=False) == {'FINISHED'}
    inspect_example()
    scene = bpy.context.scene
    assert scene.render.engine == 'CYCLES' and scene.cycles.device == 'CPU'
    image = output / (NAME + ".png")
    scene.render.filepath = str(image)
    start = time.monotonic()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    seconds = round(time.monotonic() - start, 3)
    check_worker()
    rendered = bpy.data.images.load(str(image), check_existing=False)
    width, height = rendered.size
    pixels = array("f", [0]) * (width * height * 4)
    rendered.pixels.foreach_get(pixels)
    assert all(math.isfinite(x) for x in pixels)
    assert min(pixels[3::4]) >= .999
    warm = cool = 0
    for y in range(0, height, 4):
        for x in range(0, width, 4):
            i = (y * width + x) * 4
            r, g = pixels[i], pixels[i + 1]
            warm += x < width / 2 and r > g + 0.1
            cool += x > width / 2 and g > r + 0.1
    assert min(warm, cool) > width * height / 400
    log("cycles_cpu", resolution=[width, height], seconds=seconds, warm_samples=warm, cool_samples=cool,
        png_sha256=sha256(image.read_bytes()).hexdigest())


if phase == "asset":
    export_asset()
elif phase == "render":
    render_example()
else:
    regression()
    tools["make_scene"]()
    inspect_example()
    assert bpy.ops.wm.save_as_mainfile(filepath=str(example), compress=True) == {'FINISHED'}
report["blend_sha256"] = sha256(example.read_bytes()).hexdigest()
file = {"asset": "asset.json", "render": "render.json"}.get(phase, "build.json")
(output / file).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf8")
