# SPDX-License-Identifier: GPL-2.0-or-later
"""Construction tools only. Evaluations read the native spline without Python handlers."""
from math import acos, cos, hypot, pi, sin, sqrt, tan, tau

import bpy
from .i18n import tr

KEY = "qx_motion_shapes@0.2.0"
KINDS = {"rectangle": 'Rectangle', "rounded": 'Rounded Rectangle', "ellipse": 'Ellipse',
         "polygon": 'Polygon', "star": 'Star', "path": 'Free Path'}
PAINT = {"fill": 'Fill', "stroke": 'Stroke', "gradient_fill": 'Gradient Fill', "gradient_stroke": 'Gradient Stroke',
         "radial_fill": 'Radial Fill', "radial_stroke": 'Radial Stroke'}


def fillet(coords, radius):
    """Trim polygon edges at the tangent points. Bound the tangent distance
    by the two adjacent half-edges and approximate each arc with cubic handles.
    """
    result = []
    for index, (x, y) in enumerate(coords):
        def direction(p):
            dx, dy = p[0]-x, p[1]-y
            length = hypot(dx, dy)
            return dx/length, dy/length, length
        u, v, a = direction(coords[index-1])
        m, n, b = direction(coords[(index+1) % len(coords)])
        angle = acos(max(-1., min(1., u*m + v*n))) / 2
        if angle < 1e-6 or pi/2-angle < 1e-6:
            result.append(((x,y), None, None))
            continue
        dist = min(radius / tan(angle), .499*min(a,b))
        handle = 4/3 * dist * tan(angle) * tan((pi/2-angle)/2)
        result.append(((x+dist*u, y+dist*v), None, (-handle*u, -handle*v)))
        result.append(((x+dist*m, y+dist*n), (-handle*m, -handle*n), None))
    return result


def geometry(kind, w, h, radius, sides, inner):
    """Return control points plus optional tangent offsets in image pixels."""
    a, b = w / 2, h / 2
    k = 4 * (sqrt(2) - 1) / 3
    if kind == "ellipse":
        return [((0,b), (-a*k,0), (a*k,0)), ((a,0), (0,b*k), (0,-b*k)),
                ((0,-b), (a*k,0), (-a*k,0)), ((-a,0), (0,-b*k), (0,b*k))]
    if kind == "rounded" and radius > 0:
        r = min(a, b, radius)
        x, y, m = a-r, b-r, k*r
        # Remove coincident anchors at the ends of straight sections of a capsule.
        knots = [((-x,b), (-m,0), None), ((x,b), None, (m,0)),
                 ((a,y), (0,m), None), ((a,-y), None, (0,-m)),
                 ((x,-b), (m,0), None), ((-x,-b), None, (-m,0)),
                 ((-a,-y), (0,-m), None), ((-a,y), None, (0,m))]
        result = []
        for co, left, right in knots:
            if result and co == result[-1][0]:
                result[-1] = (co, result[-1][1], right)
            else:
                result.append((co, left, right))
        return result
    if kind in {"rectangle", "rounded"}:
        coords = [(-a,b), (a,b), (a,-b), (-a,-b)]
    elif kind == "path":
        coords = [(-a,-b*.55), (-a*.5,b*.75), (0,0), (a*.5,-b*.75), (a,b*.55)]
    else:
        n = sides * (2 if kind == "star" else 1)
        coords = []
        for i in range(n):
            r = inner if kind == "star" and i % 2 else 1
            t = tau * i / n
            coords.append((r*a*sin(t), r*b*cos(t)))
        if radius > 0:
            return fillet(coords, radius)
    return [(co, None, None) for co in coords]


def populate(curve, kind, w, h, radius, sides, inner, rotation, x, y):
    keys = geometry(kind, w, h, radius, sides, inner)
    c, s = cos(rotation), sin(rotation)

    def xy(co, delta=(0, 0)):
        u, v = co[0]+delta[0], co[1]+delta[1]
        return x+c*u-s*v, y+s*u+c*v, 0

    curve.dimensions = '2D'
    spline = curve.splines.new('BEZIER')
    spline.use_cyclic_u = kind != 'path'
    spline.bezier_points.add(len(keys) - 1)
    for p, (co, left, right) in zip(spline.bezier_points, keys):
        p.handle_left_type = p.handle_right_type = 'FREE'
        p.co = xy(co)
    for p, (co, left, right) in zip(spline.bezier_points, keys):
        if kind == 'path':
            p.handle_left_type = p.handle_right_type = 'AUTO'
            continue
        # VECTOR lets native dragging keep straight edges straight. Curved sides
        # have explicit handles so they remain editable in the Viewer.
        if left:
            p.handle_left = xy(co, left)
        else:
            p.handle_left_type = 'VECTOR'
        if right:
            p.handle_right = xy(co, right)
        else:
            p.handle_right_type = 'VECTOR'
        if left and right and kind == 'ellipse':
            p.handle_left_type = p.handle_right_type = 'ALIGNED'


def size(scene):
    r = scene.render
    return tuple(max(1, v * r.resolution_percentage // 100) for v in (r.resolution_x, r.resolution_y))


def default_curve(node, curve, scene):
    unit = min(size(scene))
    vector = node.get("qx_effect") == "vector_curve"
    kind = node.get("motion_preset", "ellipse" if vector else "path")
    if kind not in KINDS:
        kind = "path"
    w = unit * (.52 if kind in ("rectangle", "rounded", "path") else .38)
    h = unit * .34 if kind in ("rectangle", "rounded", "path") else w
    # Use the same pen overlay as the sidebar, also for Shift-A / New.
    node["mg_pen"] = True
    node.show_curve_gizmo = False
    curve.name = tr(KINDS[kind])
    populate(curve, kind, w, h, unit*.06 if kind == "rounded" else 0,
             5 if kind == "star" else 6, .48, 0, 0, 0)


def active_shape(tree):
    n = tree.nodes.active
    if (n and n.bl_idname == "CompositorNodeQXExternal" and n.get("qx_package") == KEY
            and n.get("qx_effect") in {"path", "path_fx", "stroke_style", "vector_stack"} and len(n.inputs) >= 7 and len(n.outputs) == 3):
        return n
    return None


def active_vector(tree):
    n = tree.nodes.active
    if (n and n.bl_idname == "CompositorNodeQXExternal" and n.get("qx_package") == KEY
            and n.get("qx_effect") == "vector_curve" and len(n.inputs) == 10 and len(n.outputs) == 3):
        return n
    return None


def object_for(scene, curve):
    return next((o for o in scene.objects if o.type == 'CURVE' and o.data == curve), None)


def link_curve(scene, curve):
    obj = bpy.data.objects.new(curve.name, curve)
    try:
        obj.hide_render = True
        scene.collection.objects.link(obj)
        return obj
    except Exception:
        bpy.data.objects.remove(obj, do_unlink=True)
        raise


def select(tree, node):
    for other in tree.nodes:
        other.select = other == node
    tree.nodes.active = node
    tree.update_tag()


def create(tree, scene, kind, location=(0, 0), target=None, preview=True, *,
           vector=False, reference=None, domain=None, link_object=True, **options):
    """Add a shape or complete a manually bound node. Never rewrite an existing spline or reroute a link."""
    if (not bpy.qcycles_nodes.is_trusted() or not tree.is_editable or kind not in KINDS
            or (target is not None and (active_vector(tree) if vector else active_shape(tree)) != target)
            or (reference is not None and not usable(reference))):
        raise ValueError(tr('Select a Motion Shape in an editable compositor tree'))
    dims = size(scene)
    unit = min(dims)
    w = unit * (.52 if kind in ('rectangle', 'rounded', 'path') else .38)
    params = dict(w=w, h=unit*.34 if kind in ('rectangle', 'rounded', 'path') else w,
                  radius=unit*.06 if kind == "rounded" else 0, sides=5 if kind == 'star' else 6, inner=.48, rotation=0, x=0, y=0)
    params.update(options)
    nodes, links = tree.nodes, tree.links
    made, added = [], []
    old_active = nodes.active
    selected = [n for n in nodes if n.select]
    curve = obj = None
    node = target
    try:
        if node is None:
            node = bpy.qcycles_nodes.new(tree, KEY, "vector_curve" if vector else "path", initialize_curve=False)
            made.append(node)
            node.width, node.location = 224, location
            if not vector:
                node.label = node.name = tr(KINDS[kind])
                node.inputs[3].default_value = max(1., round(unit * .007, 1))
                if kind != 'path':
                    node.inputs[1].default_value = (.045,.37,.95,1)
            elif kind == 'path' and reference is None:
                node.inputs[9].default_value = max(2., round(unit * .045, 1))
            if reference is not None:
                node.curve = reference
        if node.curve is None:
            if not scene.is_editable:
                raise ValueError(tr('Scene is read-only'))
            curve = bpy.data.curves.new(tr('Vector Curve') if vector else tr(KINDS[kind]), 'CURVE')
            populate(curve, kind, **params)
            if link_object:
                obj = link_curve(scene, curve)
            node.curve = curve
            node["motion_preset"] = kind
        canvas_input = node.inputs[8 if vector else 0]
        if not canvas_input.is_linked and domain is not None:
            added.append(links.new(domain, canvas_input))
        if not canvas_input.is_linked:
            canvas = next((n for n in nodes if n.bl_idname == 'CompositorNodeBlankImage'
                           and n.get('motion_canvas') == 1 and not n.mute and not n.parent
                           and not n.inputs["Size"].is_linked and tuple(n.inputs["Size"].default_value) == dims), None)
            if canvas is None:
                canvas = nodes.new('CompositorNodeBlankImage')
                made.append(canvas)
                canvas['motion_canvas'] = 1
                canvas.label = tr('Canvas · Pixel Size')
                canvas.location = node.location_absolute.x - 260, node.location_absolute.y
                canvas.inputs["Size"].default_value = dims
                canvas.inputs["Color"].default_value = (0, 0, 0, 0)
            added.append(links.new(canvas.outputs[0], canvas_input))
        if preview and not any(n.bl_idname == "CompositorNodeViewer" for n in nodes):
            viewer = nodes.new("CompositorNodeViewer")
            made.append(viewer)
            viewer.location = node.location_absolute.x + 290, node.location_absolute.y
            added.append(links.new(node.outputs[0], viewer.inputs[0]))
            nodes.active = viewer
        node["mg_pen"] = True
        node.show_curve_gizmo = False
        select(tree, node)
        return node
    except Exception:
        for link in reversed(added):
            links.remove(link)
        if target is not None and curve is not None and target.curve == curve:
            target.curve = None
        for n in reversed(made):
            nodes.remove(n)
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if curve is not None and not curve.users:
            bpy.data.curves.remove(curve)
        for n in nodes:
            n.select = n in selected
        nodes.active = old_active
        raise


def add_style(tree, shape, effect):
    if effect not in PAINT or active_shape(tree) != shape or not bpy.qcycles_nodes.is_trusted():
        raise ValueError(tr('Select a shape node first'))
    node = bpy.qcycles_nodes.new(tree, KEY, effect)
    try:
        stroke = effect.endswith("stroke")
        socket = shape.outputs[2 if stroke else 1]
        node.width = 210
        x, y = shape.location_absolute.x+shape.width+90, shape.location_absolute.y
        occupied = [(n.location_absolute.x, n.location_absolute.y) for n in tree.nodes if n != node]
        while any(abs(x-a) < 222 and abs(y-b) < 340 for a,b in occupied):
            y -= 375
        node.location = (x,y)
        tree.links.new(socket, node.inputs[0])
        node.inputs[2].default_value = shape.inputs[2 if stroke else 1].default_value
        select(tree, shape)
        return node
    except Exception:
        tree.nodes.remove(node)
        raise


def curve_source(tree):
    n = tree.nodes.active
    if n and n.bl_idname == "CompositorNodeBezierPath":
        return (n, n.object.data if n.object and n.object.type == 'CURVE' else None)
    shape = active_shape(tree) or active_vector(tree)
    return (shape, shape.curve if shape else None)


def usable(curve):
    return (curve is not None and curve.dimensions == '2D' and len(curve.splines) > 0 and
            all(s.type == 'BEZIER' and len(s.bezier_points) >= 2 for s in curve.splines))


def add_vector(tree, scene, source, stroke=False, location=None, preview=False):
    """Share the selected Curve ID directly. Never add an intermediate rasterizer."""
    active, curve = curve_source(tree)
    if source is None or source != active or not usable(curve):
        return None
    native = source.bl_idname == "CompositorNodeBezierPath"
    if not native and active_shape(tree) != source:
        return None
    nodes = tree.nodes
    old = {n.as_pointer() for n in nodes}
    try:
        domain = None
        if not native and source.inputs[0].is_linked:
            domain = source.inputs[0].links[0].from_socket
        if location is None:
            x, y = source.location_absolute.x + source.width + 94, source.location_absolute.y
            occupied = [(n.location_absolute.x, n.location_absolute.y) for n in nodes]
            while any(abs(x-a) < 235 and abs(y-b) < 455 for a,b in occupied):
                y -= 475
            location = x, y
        node = create(tree, scene, "path", location, preview=preview, vector=True,
                      reference=curve, domain=domain)
        if native:
            tree.links.new(source.outputs['Tangent'], node.inputs[7])
            node.inputs[4].default_value = 0
        if stroke or not any(s.use_cyclic_u for s in curve.splines):
            node.inputs[9].default_value = 6 if native else max(.01, source.inputs[3].default_value)
        return node
    except Exception:
        for n in list(nodes):
            if n.as_pointer() not in old:
                nodes.remove(n)
        select(tree, source)
        raise
