# SPDX-License-Identifier: GPL-2.0-or-later

"""Native NURBS inputs through the same CPU/GPU render path used by the image package."""


def _roundtrip(curve, directory):
    import tempfile
    import bpy

    groups = bpy.data.node_groups
    original = groups.new("NURBS reference test", "CompositorNodeTree")
    first, second = (original.nodes.new("CompositorNodeQXCurvePosition") for _ in range(2))
    first.name, second.name = "First", "Second"
    first.curve = second.curve = curve
    first.inputs["Factor"].default_value = 0.25
    original.links.new(first.outputs["X"], second.inputs["Factor"])
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = str(Path(tmp) / "references.blend")
        name = original.name
        bpy.data.libraries.write(path, {original}, fake_user=True)
        groups.remove(original)
        with bpy.data.libraries.load(path, link=False) as (_, dest):
            dest.node_groups = [name]
        restored = dest.node_groups[0]
        first, second = restored.nodes["First"], restored.nodes["Second"]
        loaded = first.curve
        assert loaded and loaded == second.curve and loaded != curve
        assert loaded.splines[0].type == "NURBS" and loaded.splines[0].points[1].weight == 3
        assert first.inputs["Factor"].default_value == 0.25
        assert second.inputs["Factor"].links[0].from_socket == first.outputs["X"]
        groups.remove(restored)
        bpy.data.curves.remove(loaded)


def run(tree, gain, render):
    from pathlib import Path
    import bpy

    scene = bpy.context.scene
    frame = scene.frame_current
    factor = gain.inputs["Factor"]
    assert not factor.is_linked
    curve = bpy.data.curves.new("Compositor path", type="CURVE")
    curve.dimensions = "3D"
    users = curve.users
    node = tree.nodes.new("CompositorNodeQXCurvePosition")
    parameter = node.inputs["Factor"]
    assert parameter.type == "VALUE"
    assert [(s.name, s.type) for s in node.outputs] == [("X", "VALUE"), ("Y", "VALUE"), ("Z", "VALUE")]

    def check(label, value):
        pixels = render("curve_" + label)
        expected = (value * 0.125, value * 0.25, value * 0.375, 1.0)
        assert pixels[:4] == pixels[-4:] == expected, (label, pixels[:4], expected)

    try:
        tree.links.new(node.outputs["X"], factor)
        render("curve_missing", "requires a Curve data-block")
        node.curve = curve
        assert curve.users == users + 1 and node.curve == curve
        render("curve_empty", "requires one valid NURBS")
        spline = curve.splines.new("NURBS")
        spline.points.add(2)
        spline.order_u = 3
        spline.use_endpoint_u = True
        for point, x, weight in zip(spline.points, (1, 4, 3), (1, 3, 1)):
            point.co = (x, x + 1, x + 2, weight)[:len(point.co)]
            point.weight = weight

        # At t=1/2, the rational quadratic basis is (1, 6, 1) / 8.
        parameter.default_value = 0.5
        for axis, value in (("Y", 4.5), ("Z", 5.5), ("X", 3.5)):
            tree.links.new(node.outputs[axis], factor)
            check(axis, value)
        assert parameter.inferred_structure_type == "SINGLE"
        assert all(s.inferred_structure_type == "SINGLE" for s in node.outputs)
        spline.points[1].co.x = 2
        check("edit", 2)
        spline.points[1].co.x = 4
        _roundtrip(curve, Path(scene.render.filepath).parent)
        assert curve.users == users + 1

        # Only the Curve ID is animated here. There is no Object, and Factor stays fixed.
        middle = spline.points[1]
        for f, x in ((1, 2), (3, 4)):
            middle.co.x = x
            assert middle.keyframe_insert(data_path="co", index=0, frame=f)
        scene.frame_set(1)
        check("animated_id_start", 2)
        scene.frame_set(3)
        check("animated_id_end", 3.5)
        for f in (1, 3):
            assert middle.keyframe_delete(data_path="co", index=0, frame=f)
        middle.co.x = 4

        for f, t in ((1, 0.0), (3, 1.0)):
            parameter.default_value = t
            assert parameter.keyframe_insert(data_path="default_value", frame=f)
        scene.frame_set(1)
        check("start", 1)
        scene.frame_set(3)
        check("end", 3)
        for f in (1, 3):
            assert parameter.keyframe_delete(data_path="default_value", frame=f)

        spline.use_endpoint_u = False
        spline.use_cyclic_u = True
        for t in (0, 1):
            parameter.default_value = t
            check("loop_" + str(t), 3.25)

        for point in spline.points:
            point.weight = 0
        render("curve_weights", "requires one valid NURBS")
        for point in spline.points:
            point.weight = 1
        extra = curve.splines.new("POLY")
        render("curve_multiple", "requires one valid NURBS")
        curve.splines.remove(extra)
        check("recovered", 2.5)
        node.curve = None
        assert curve.users == users
    finally:
        tree.nodes.remove(node)
        bpy.data.curves.remove(curve)
        scene.frame_set(frame)
    assert not factor.is_linked
