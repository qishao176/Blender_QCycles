# SPDX-License-Identifier: GPL-2.0-or-later
"""Black-box Wrangle regressions, invoked from the isolated Windows ZIP tests."""


def run(make, ext, chain, evaluated):
    import bpy

    api = bpy.qcycles_nodes
    key = next(item["key"] for item in api.packages() if item["id"] == "qx_wrangle")
    ob, tree, inp, out = make()
    node = ext(tree, key, "point_wrangle", 2)
    assert node.qx_mesh_domain == 0
    assert [s.name for s in node.inputs] == ["Geometry", "Selection", "Offset", "Attribute"]
    node.inputs["Attribute"].default_value = "weight"
    source = bpy.data.texts.new("Point language tests")
    node.source = source
    chain(tree, inp, node, out)

    def values(mesh):
        return ([tuple(v.co) for v in mesh.vertices],
                [item.value for item in mesh.attributes["weight"].data])

    original = values(ob.data)

    def evaluate(program):
        source.from_string(program)
        result = values(evaluated(ob))
        assert values(ob.data) == original
        return result

    code = """// Input positions retain their original point indices.
        float scale = clamp(1 + @ptnum * 2, 1, 4);
        vector delta = @offset * scale;
        @P += delta + set(0, @weight, -1);
        f@weight = dot(v@P, set(1, 0, 0));
    """
    assert evaluate(code) == ([(3, 2, -1), (8, 1, -1), (11, 0, -1)], [3, 8, 11])
    status = api.status(key)
    node.inputs["Offset"].default_value.x = 1
    assert values(evaluated(ob))[1] == [2, 5, 7]
    assert api.status(key)["compilations"] == status["compilations"]

    # All three RHS reads must precede any component write. Also check aliasing a local.
    swap = """vector p = @P; p.x = p.y + 3;
        @P = set(@P.y, @P.x, p.x);
        @weight = 8 / 2 / 2 + 6 - (1 + 1) * 2;
    """
    assert evaluate(swap) == ([(0, 1, 3), (1, 2, 4), (0, 3, 3)], [4, 4, 4])
    math = """/* This program tests a scalar broadcast
                  and vector functions. */
        vector v = 1;
        v *= 2;
        v /= 4;
        @P = lerp(v, set(1.5, 3.5, 5.5), 0.5);
        @weight = sqrt(4) + length(set(3, 4, 0)) + sin(0) + cos(0)
                + min(ceil(.1), 2) + max(floor(-.1), -3) + abs(-2);
    """
    assert evaluate(math) == ([(1, 2, 3)] * 3, [10, 10, 10])

    # Only the first point is selected. A divide-by-zero on the second point must be skipped.
    selected = tree.nodes.new("GeometryNodeInputNamedAttribute")
    selected.data_type = 'BOOLEAN'
    selected.inputs["Name"].default_value = "selected"
    link = tree.links.new(selected.outputs["Attribute"], node.inputs["Selection"])
    divide = "@P += 5;\n@weight = 100;\n@P.x = 1 / (@ptnum - 1);"
    assert evaluate(divide) == ([(-1, 5, 5), (2, 1, 0), (3, 0, 0)], [100, 0, 0])
    tree.links.remove(link)
    assert values(evaluated(ob)) == original
    failure = api.status(key)
    assert "COMPUTATION_FAILED" in failure["message"] and not failure["pid"], failure
    assert "line 3, point 1" in failure["message"], failure

    cases = [
        ("@P.x = 1;\n/* comment */\n@P = bad(1);", "line 3"),
        ("@P += set(@P, 1, 2);", "arguments"),
        ("@P.z = set(1, 2, 3);", "vector to scalar"),
        ("@offset.x = 1;", "read-only"),
        ("@ptnum = 1;", "read-only"),
        ("@weight_extra = 1;", "unknown"),
        ("float x = x;", "unknown local"),
        ("float x = 1; vector x = 2;", "duplicate local"),
        ("@P.x += 1; /*", "unfinished comment"),
        ("float a = " + "(" * 40 + "1" + ")" * 40 + ";", "nesting limit"),
        ("@P.x = " + "1+" * 300 + "1;", "instruction limit"),
        ("".join(f"float x{i}=0;" for i in range(17)), "too many locals"),
        ("@P.x = sqrt(-1);", "negative square root"),
        ("@P.x = 1e30 * 1e30;", "non-finite"),
    ]
    for program, reason in cases:
        assert evaluate(program) == original
        failure = api.status(key)
        assert not failure["pid"] and reason in failure["message"], (reason, failure)
    assert evaluate(code)[1] == [2, 5, 7]
    assert api.status(key)["pid"] and api.status(key)["generation"] > status["generation"]
    print("QX Point expressions PASS", len(cases), "invalid programs and recovery", flush=True)
    _mesh_domains(make, ext, chain, evaluated, key)
    _inline_source(make, ext, chain, evaluated, key)


def _inline_source(make, ext, chain, evaluated, key):
    import os
    from pathlib import Path

    import bpy

    directory = Path(os.environ["BLENDER_USER_EXTENSIONS"]).resolve().parent
    api = bpy.qcycles_nodes
    text = bpy.data.texts.new("Shared inline source")
    text.use_fake_user = False
    code = "// 共享源码\n@P.x += @offset.x;\n@weight += @ptnum;\n\n"
    text.qx_source = code
    assert text.qx_source == text.as_string() == code
    assert [line.body for line in text.lines] == code.split("\n")
    text.cursor_set(1, character=2)
    text.qx_source = code
    assert (text.current_line_index, text.current_character) == (1, 2)
    objects = []
    for offset in (2, 7):
        ob, tree, inp, out = make()
        node = ext(tree, key, "mesh_wrangle", offset)
        node.name = "Inline"
        node.source = text
        node.inputs["Bindings"].default_value = "f@weight"
        chain(tree, inp, node, out)
        objects.append(ob.name)
    text_name = text.name

    def check(program, factor):
        # Do not tag either tree manually. The Text edit must invalidate both.
        source = bpy.data.texts[text_name]
        assert source.users == 2 and source.qx_source == source.as_string() == program
        for name, offset in zip(objects, (2, 7)):
            obj = bpy.data.objects[name]
            bound = obj.modifiers["qx_modifier"].node_group.nodes["Inline"]
            assert bound.source == source
            mesh = evaluated(obj)
            assert [v.co.x for v in mesh.vertices] == [x + offset * factor for x in (1, 2, 3)]
            assert [v.value for v in mesh.attributes["weight"].data] == [2, 1, 2]
            assert [v.co.x for v in obj.data.vertices] == [1, 2, 3]
            assert [v.value for v in obj.data.attributes["weight"].data] == [2, 0, 0]

    check(code, 1)
    baseline = api.status(key)
    changed = code.replace("@offset.x", "@offset.x * 3")
    text.qx_source = changed
    check(changed, 3)
    info = api.status(key)
    assert info["pid"] == baseline["pid"] != 0 and info["compilations"] == baseline["compilations"] + 1, info
    text.from_string(code)
    check(code, 1)
    text.qx_source = changed
    check(changed, 3)
    assert api.status(key)["compilations"] == info["compilations"]

    # The wire includes one extra LF. Check UTF-8 bytes, not Python character counts.
    limit = changed.replace(" * 3", " * 5") + "//" + "x" * (65535 - len(changed.encode()) - 2)
    assert len(limit.encode()) == 65535 and len(limit) < 65535
    text.qx_source = limit
    check(limit, 5)
    assert api.status(key)["compilations"] == info["compilations"] + 1
    text.qx_source = limit.replace(" * 5", " * 4") + "x"
    check(limit, 5)
    assert api.status(key)["compilations"] == info["compilations"] + 1
    text.qx_source = changed
    check(changed, 3)
    path = str(directory / "inline_source.blend")
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True) == {'FINISHED'}
    check(changed, 3)
    bpy.data.texts[text_name].qx_source = code
    check(code, 1)

    def readonly(source):
        original = source.as_string()
        assert source.is_property_readonly("qx_source")
        try:
            source.qx_source = "replacement"
        except AttributeError as exc:
            assert "qx_source" in str(exc)
        else:
            raise AssertionError("Read-only source accepted a write")
        assert source.as_string() == original

    other = bpy.data.texts.new("Protected source")
    other.from_string("# Protected\n")
    other.use_module = True
    readonly(other)
    other.use_module = False
    # Oversized Text created outside the inline control must survive unchanged.
    oversized = "//\n" + "界" * 21844 + "\n"
    assert len(oversized.encode()) == 65536
    other.from_string(oversized)
    assert other.as_string() == oversized
    readonly(other)
    other.clear()
    assert other.qx_source == "" and not other.is_property_readonly("qx_source")
    other.qx_source = code
    other.qx_source = ""
    assert other.as_string() == ""
    other.write(code)
    assert other.qx_source == code
    path = str(directory / "inline_library.blend")
    name = other.name
    bpy.data.libraries.write(path, {other}, fake_user=True)
    bpy.data.texts.remove(other)
    with bpy.data.libraries.load(path, link=True) as (_, dest):
        dest.texts = [name]
    linked = dest.texts[0]
    assert linked.library and linked.qx_source == code
    readonly(linked)
    print("QX inline Text UTF-8, size limits, read-only, shared evaluation, cache and reopen PASS", flush=True)


def _mesh_domains(make, ext, chain, evaluated, key):
    import os
    from pathlib import Path

    import bpy

    api = bpy.qcycles_nodes
    package = next(item for item in api.packages() if item["key"] == key)
    assert key == "qx_wrangle@0.1.0"
    assert {"point_wrangle", "mesh_wrangle", "face_wrangle", "corner_wrangle", "detail_wrangle"} <= {
        spec["id"] for spec in package["nodes"] if spec["tree"] == "GeometryNodeTree"
    }

    # Use two independent, real meshes. A third, shorter mesh tests reference length checks.
    ob, tree, inp, out = make()
    short = bpy.data.objects.new("Short reference", ob.data)
    bpy.context.collection.objects.link(short)
    assert bpy.ops.mesh.primitive_cube_add(size=2, calc_uvs=True) == {'FINISHED'}
    ref = bpy.context.active_object
    ob.data = ref.data.copy()
    for v in ref.data.vertices:
        v.co.x += 4
    ref.data.update()
    assert (len(ob.data.vertices), len(ob.data.polygons), len(ob.data.loops)) == (8, 6, 24)

    def column(mesh, name, domain, kind, initial):
        attr = mesh.attributes.new(name, kind, domain)
        for i, item in enumerate(attr.data):
            if kind == "FLOAT_VECTOR":
                item.vector = initial(i)
            else:
                item.value = initial(i)

    def read(mesh, name, domain="POINT", kind="FLOAT"):
        attr = mesh.attributes.get(name)
        assert attr and (attr.domain, attr.data_type) == (domain, kind), (name, domain, kind, api.status(key))
        if kind in {"FLOAT_VECTOR", "FLOAT2"}:
            return [tuple(item.vector) for item in attr.data]
        return [item.value for item in attr.data]

    def positions(mesh):
        return [tuple(v.co) for v in mesh.vertices]

    def topology(mesh):
        return ([(e.vertices[0], e.vertices[1]) for e in mesh.edges],
                [tuple(p.vertices) for p in mesh.polygons],
                [loop.vertex_index for loop in mesh.loops],
                read(mesh, "UVMap", "CORNER", "FLOAT2"))

    group = ob.vertex_groups.new(name="group_weight")
    group.add([0, 1], 0.5, "REPLACE")
    column(ob.data, "weight", "POINT", "FLOAT", lambda i: 10 + i)
    column(ob.data, "flow", "POINT", "FLOAT_VECTOR", lambda i: (-i, 6, -1))
    column(ob.data, "keep", "FACE", "INT", lambda i: 77 + i)
    column(ob.data, "point_mask", "POINT", "BOOLEAN", lambda i: i % 2 == 0)
    column(ob.data, "face_mask", "FACE", "BOOLEAN", lambda i: i % 2 == 1)
    column(ob.data, "corner_mask", "CORNER", "BOOLEAN", lambda i: i % 3 == 0)
    column(ref.data, "weight", "POINT", "FLOAT", lambda i: 100 + i)
    column(ref.data, "face_src", "FACE", "FLOAT", lambda i: 20 + i)
    column(ref.data, "corner_src", "CORNER", "FLOAT", lambda i: 30 + i)
    ob.data.update()
    ref.data.update()
    original = positions(ob.data)
    original_topology = topology(ob.data)
    ref_positions = positions(ref.data)
    ref_weights = list(range(100, 108))

    def untouched(mesh):
        assert topology(mesh) == original_topology
        assert read(mesh, "keep", "FACE", "INT") == list(range(77, 83))
        assert positions(mesh) == original
        assert read(mesh, "weight") == list(range(10, 18))
        assert read(mesh, "flow", "POINT", "FLOAT_VECTOR") == [(-i, 6, -1) for i in range(8)]
        for name in ("extra", "face_id", "corner_id", "dir_face", "dir_corner", "total", "counts"):
            assert not mesh.attributes.get(name), name

    # Flush earlier fixture changes before measuring this package's per-request diagnostics.
    chain(tree, inp, out)
    untouched(evaluated(ob))
    reference = tree.nodes.new("GeometryNodeObjectInfo")
    reference.inputs["Object"].default_value = ref
    reference.inputs["As Instance"].default_value = False

    def create(effect, program, bindings=None, mask=None):
        node = ext(tree, key, effect, 1)
        node.name = effect
        node.source = bpy.data.texts.new(effect)
        node.source.use_fake_user = False
        node.source.from_string(program)
        if bindings is not None:
            node.inputs["Bindings"].default_value = bindings
            tree.links.new(reference.outputs["Geometry"], node.inputs["Reference"])
        if mask:
            selection = tree.nodes.new("GeometryNodeInputNamedAttribute")
            selection.data_type = "BOOLEAN"
            selection.inputs["Name"].default_value = mask
            tree.links.new(selection.outputs["Attribute"], node.inputs["Selection"])
        chain(tree, inp, node, out)
        return node

    def check_shape(node, detail=False):
        assert node.bl_idname == "GeometryNodeQXExternal"
        assert [socket.name for socket in node.inputs] == [
            "Geometry", "Selection", "Offset", "Attribute", "Bindings", "Reference"]
        # Blender's RNA string lookup skips unavailable sockets. Check their saved slots directly.
        assert node.inputs[4].type == "STRING" and node.inputs[5].type == "GEOMETRY"
        assert node.inputs[3].is_unavailable
        for index in (1, 4, 5):
            assert node.inputs[index].is_unavailable == detail
        assert node.qx_mesh_domain == {
            "mesh_wrangle": 1, "face_wrangle": 2, "corner_wrangle": 3, "detail_wrangle": 4
        }[node["qx_effect"]]
        if detail:
            assert [(s.name, s.type) for s in node.outputs if not s.is_unavailable] == [
                ("Geometry", "GEOMETRY"), ("Value", "VALUE"), ("Vector", "VECTOR")]
            assert all(s.inferred_structure_type == "SINGLE" for s in node.outputs)
        else:
            assert node.inputs["Selection"].inferred_structure_type == "FIELD"

    def check_batch(domain, count, inputs, outputs):
        info = api.status(key)
        # One MeshSchema, dense float columns, one selection byte per row. Reference is input only.
        assert info["shape"] == "Mesh " + domain
        assert info["bytes"] == 584 + count * (4 * (inputs + outputs) + 1), info

    def rejected(label):
        before = api.status(key)
        untouched(evaluated(ob))
        after = api.status(key)
        assert before["requests"] == after["requests"], (label, before, after)
        assert before["pid"] == after["pid"] != 0, (label, before, after)
        assert any(word in after["message"] for word in ("BINDING", "REFERENCE", "DATA")), (label, after)
        untouched(ob.data)

    def failed(node, program, code):
        before = api.status(key)
        node.source.from_string(program)
        untouched(evaluated(ob))
        after = api.status(key)
        assert after["requests"] > before["requests"] and code in after["message"], (program, after)
        assert not after["pid"], after
        untouched(ob.data)
        assert positions(ref.data) == ref_positions

    bindings = "f@weight,v@flow,rf@weight,rv@P"
    program = """@flow = @ref_P - @P + set(@ptnum, @weight, @ref_weight);
        @weight += @ref_weight + @offset.x;
        @P += @flow;"""
    point = create("mesh_wrangle", program, bindings, "point_mask")

    def check_point(mesh, offset):
        weights = read(ref.data, "weight")
        assert weights == ref_weights
        flow = [(4 + i, 10 + i, weights[i]) if i % 2 == 0 else (-i, 6, -1) for i in range(8)]
        expected = [tuple(a + b for a, b in zip(p, flow[i])) if i % 2 == 0 else p
                    for i, p in enumerate(original)]
        assert positions(mesh) == expected, (positions(mesh), api.status(key))
        assert read(mesh, "weight") == [10 + i + (weights[i] + offset if i % 2 == 0 else 0) for i in range(8)]
        assert read(mesh, "flow", "POINT", "FLOAT_VECTOR") == flow
        assert positions(ref.data) == ref_positions
        untouched(ob.data)

    check_point(evaluated(ob), 1)
    check_shape(point)
    check_batch("Point", 8, 11, 7)
    baseline = api.status(key)
    point.inputs["Offset"].default_value.x = 3
    check_point(evaluated(ob), 3)
    assert api.status(key)["requests"] == baseline["requests"] + 1
    ref_weights[0] = 200
    ref.data.attributes["weight"].data[0].value = ref_weights[0]
    ref.data.update()
    check_point(evaluated(ob), 3)
    assert api.status(key)["compilations"] == baseline["compilations"]
    assert api.status(key)["pid"] == baseline["pid"]

    # Same source, different binding types. A stale scalar program cannot write three components.
    point.source.from_string(program + "\n@extra = @weight;")
    point.inputs["Bindings"].default_value = bindings + ",f@extra"
    mesh = evaluated(ob)
    check_point(mesh, 3)
    extra = [w if i % 2 == 0 else 0 for i, w in enumerate(read(mesh, "weight"))]
    assert read(mesh, "extra") == extra
    compiled = api.status(key)["compilations"]
    point.inputs["Bindings"].default_value = bindings + ",v@extra"
    assert read(evaluated(ob), "extra", "POINT", "FLOAT_VECTOR") == [(v, v, v) for v in extra]
    assert api.status(key)["compilations"] == compiled + 1
    point.inputs["Bindings"].default_value = bindings + ",f@extra"
    assert read(evaluated(ob), "extra") == extra
    assert api.status(key)["compilations"] == compiled + 1
    point.source.from_string(program)
    point.inputs["Bindings"].default_value = "rv@P, v@flow, rf@weight, f@weight"
    check_point(evaluated(ob), 3)
    assert api.status(key)["compilations"] == compiled + 2
    point.inputs["Bindings"].default_value = bindings + ",f@a,f@b,f@c,f@d"
    check_point(evaluated(ob), 3)
    for bad in (bindings + ",f@a,f@b,f@c,f@d,f@e", "f@position", "f@ref_weight", "f@offset",
                "v@custom_normal", "f@group_weight", "f@1leading", "f@x,", "f@" + "a" * 64,
                "f@weight,v@weight", "v@weight", "f@face_mask", "f@point_mask", "f@weight,rf@absent",
                "f@weight,rv@weight", "f@weight,rf@face_src"):
        point.inputs["Bindings"].default_value = bad
        rejected(bad)
    point.inputs["Bindings"].default_value = bindings
    reference.inputs["Object"].default_value = short
    rejected("reference length")
    reference.inputs["Object"].default_value = ref
    tree.links.remove(point.inputs["Reference"].links[0])
    rejected("unlinked reference")
    point.inputs["Bindings"].default_value = ""
    point.source.from_string("@P += @offset;")
    mesh = evaluated(ob)
    assert positions(mesh) == [(x + (3 if i % 2 == 0 else 0), y, z)
                               for i, (x, y, z) in enumerate(original)]
    check_batch("Point", 8, 3, 3)
    tree.links.new(reference.outputs["Geometry"], point.inputs["Reference"])
    point.inputs["Bindings"].default_value = bindings
    point.source.from_string(program)
    check_point(evaluated(ob), 3)
    for invalid in ("@ref_weight = 1;", "@ref_P.x = 1;", "@ptnum = 1;"):
        failed(point, invalid, "INVALID_PROGRAM")
    failed(point, "@flow += 7; @P.x += 8; @weight = 1 / (@ptnum - 2);", "COMPUTATION_FAILED")
    point.source.from_string(program)
    check_point(evaluated(ob), 3)
    assert api.status(key)["generation"] > baseline["generation"]
    print("QX Mesh Wrangle bindings, selection, reference, cache and recovery PASS", flush=True)

    def check_domain(mesh, name, count, start):
        selected = [i % 2 == 1 if name == "face" else i % 3 == 0 for i in range(count)]
        rows = [start + 2 * i if selected[i] else 0 for i in range(count)]
        vectors = [(rows[i], i, 1) if selected[i] else (0, 0, 0) for i in range(count)]
        assert read(mesh, name + "_id", name.upper()) == rows
        assert read(mesh, "dir_" + name, name.upper(), "FLOAT_VECTOR") == vectors

    def domain_case(name, index, count, start):
        code = (f"@{name}_id = @{index} + @ref_{name}_src;\n"
                f"@dir_{name} = set(@{name}_id, @{index}, @offset.x);")
        fields = f"f@{name}_id,v@dir_{name},rf@{name}_src"
        node = create(name + "_wrangle", code, fields, name + "_mask")
        mesh = evaluated(ob)
        check_shape(node)
        check_batch(name.title(), count, 5, 4)
        check_domain(mesh, name, count, start)
        assert positions(mesh) == original and topology(mesh) == original_topology
        for bad in (f"rf@{name}_src", "f@weight", "f@keep"):
            node.inputs["Bindings"].default_value = bad
            rejected((name, bad))
        node.inputs["Bindings"].default_value = fields
        for invalid in (f"@{index} = 1;", f"@{name}_id = @P.x;"):
            failed(node, invalid, "INVALID_PROGRAM")
        # The first selected row has completed both stores before a later row faults.
        failed(node, code + f"\n@{name}_id = 1 / (@{index} - 3);", "COMPUTATION_FAILED")
        node.source.from_string(code)
        check_domain(evaluated(ob), name, count, start)
        return node

    face = domain_case("face", "primnum", 6, 20)
    corner = domain_case("corner", "vtxnum", 24, 30)
    detail_code = """@value = @numpt + @numprim + @numvtx + @offset.x;
        @vector = set(@numpt, @numprim, @numvtx) + @offset;"""
    detail = create("detail_wrangle", detail_code)
    detail.inputs["Offset"].default_value = (2, 3, 4)

    def store(name, domain, kind, socket):
        node = tree.nodes.new("GeometryNodeStoreNamedAttribute")
        node.data_type = kind
        node.domain = domain
        node.inputs["Name"].default_value = name
        tree.links.new(detail.outputs[socket], node.inputs["Value"])
        return node

    total = store("total", "POINT", "FLOAT", "Value")
    counts = store("counts", "FACE", "FLOAT_VECTOR", "Vector")
    chain(tree, detail, total, counts, out)

    def check_detail(mesh):
        assert read(mesh, "total") == [40] * 8
        assert read(mesh, "counts", "FACE", "FLOAT_VECTOR") == [(10, 9, 28)] * 6
        assert topology(mesh) == original_topology
        assert read(mesh, "keep", "FACE", "INT") == list(range(77, 83))

    mesh = evaluated(ob)
    check_shape(detail, detail=True)
    check_batch("Detail", 1, 4, 4)
    check_detail(mesh)
    assert positions(mesh) == original
    for index in ("numpt", "numprim", "numvtx"):
        failed(detail, f"@{index} = 1;", "INVALID_PROGRAM")
    failed(detail, "@value = 1; @vector = @offset / 0;", "COMPUTATION_FAILED")
    detail.source.from_string(detail_code)
    check_detail(evaluated(ob))
    print("QX Face, Corner and Detail native domains PASS", flush=True)

    # Compose all four domains and save the full graph, including the second input and both
    # single-value outputs. Re-save once with the real ZIP disabled so no descriptor can rebuild it.
    chain(tree, point, face, corner, detail)

    def check_chain(mesh):
        check_point(mesh, 3)
        check_domain(mesh, "face", 6, 20)
        check_domain(mesh, "corner", 24, 30)
        check_detail(mesh)
        assert read(ref.data, "face_src", "FACE") == list(range(20, 26))
        assert read(ref.data, "corner_src", "CORNER") == list(range(30, 54))

    def layout(group):
        sockets = [(n.name, n["qx_effect"], n.qx_mesh_domain, n.source.name, n.source.as_string(),
                    n.inputs[4].default_value, tuple(n.inputs["Offset"].default_value),
                    [(s.identifier, s.bl_idname, s.is_unavailable) for s in (*n.inputs, *n.outputs)])
                   for n in group.nodes if n.bl_idname == "GeometryNodeQXExternal"]
        links = [(link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier)
                 for link in group.links]
        assert len(sockets) == 4
        return sorted(sockets), sorted(links)

    check_chain(evaluated(ob))
    # A downstream failure must discard the earlier point and face changes as well.
    corner_code = corner.source.as_string()
    failed(corner, corner_code + "\n@corner_id = 1 / (@vtxnum - 3);", "COMPUTATION_FAILED")
    corner.source.from_string(corner_code)
    check_chain(evaluated(ob))
    expected_layout = layout(tree)
    ob_name, ref_name = ob.name, ref.name
    path = str(Path(os.environ["BLENDER_USER_EXTENSIONS"]).resolve().parent / "wrangle_domains.blend")
    owner = "bl_ext.user_default.qx_wrangle"
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    assert bpy.ops.preferences.addon_disable(module=owner) == {'FINISHED'}
    assert not api.status(key)["pid"]
    for missing in (True, False):
        assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True) == {'FINISHED'}
        ob, ref = bpy.data.objects[ob_name], bpy.data.objects[ref_name]
        tree = ob.modifiers["qx_modifier"].node_group
        assert layout(tree) == expected_layout
        for node in tree.nodes:
            if node.bl_idname == "GeometryNodeQXExternal":
                assert node.source.users == 1 and node["qx_package"] == key
        if missing:
            untouched(evaluated(ob))
            assert not api.status(key)["pid"]
            assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
            assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
        else:
            check_chain(evaluated(ob))
    print("QX Wrangle chained domains, missing ZIP and recovery PASS", flush=True)
