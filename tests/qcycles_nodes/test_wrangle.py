# SPDX-License-Identifier: GPL-2.0-or-later
"""Black-box Point Wrangle regressions, invoked from the isolated Windows ZIP tests."""


def run(make, ext, chain, evaluated):
    import bpy

    api = bpy.qcycles_nodes
    key = next(item["key"] for item in api.packages() if item["id"] == "qx_wrangle")
    ob, tree, inp, out = make()
    node = ext(tree, key, "point_wrangle", 2)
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
