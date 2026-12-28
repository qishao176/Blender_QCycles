# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit native 2D curves on the compositor backdrop or a dedicated Viewer canvas."""
import bpy
from .i18n import tr
from bpy.props import BoolProperty, EnumProperty, FloatProperty
from mathutils import Vector
from mathutils.geometry import interpolate_bezier
from .shapes import active_shape, active_vector, usable, object_for, link_curve, create, size
from . import keys as K

_seen = {}
_maps = []
_draw = []
_drag = {}
# Only opt-in Image Editor spaces forward clicks. Keep no RNA pointers across undo.
_canvases = {}
_draft = {}
_alt_windows = set()
_picked = {}


def point_target(ctx, n):
    return (ctx.area.as_pointer(), n.as_pointer(), n.curve.session_uid, K.active_index(n.curve), K.selected(n.curve))


class NODE_OT_mg_hint(bpy.types.Operator):
    """Show pen shortcuts while holding Alt"""
    bl_idname = 'node.mg_hint'
    bl_label = 'Pen Shortcuts'
    bl_options = {'INTERNAL'}

    def invoke(self, ctx, event):
        self.window_id = ctx.window.as_pointer()
        if self.window_id in _alt_windows or not basis(ctx):
            return {'PASS_THROUGH'}
        _alt_windows.add(self.window_id)
        redraw(ctx)
        ctx.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL', 'PASS_THROUGH'}

    def cancel(self, ctx):
        _alt_windows.discard(self.window_id)
        if ctx.screen:
            redraw(ctx)

    def modal(self, ctx, event):
        # Watch only until release, even when the pointer leaves the original area.
        if (self.window_id not in _alt_windows or event.type == 'WINDOW_DEACTIVATE' or
                (event.type in {'LEFT_ALT', 'RIGHT_ALT'} and event.value == 'RELEASE') or
                (event.type == 'MOUSEMOVE' and not event.alt)):
            self.cancel(ctx)
            return {'CANCELLED', 'PASS_THROUGH'}
        return {'PASS_THROUGH'}


def source_space(space):
    if space and space.type == 'IMAGE_EDITOR':
        source = _canvases.get(space.as_pointer())
        if (not source or space.mode != 'VIEW' or
                (space.image and space.image.type != 'COMPOSITING')):
            return None
        return next((a.spaces.active for a in bpy.context.screen.areas
                     if a.type == 'NODE_EDITOR' and a.spaces.active.as_pointer() == source), None)
    return space


def redraw(ctx):
    for area in ctx.screen.areas:
        if area.type in {'NODE_EDITOR', 'IMAGE_EDITOR'}:
            area.tag_redraw()


def ensure_object(ctx, c):
    if not object_for(ctx.scene, c):
        K.check(ctx.scene.is_editable, tr('Scene is read-only'))
        link_curve(ctx.scene, c)
        ctx.view_layer.update()
    obj = focus(ctx.view_layer, c)
    K.check(obj and obj.is_editable and not obj.override_library, tr('Show the shared curve and enable selection'))
    return obj


def attach(ctx):
    """Use a separate image space without changing a user's existing editor or Viewer links."""
    source = source_space(ctx.space_data)
    K.check(source is not None, tr('Select a Motion Graphics node in the compositor'))
    ptr = source.as_pointer()
    screen = ctx.screen
    area = next((a for a in screen.areas if a.type == 'IMAGE_EDITOR' and
                 _canvases.get(a.spaces.active.as_pointer()) == ptr and
                 a.spaces.active.mode == 'VIEW' and
                 (not a.spaces.active.image or a.spaces.active.image.type == 'COMPOSITING')), None)
    # Reuse a Viewer already visible on this screen, including after reopening
    # a project. Never take over an unrelated photo, texture or paint workspace.
    if area is None:
        area = next((a for a in screen.areas if a.type == 'IMAGE_EDITOR'
                     and a.spaces.active.as_pointer() not in _canvases
                     and a.spaces.active.mode == 'VIEW' and a.spaces.active.image
                     and a.spaces.active.image.type == 'COMPOSITING'), None)
    if area is None:
        K.check(ctx.area.type == 'NODE_EDITOR', tr('Open the canvas from the compositor'))
        before = {a.as_pointer() for a in screen.areas}
        vertical = ctx.area.width > ctx.area.height
        region = next(r for r in ctx.area.regions if r.type == 'WINDOW')
        with ctx.temp_override(region=region):
            bpy.ops.screen.area_split(direction='VERTICAL' if vertical else 'HORIZONTAL', factor=.5)
        area = next((a for a in screen.areas if a.as_pointer() not in before), None)
        K.check(area, tr('Enlarge the compositor to open the canvas'))
        area.type = 'IMAGE_EDITOR'
        image = area.spaces.active
        image.mode = 'VIEW'
        image.show_region_toolbar = False
        image.show_region_ui = False
    image = area.spaces.active
    _canvases[image.as_pointer()] = ptr
    image.mode = 'VIEW'
    viewer = next((im for im in bpy.data.images if im.type == 'COMPOSITING'), None)
    if viewer:
        image.image = viewer
    # Fit after Blender has assigned the split regions their final size.
    def fit():
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'IMAGE_EDITOR' and _canvases.get(area.spaces.active.as_pointer()) == ptr:
                    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                    if region and area.spaces.active.image:
                        with bpy.context.temp_override(window=window, area=area, region=region):
                            if bpy.ops.image.view_all.poll():
                                bpy.ops.image.view_all(fit_view=True)
        return None
    bpy.app.timers.register(fit, first_interval=.35)
    redraw(ctx)


def sketching(n):
    if not n or not n.curve:
        return False
    return _draft.get('target') == (n.id_data.session_uid, n.as_pointer(), n.curve.session_uid)


def blank_preview(n):
    # Only hide the template in a freshly generated preview while sketching.
    # No temporary socket or link changes to persist on save, undo or cancel.
    if sketching(n):
        _draft['blank'] = True


def stamp(ctx, n):
    c = n.curve
    return (n.as_pointer(), c.session_uid, ctx.scene.frame_current, K.active_index(c),
            tuple((len(s.bezier_points), s.use_cyclic_u) for s in c.splines))


def start_draft(n, append):
    K.check(not _draft, tr('Finish or cancel the other draft first'))
    _draft.update(target=(n.id_data.session_uid, n.as_pointer(), n.curve.session_uid),
                  points=[], history=[], append=append)


def finish(ctx, n, close):
    data = _draft['points']
    K.check(len(data) >= (3 if close else 2), tr('Use three points to close a path or two to leave it open'))
    if _draft.get('append'):
        obj = ensure_object(ctx, n.curve)
        K.resize(ctx, obj, 0, None, False, append=data, close=close)
        _draft.clear()
        refresh(ctx, n)
        return
    c = bpy.data.curves.new(tr('Pen Path'), 'CURVE')
    obj = None
    try:
        c.dimensions = '2D'
        sp = c.splines.new('BEZIER')
        sp.use_cyclic_u = close
        sp.bezier_points.add(len(data)-1)
        for p in sp.bezier_points:
            p.handle_left_type = p.handle_right_type = 'FREE'
        K.put(sp.bezier_points, data)
        # Keep smooth pairs linked when the user explicitly switches to
        # Blender's native (length-preserving) Viewer gizmo.
        for point, (left, co, right) in zip(sp.bezier_points, data):
            if left != co and (left + right - 2 * co).length < 1.e-5:
                point.handle_left_type = point.handle_right_type = 'ALIGNED'
        K.mark(c, 0 if close else len(data)-1)
        obj = link_curve(ctx.scene, c)
        n.curve = c
    except Exception:
        if obj:
            bpy.data.objects.remove(obj, do_unlink=True)
        if not c.users:
            bpy.data.curves.remove(c)
        raise
    if active_vector(n.id_data) and not close and not n.inputs[9].is_linked and not n.inputs[9].default_value:
        n.inputs[9].default_value = 6
    n["motion_preset"] = "path"
    _draft.clear()
    ctx.view_layer.update()
    focus(ctx.view_layer, c)
    refresh(ctx,n)


def binding(space):
    space = source_space(space)
    if not space or space.type != 'NODE_EDITOR' or space.tree_type != 'CompositorNodeTree':
        return None
    tree = space.edit_tree
    if tree and tree.is_editable and bpy.qcycles_nodes.is_trusted():
        n = active_shape(tree) or active_vector(tree)
        if n and n.select and usable(n.curve):
            return n
    return None


def shared(layer,c):
    obj = layer.objects.active
    if obj and obj.type == 'CURVE' and obj.data == c and not obj.hide_select and obj.visible_get(view_layer=layer):
        return obj
    return next((o for o in layer.objects if o.type == 'CURVE' and o.data == c
                 and not o.hide_select and o.visible_get(view_layer=layer)),None)


def focus(layer,c):
    obj = shared(layer,c)
    if (obj and obj.mode == 'OBJECT' and not obj.hide_select and obj.visible_get(view_layer=layer)
            and (not layer.objects.active or layer.objects.active.mode == 'OBJECT')):
        obj.select_set(True, view_layer=layer)
        layer.objects.active = obj
        return obj


def sync():
    # Only respond to a changed editor selection. Never force a 3D selection every tick.
    live = {}
    try:
        if bpy.app.is_job_running('RENDER'):
            return .25
        if _draft:
            # A renamed node keeps its draft. Deleting it or rebinding the
            # curve must never leave an unreachable draft blocking the pen.
            tree_uid, node_ptr, curve_uid = _draft['target']
            tree = next((t for t in bpy.data.node_groups if t.session_uid == tree_uid), None)
            node = next((n for n in tree.nodes if n.as_pointer() == node_ptr), None) if tree else None
            curve = getattr(node, 'curve', None)
            if not curve or curve.session_uid != curve_uid or not usable(curve):
                _draft.clear()
        images = set()
        sources = set()
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == 'IMAGE_EDITOR':
                    space = area.spaces.active
                    if space.mode == 'VIEW' and (not space.image or space.image.type == 'COMPOSITING'):
                        images.add(space.as_pointer())
                if area.type != 'NODE_EDITOR':
                    continue
                sources.add(area.spaces.active.as_pointer())
                n = binding(area.spaces.active)
                if not n:
                    continue
                idx = (win.as_pointer(),area.as_pointer())
                stamp = (n.as_pointer(),n.curve.session_uid,win.view_layer.as_pointer())
                if _seen.get(idx) != stamp:
                    focus(win.view_layer,n.curve)
                    area.tag_redraw()
                live[idx] = stamp
        for ptr, source in list(_canvases.items()):
            if ptr not in images or source not in sources:
                _canvases.pop(ptr)
        if _seen != live:
            for win in bpy.context.window_manager.windows:
                for a in win.screen.areas:
                    if a.type == 'IMAGE_EDITOR' and a.spaces.active.as_pointer() in _canvases:
                        a.tag_redraw()
        _seen.clear()
        _seen.update(live)
    except (ReferenceError,RuntimeError,AttributeError):
        pass
    return .16


def target(ctx):
    n = binding(ctx.space_data)
    K.check(n and not n.mute, tr('Select an enabled shape or vector curve'))
    c = n.curve
    K.check(ctx.mode == 'OBJECT' and c.is_editable and not c.is_editmode and not c.override_library,
            tr('Edit local curves in Object Mode'))
    K.check(not c.animation_data or not (c.animation_data.action or c.animation_data.drivers or c.animation_data.nla_tracks),
            tr('Use the native editor for existing curve animation'))
    K.check(not ctx.screen or not ctx.screen.is_animation_playing, tr('Pause playback first'))
    K.check(not ctx.scene.frame_subframe and not bpy.app.is_job_running('RENDER'), tr('Edit on a whole frame outside rendering'))
    K.validate(c)
    return n,c


def editing(n):
    return n.get('mg_pen',False) and not n.show_curve_gizmo


def basis(ctx):
    space,r = ctx.space_data,ctx.region
    n = binding(space)
    if not n or n.mute or not editing(n) or r.type != 'WINDOW' or ctx.mode != 'OBJECT':
        return None
    if space.type == 'IMAGE_EDITOR':
        # Derive the transform from View2D after each pan/zoom. Normalized image
        # coordinates include the native pixel-center offset and display aspect.
        im = space.image
        if not im or min(im.size) < 2:
            w, h = size(ctx.scene)
            z = min(r.width/max(1,w), r.height/max(1,h)) * .86
            return n, Vector((r.width/2, r.height/2)), z
        x, y = r.view2d.region_to_view(0, 0)
        u, v = r.view2d.region_to_view(r.width, r.height)
        if u <= x or v <= y:
            return None
        scale = Vector((r.width/(u-x), r.height/(v-y)))
        return n, Vector(((.5-x)*scale.x, (.5-y)*scale.y)), Vector((scale.x/im.size[0], scale.y/im.size[1]))
    if not space.show_backdrop or not space.show_gizmo or not space.show_gizmo_active_node:
        return None
    if any(a.type == 'IMAGE_EDITOR' and source_space(a.spaces.active) == space for a in ctx.screen.areas):
        return None
    z = space.backdrop_zoom
    center = Vector((r.width//2,r.height//2)) + Vector(space.backdrop_offset) - Vector((z*.5,z*.5))
    return n,center,z


def path_at(a,b,t):
    q = 1-t
    return a[1]*(q*q*q) + a[2]*(3*q*q*t) + b[0]*(3*q*t*t) + b[1]*(t*t*t)


def locate(data,closed,pos,radius):
    best = (float('inf'),0,0)
    for j in range(len(data) if closed else len(data)-1):
        a,b = data[j],data[(j+1)%len(data)]
        samples = interpolate_bezier(a[1],a[2],b[0],b[1],25)
        for i,(p,q) in enumerate(zip(samples,samples[1:])):
            v = q-p
            f = max(0,min(1,(pos-p).dot(v)/max(1e-12,v.length_squared)))
            best = min(best,((pos-p-v*f).length_squared,j,(i+f)/24))
    dist,seg,t = best
    if dist > radius**2:
        return None
    a,b = data[seg],data[(seg+1)%len(data)]
    lo,hi = max(.002,t-1/24),min(.998,t+1/24)
    for _ in range(16):
        l,r = (2*lo+hi)/3,(lo+2*hi)/3
        if (path_at(a,b,l)-pos).length_squared < (path_at(a,b,r)-pos).length_squared:
            hi = r
        else:
            lo = l
    t = (lo+hi)*.5
    delta = pos-path_at(a,b,t)
    if delta.length <= radius:
        return seg, t, delta


def insertion(c, paths, pos, scale, radius):
    # Measure hits in screen space, including non-square pixel aspect.
    hits = []
    for si, (s, data) in enumerate(zip(c.splines, paths)):
        screen = [[Vector((p.x*scale.x,p.y*scale.y,0)) for p in knot] for knot in data]
        hit = locate(screen, s.use_cyclic_u, Vector((pos.x*scale.x,pos.y*scale.y,0)), radius)
        if hit:
            seg, t, delta = hit
            hits.append((delta.length, si, seg, t))
    if hits:
        _, si, seg, t = min(hits)
        return si, (seg, t, Vector((0,0,0)))
    si, i = K.active_index(c), K.selected(c)
    if i >= 0:
        seg = -1 if i == 0 and not c.splines[si].use_cyclic_u else i
        return si, (seg, None, pos-paths[si][i][1])


def refresh(ctx,n):
    K.publish(n.curve,n.id_data)
    redraw(ctx)


def align(knot, part, mode):
    other = 2 - part
    delta = knot[part] - knot[1]
    if mode == 'S':
        knot[other] = knot[1] - delta
    elif mode == 'L' and delta.length_squared:
        length = (knot[other] - knot[1]).length or delta.length
        knot[other] = knot[1] - delta.normalized() * length


def commit_paths(ctx, n, obj, paths, changed, policy, *, split=False):
    c = n.curve
    keyed = c.shape_keys or ctx.scene.tool_settings.use_keyframe_insert_auto
    types = K.native_types(c)
    for si, i in changed:
        mode = policy[si][i]
        if mode in K.MODES:
            types[si][i] = (K.MODES[mode],) * 2
        if split:
            # Preserve the asymmetric tangent without changing the next drag policy.
            types[si][i] = ('FREE', 'FREE')
    for si in {s for s, i in changed}:
        sp = c.splines[si]
        if keyed:
            # Key coordinates must stay independent of the Basis and other
            # frames. Let Blender compute Auto / Vector on this pose only.
            if any(m in {'A', 'V'} for m in policy[si]):
                temp = bpy.data.curves.new('Pen Tangents', 'CURVE')
                try:
                    temp.dimensions = '2D'
                    copy = temp.splines.new('BEZIER')
                    copy.use_cyclic_u = sp.use_cyclic_u
                    points = copy.bezier_points
                    points.add(len(paths[si]) - 1)
                    K.restore_types(points, [('FREE', 'FREE')] * len(points))
                    K.put(points, paths[si])
                    for p, m in zip(points, policy[si]):
                        if m in {'A', 'V'}:
                            p.handle_left_type = p.handle_right_type = K.MODES[m]
                    paths[si] = K.read(points)
                finally:
                    bpy.data.curves.remove(temp)
        else:
            points = sp.bezier_points
            K.restore_types(points, [('FREE', 'FREE')] * len(points))
            K.put(points, paths[si])
            K.restore_types(points, types[si])
    if keyed:
        K.add_key(obj, ctx.scene.frame_current, paths[K.active_index(c)], paths=paths)
    K.save_modes(c, policy)
    refresh(ctx, n)


def commit(ctx, n, obj, data, mode=None, *, split=False):
    c = n.curve
    si, i = K.active_index(c), K.selected(c)
    paths, policy = K.poses(c), K.modes(c)
    paths[si] = data
    if mode:
        policy[si][i] = mode
    commit_paths(ctx, n, obj, paths, {(si, i)}, policy, split=split)


HANDLES = (
    ('S', 'Mirrored', 'HANDLE_ALIGNED'),
    ('L', 'Aligned', 'HANDLE_ALIGNED'),
    ('F', 'Free', 'HANDLE_FREE'),
    ('A', 'Automatic', 'HANDLE_AUTO'),
    ('V', 'Vector', 'HANDLE_VECTOR'),
)


def canvas_target(ctx):
    if not ctx.area or ctx.area.type != 'IMAGE_EDITOR' or _drag:
        return None
    n = binding(ctx.space_data)
    if n and editing(n) and not sketching(n) and not n.mute:
        return n


class NODE_OT_mg_handles(bpy.types.Operator):
    bl_idname = 'node.mg_handles'
    bl_label = 'Handle Type'
    bl_options = {'UNDO'}
    mode: EnumProperty(items=[(key, label, '', icon, i)
                              for i, (key, label, icon) in enumerate(HANDLES)], options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, ctx):
        n = canvas_target(ctx)
        return bool(n and K.selection(n.curve))

    def invoke(self, ctx, event):
        if event.type == 'V':
            if not basis(ctx):
                return {'PASS_THROUGH'}
            return self.menu(ctx)
        return self.execute(ctx)

    @staticmethod
    def menu(ctx):
        def draw(menu, context):
            menu.layout.operator_context = 'EXEC_DEFAULT'
            menu.layout.operator_enum('node.mg_handles', 'mode')
        ctx.window_manager.popup_menu(draw, title=tr('Handle Type'))
        return {'CANCELLED'}

    def execute(self, ctx):
        try:
            n, c = target(ctx)
            selected = K.selection(c)
            K.check(selected, tr('Select a point first'))
            paths, policy = K.poses(c), K.modes(c)
            for si, i in selected:
                policy[si][i] = self.mode
                knot = paths[si][i]
                if self.mode in {'L', 'S'}:
                    if knot[0] == knot[1] == knot[2]:
                        path = paths[si]
                        closed = c.splines[si].use_cyclic_u
                        before = path[i-1][1] if i or closed else knot[1]
                        after = path[(i+1) % len(path)][1] if i+1 < len(path) or closed else knot[1]
                        knot[2] = knot[1] + (after - before) / 6
                    align(knot, 2 if knot[2] != knot[1] else 0, self.mode)
            commit_paths(ctx, n, ensure_object(ctx, c), paths, selected, policy)
            return {'FINISHED'}
        except (ValueError, RuntimeError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


class NODE_OT_mg_transform(bpy.types.Operator):
    bl_idname = 'node.mg_transform'
    bl_label = 'Transform Canvas Points'
    bl_options = {'UNDO', 'BLOCKING'}
    operation: EnumProperty(items=[('B', 'Box Select', ''), ('G', 'Move', ''), ('R', 'Rotation', ''), ('S', 'Scale', '')],
                            options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, ctx):
        return canvas_target(ctx) is not None

    def invoke(self, ctx, event):
        state = basis(ctx)
        if not state:
            return {'PASS_THROUGH'}
        self.points = K.selection(state[0].curve)
        if self.operation != 'B' and not self.points:
            return {'PASS_THROUGH'}
        try:
            n, c = target(ctx)
            self.paths = K.poses(c)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.stamp = stamp(ctx, n)
        _, self.center, z = state
        self.scale = z if isinstance(z, Vector) else Vector((z, z))
        if min(self.scale) <= 0:
            return {'PASS_THROUGH'}
        self.start = Vector((event.mouse_region_x, event.mouse_region_y))
        self.origin = None
        if self.operation != 'B':
            self.pivot = sum((self.paths[s][i][1] for s, i in sorted(self.points)), Vector()) / len(self.points)
        elif event.type == 'LEFTMOUSE':
            self.origin = self.start
        _drag.update(area=ctx.area.as_pointer(), paths=self.paths, operation=self.operation)
        ctx.window_manager.modal_handler_add(self)
        redraw(ctx)
        return {'RUNNING_MODAL'}

    def local(self, xy):
        d = xy - self.center
        return Vector((d.x/self.scale.x, d.y/self.scale.y, 0))

    def transformed(self, xy):
        from math import atan2
        from mathutils import Matrix
        a, b = self.local(self.start) - self.pivot, self.local(xy) - self.pivot
        if self.operation == 'G':
            def apply(v):
                return v + (b - a)
        else:
            if self.operation == 'R':
                angle = atan2(b.y, b.x) - atan2(a.y, a.x)
                matrix = Matrix.Rotation(angle, 3, 'Z')
            else:
                factor = b.length / a.length if a.length > 1.e-5 else 1 + (xy.x-self.start.x)/100
                matrix = Matrix.Diagonal((factor, factor, 1.))
            def apply(v):
                return self.pivot + matrix @ (v - self.pivot)
        paths = [list(path) for path in self.paths]
        for si, i in self.points:
            paths[si][i] = [apply(v) for v in self.paths[si][i]]
        return paths

    def cancel(self, ctx):
        _drag.clear()
        if ctx.screen:
            redraw(ctx)

    def modal(self, ctx, event):
        if not _drag or event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}:
            self.cancel(ctx)
            return {'CANCELLED'}
        try:
            n, c = target(ctx)
            K.check(self.stamp == stamp(ctx, n) and source_space(ctx.space_data) and
                    self.points == K.selection(c), tr('Selection or frame changed'))
            xy = Vector((event.mouse_region_x, event.mouse_region_y))
            if self.operation == 'B':
                if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                    self.origin = xy
                if self.origin is None:
                    return {'RUNNING_MODAL'}
                _drag['box'] = self.origin, xy
                if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                    a, b = self.local(self.origin), self.local(xy)
                    hits = {(si, i) for si, path in enumerate(self.paths) for i, (_, p, _) in enumerate(path)
                            if min(a.x,b.x) <= p.x <= max(a.x,b.x) and min(a.y,b.y) <= p.y <= max(a.y,b.y)}
                    if event.ctrl:
                        hits = self.points - hits
                    elif event.shift:
                        hits |= self.points
                    K.select_points(c, hits, K.active_index(c))
                    self.cancel(ctx)
                    return {'FINISHED'}
            elif event.type == 'MOUSEMOVE':
                _drag['paths'] = self.transformed(xy)
            elif event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
                commit_paths(ctx, n, ensure_object(ctx, c), _drag['paths'], self.points, K.modes(c))
                self.cancel(ctx)
                return {'FINISHED'}
            ctx.area.tag_redraw()
            return {'RUNNING_MODAL'}
        except (ValueError, RuntimeError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            self.cancel(ctx)
            return {'CANCELLED'}


class NODE_OT_mg_action(bpy.types.Operator):
    """Edit points, paths or shape keys on the native curve"""
    bl_idname = 'node.mg_action'
    bl_label = 'Motion Curve Tools'
    bl_options = {'UNDO'}
    action: EnumProperty(items=[(a,b,'') for a,b in (
        ('PREV_PATH','Previous Spline'),('NEXT_PATH','Next Spline'),('REMOVE_PATH','Delete Selected Spline'),
        ('APPEND','New Spline'),('CLEAR','Deselect Points'),('CANVAS','Separate Canvas'),('SKETCH','Draw New Path'),('FINISH','Finish Path'),('ABORT','Discard Draft'),
        ('POP','Undo Last Point'),('DETACH','Exit Canvas Editing'),('BEFORE','Previous Shape Key'),('AFTER','Next Shape Key'),('PEN','Pen Tools'),('KEY','Key Current Shape'),('DELETE','Delete Point'),
        ('SMOOTH','Smooth'),('CORNER','Corner'),('CLOSE','Toggle Cyclic'),
        ('PREV','Previous Point'),('NEXT','Next Point'),('FOCUS','Select Curve Object'))])

    @classmethod
    def poll(cls,ctx):
        return binding(ctx.space_data) is not None

    def invoke(self,ctx,event):
        if self.action == 'REMOVE_PATH':
            self.stamp = stamp(ctx, binding(ctx.space_data))
            return ctx.window_manager.invoke_confirm(self, event, title=tr('Delete this spline on all frames?'))
        if event.type == 'DEL' and ctx.area.type == 'NODE_EDITOR':
            # Preserve Blender's normal node deletion unless the pen picked a point here.
            n = binding(ctx.space_data)
            if not n or (not sketching(n) and _picked.get(ctx.window.as_pointer()) != point_target(ctx, n)):
                return {'PASS_THROUGH'}
        if event.type in {'K','DEL','BACK_SPACE','ESC','RET','NUMPAD_ENTER'} and not basis(ctx):
            return {'PASS_THROUGH'}
        if event.type in {'ESC','BACK_SPACE','RET','NUMPAD_ENTER'} and not sketching(binding(ctx.space_data)):
            return {'PASS_THROUGH'}
        return self.execute(ctx)

    def execute(self,ctx):
        try:
            n,c = target(ctx)
            op = self.action
            if op == 'DETACH':
                _canvases.pop(ctx.space_data.as_pointer(), None)
                if sketching(n):
                    _draft.clear()
                redraw(ctx)
                return {'FINISHED'}
            if op == 'CLEAR' and not sketching(n):
                K.mark(c, -1)
                redraw(ctx)
                return {'FINISHED'}
            if op in {'CANVAS','SKETCH','APPEND'}:
                if sketching(n) and op != 'CANVAS':
                    self.report({'INFO'}, tr('Finish the draft or press Esc to cancel'))
                    return {'CANCELLED'}
                if _draft and op != 'CANVAS':
                    self.report({'WARNING'}, tr("Finish or cancel the other node's draft"))
                    return {'CANCELLED'}
                if ctx.area.type == 'NODE_EDITOR':
                    create(n.id_data, ctx.scene, 'path', target=n, preview=True,
                           vector=bool(active_vector(n.id_data)))
                    attach(ctx)
                n['mg_pen'], n.show_curve_gizmo = True, False
                if op != 'CANVAS':
                    start_draft(n, op == 'APPEND')
                elif not sketching(n):
                    ensure_object(ctx, c)
                redraw(ctx)
                return {'FINISHED'}
            if sketching(n):
                if op in {'CLOSE','FINISH'}:
                    finish(ctx,n,op=='CLOSE')
                elif op in {'POP','DELETE'}:
                    if _draft['history']:
                        i, handles = _draft['history'].pop()
                        points = _draft['points']
                        points.pop(i)
                        if handles:
                            points[i-1][2], points[i][0] = handles
                elif op == 'ABORT':
                    _draft.clear()
                else:
                    self.report({'INFO'}, tr('Finish the path or press Esc to discard it'))
                    return {'CANCELLED'}
                redraw(ctx)
                return {'FINISHED'}
            if op in {'FINISH','POP','ABORT'}:
                return {'PASS_THROUGH'}
            if op in {'BEFORE','AFTER'}:
                f = ctx.scene.frame_current
                frames = [j for j in K.frame_keys(c) if (j<f if op=='BEFORE' else j>f)]
                K.check(frames,tr('No further shape keys in this direction'))
                ctx.scene.frame_set(max(frames) if op=='BEFORE' else min(frames))
                return {'FINISHED'}
            if op == 'PEN':
                n['mg_pen'] = not editing(n)
                n.show_curve_gizmo = not n['mg_pen'] and not c.shape_keys and len(c.splines) == 1
                if n['mg_pen']:
                    ensure_object(ctx,c)
                    space = source_space(ctx.space_data)
                    space.show_gizmo = space.show_gizmo_active_node = True
                redraw(ctx)
                return {'FINISHED'}
            obj = ensure_object(ctx,c)
            if op == 'FOCUS':
                return {'FINISHED'}
            s = c.splines[K.active_index(c)]
            data = K.pose(c)
            i = K.selected(c)
            if op == 'REMOVE_PATH':
                K.check(getattr(self, 'stamp', None) == stamp(ctx,n), tr('Spline changed. Confirm again'))
                K.resize(ctx, obj, 0, None, True, remove=True)
            elif op in {'PREV_PATH','NEXT_PATH'}:
                step = 1 if op == 'NEXT_PATH' else -1
                K.mark(c, 0, (K.active_index(c)+step) % len(c.splines))
            elif op == 'KEY':
                K.add_key(obj,ctx.scene.frame_current,data)
                n['mg_pen'],n.show_curve_gizmo = True,False
            elif op == 'CLOSE':
                K.check(s.use_cyclic_u or len(data)>2,tr('Use at least three points to close a path'))
                s.use_cyclic_u = not s.use_cyclic_u
            elif op in {'PREV','NEXT'}:
                K.mark(c, ((i+1 if op=='NEXT' else i-1) if i>=0 else 0)%len(data))
            else:
                K.check(i>=0,tr('Select a point first'))
                if op=='DELETE':
                    K.resize(ctx,obj,i,lambda d:d.pop(i),True)
                else:
                    p = data[i][1]
                    d = Vector((0.,0.,0.))
                    if op=='SMOOTH':
                        a = data[i-1][1] if i or s.use_cyclic_u else p
                        b = data[(i+1)%len(data)][1] if i+1<len(data) or s.use_cyclic_u else p
                        d = (b-a)/6
                    data[i] = [p-d,p,p+d]
                    commit(ctx,n,obj,data,"S")
            refresh(ctx,n)
            return {'FINISHED'}
        except (ValueError, RuntimeError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}


class NODE_OT_mg_pen(bpy.types.Operator):
    bl_idname = 'node.mg_pen'
    bl_label = 'Edit Motion Points'
    bl_options = {'UNDO','BLOCKING'}
    add: BoolProperty(options={'SKIP_SAVE'})

    def invoke(self,ctx,event):
        state = basis(ctx)
        if not state or _drag:
            return {'PASS_THROUGH'}
        n,center,z = state
        try:
            n,c = target(ctx)
            paths = K.poses(c)
        except (ValueError,RuntimeError) as e:
            if ctx.area.type == 'IMAGE_EDITOR':
                self.report({'WARNING'}, str(e))
                return {'CANCELLED'}
            return {'PASS_THROUGH'}
        self.start = Vector((event.mouse_region_x,event.mouse_region_y))
        self.scale = z if isinstance(z, Vector) else Vector((z,z))
        if min(self.scale) <= 0:
            return {'PASS_THROUGH'}
        pos = self.local(self.start-center)
        radius = 11 * ctx.preferences.system.ui_scale
        self.insertion = None
        self.si = K.active_index(c)
        self.drawing = sketching(n)
        self.new_draft = False
        self.tangent = False
        self.close = False
        if not self.drawing:
            active = K.selected(c)
            distance, _, si, i, part = min(
                (self.distance(p[j],pos), int(j!=1), si,i,j)
                for si,path in enumerate(paths) for i,p in enumerate(path)
                for j in ((1,0,2) if si==self.si and i==active else (1,))
                if j==1 or self.distance(p[j],p[1])>4)
            if distance <= radius:
                if event.shift and ctx.area.type == 'IMAGE_EDITOR' and part == 1:
                    K.select_points(c, K.selection(c) ^ {(si, i)}, si)
                    redraw(ctx)
                    return {'FINISHED'}
                self.si = si
                data = paths[si]
                self.tangent = self.add and part == 1
                self.add = False
            elif self.add:
                hit = insertion(c, paths, pos, self.scale, radius)
                if hit:
                    self.si, self.insertion = hit
                    data = paths[self.si]
                    K.insert(data, *self.insertion)
                    i, part = self.insertion[0]+1, 2
                elif not _draft:
                    start_draft(n, True)
                    self.new_draft = self.drawing = True
                else:
                    self.report({'WARNING'}, tr('Finish the other path first'))
                    return {'CANCELLED'}
            elif ctx.area.type == 'IMAGE_EDITOR':
                # The box operator owns its own modal handler and undo step.
                # This dispatcher must not leave a second operator running.
                bpy.ops.node.mg_transform('INVOKE_DEFAULT', operation='B')
                return {'CANCELLED'}
            else:
                if active >= 0:
                    K.mark(c,-1)
                    _picked.pop(ctx.window.as_pointer(), None)
                    redraw(ctx)
                return {'FINISHED'} if ctx.area.type == 'IMAGE_EDITOR' and active >= 0 else {'PASS_THROUGH'}
        if self.drawing:
            self.restore_handles = None
            data = list(_draft['points'])
            if len(data) >= 3 and self.distance(data[0][1],pos) <= radius:
                self.close = True
                i,part = 0,1
            else:
                if data and self.distance(data[-1][1],pos) < 3:
                    return {'CANCELLED'}
                i,part = len(data),2
                if self.add and len(data) >= 2:
                    hit = locate(data,False,pos,radius/min(self.scale))
                    if hit:
                        seg,t,_ = hit
                        # Split private copies. Esc during the drag must leave both tangents intact.
                        i = seg+1
                        self.restore_handles = (data[seg][2], data[i][0])
                        data[seg], data[i] = list(data[seg]), list(data[i])
                        K.split(data,seg,t)
                if self.restore_handles is None:
                    data.append([pos.copy() for _ in range(3)])
        self.saved = data
        self.index,self.part = i,part
        self.stamp = stamp(ctx,n)
        _drag.update(area=ctx.area.as_pointer(),data=data,index=i,si=self.si)
        ctx.window_manager.modal_handler_add(self)
        ctx.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def local(self, delta):
        return Vector((delta.x/self.scale.x, delta.y/self.scale.y, 0))

    def distance(self, a, b):
        d = a-b
        return Vector((d.x*self.scale.x, d.y*self.scale.y)).length

    def cancel(self,ctx):
        if self.new_draft and not _draft.get('points'):
            _draft.clear()
        _drag.clear()
        if ctx.area:
            ctx.area.tag_redraw()

    def modal(self,ctx,event):
        if event.type in {'LEFT_ALT','RIGHT_ALT'}:
            return {'PASS_THROUGH'}
        if not _drag or event.type in {'RIGHTMOUSE','ESC','WINDOW_DEACTIVATE'}:
            self.cancel(ctx)
            return {'CANCELLED'}
        if event.type!='MOUSEMOVE' and not (event.type=='LEFTMOUSE' and event.value=='RELEASE'):
            return {'RUNNING_MODAL'}
        try:
            n,c = target(ctx)
            K.check(self.stamp == stamp(ctx,n),
                    tr('Target or current frame changed'))
            delta = Vector((event.mouse_region_x,event.mouse_region_y))-self.start
            moved = delta.length>2
            d = self.local(delta)
            i,j = self.index,self.part
            data = list(self.saved)
            p = data[i] = [v.copy() for v in data[i]]
            mode = None
            if moved and not self.close:
                if self.add or self.drawing or self.tangent:
                    if self.insertion and self.insertion[0] == -1:
                        d = -d
                    p[0],p[2] = p[1]-d,p[1]+d
                    mode = 'S'
                elif j==1:
                    data[i] = [v+d for v in p]
                else:
                    p[j] += d
                    mode = K.modes(c)[self.si][i]
                    # Alt releases the pair for this drag. A subsequent ordinary
                    # drag mirrors again unless Free was chosen in the menu.
                    mode = mode if mode in {'F', 'L'} else 'S'
                    if not event.alt:
                        align(p, j, mode)
            if event.type=='MOUSEMOVE':
                _drag['data'] = data
                ctx.area.tag_redraw()
                return {'RUNNING_MODAL'}
            if self.drawing:
                K.check(sketching(n), tr('Draft cancelled'))
                if self.close:
                    finish(ctx, n, True)
                else:
                    _draft['points'] = data
                    _draft['history'].append((i, self.restore_handles))
                self.cancel(ctx)
                redraw(ctx)
                # Draft anchors are transient. Only closing/finishing edits the .blend.
                return {'FINISHED'} if self.close else {'CANCELLED'}
            obj = ensure_object(ctx,c)
            if self.add:
                K.resize(ctx, obj, self.insertion[0], lambda points: K.insert(points,*self.insertion),
                         False, si=self.si, t=self.insertion[1])
            K.mark(c,i,self.si)
            if moved or self.tangent:
                if self.tangent and not moved:
                    data[i] = [p[1].copy() for _ in range(3)]
                    mode = 'S'
                split = event.alt and j != 1 and not self.add and not self.tangent
                commit(ctx, n, obj, data, mode, split=split)
            _picked[ctx.window.as_pointer()] = point_target(ctx, n)
            refresh(ctx,n)
            self.cancel(ctx)
            return {'FINISHED'}
        except (ValueError,RuntimeError,ReferenceError) as e:
            self.report({'WARNING'},str(e))
            self.cancel(ctx)
            return {'CANCELLED'}


class NODE_OT_mg_radius(bpy.types.Operator):
    """Adjust point radius. A value of 1 uses the node stroke width"""
    bl_idname = 'node.mg_radius'
    bl_label = 'Point Radius'
    bl_options = {'UNDO', 'BLOCKING'}
    value: FloatProperty(name='Radius', min=0.0, soft_max=5, default=1, precision=3, options={'SKIP_SAVE'})

    def invoke(self, ctx, event):
        n = binding(ctx.space_data)
        if not n or _drag or sketching(n) or K.selected(n.curve) < 0:
            return {'PASS_THROUGH'}
        if event.type == 'S' and not basis(ctx):
            return {'PASS_THROUGH'}
        try:
            n,c = target(ctx)
            self.index = K.selected(c)
            self.stamp = stamp(ctx,n)
            self.value = K.radius(c, self.index)
            if event.type != 'S':
                return ctx.window_manager.invoke_props_dialog(self, width=240)
            self.last_x = event.mouse_x
            _drag.update(area=ctx.area.as_pointer(), radius=self.value, index=self.index,
                         si=K.active_index(c), data=K.pose(c))
            ctx.window_manager.modal_handler_add(self)
            redraw(ctx)
            return {'RUNNING_MODAL'}
        except (RuntimeError, ValueError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}

    def cancel(self, ctx):
        if 'radius' in _drag:
            _drag.clear()
        if ctx.screen:
            redraw(ctx)

    def modal(self, ctx, event):
        if event.type in {'LEFT_ALT','RIGHT_ALT'}:
            return {'PASS_THROUGH'}
        if 'radius' not in _drag or event.type in {'ESC','RIGHTMOUSE','WINDOW_DEACTIVATE'}:
            self.cancel(ctx)
            return {'CANCELLED'}
        if event.type == 'MOUSEMOVE':
            dx = (event.mouse_x-self.last_x)/ctx.preferences.system.ui_scale
            self.last_x = event.mouse_x
            self.value = max(0, self.value + dx*(.001 if event.shift else .01))
            _drag['radius'] = self.value
            redraw(ctx)
        elif event.type in {'LEFTMOUSE','RET','NUMPAD_ENTER'} and event.value == 'PRESS':
            return self.execute(ctx)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        try:
            n,c = target(ctx)
            i = K.selected(c)
            K.check(i >= 0 and not sketching(n) and getattr(self,'stamp',stamp(ctx,n)) == stamp(ctx,n)
                    and getattr(self,'index',i) == i, tr('Selection or frame changed'))
            obj = ensure_object(ctx,c)
            if c.shape_keys or ctx.scene.tool_settings.use_keyframe_insert_auto:
                K.add_key(obj, ctx.scene.frame_current, K.pose(c), (i,self.value))
            else:
                c.splines[K.active_index(c)].bezier_points[i].radius = self.value
            refresh(ctx,n)
            return {'FINISHED'}
        except (ValueError,RuntimeError,ReferenceError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}
        finally:
            self.cancel(ctx)


def draw():
    ctx = bpy.context
    state = basis(ctx)
    if not state:
        return
    n,center,z = state
    c = n.curve
    try:
        paths = K.poses(c)
        si = K.active_index(c)
        overlay = _drag if _drag.get('area') == ctx.area.as_pointer() else {}
        if 'paths' in overlay:
            paths = overlay['paths']
            data, idx = paths[si], K.selected(c)
        elif overlay:
            si = _drag['si']
            data,idx = _drag['data'],_drag['index']
        elif sketching(n):
            data = _draft['points']
            idx = _draft['history'][-1][0] if data else -1
        else:
            data,idx = paths[si],K.selected(c)
    except (ValueError,RuntimeError,ReferenceError):
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    def plot(kind,coords,color):
        if not coords:
            return
        batch = batch_for_shader(shader,kind,{'pos':coords})
        shader.bind()
        shader.uniform_float('color',color)
        batch.draw(shader)
    def project(p):
        if isinstance(z,Vector):
            return Vector((center.x+p.x*z.x, center.y+p.y*z.y,0))
        return (center+p.xy*z).to_3d()
    def squares(centers,width,color):
        coords = []
        for x,y,_ in centers:
            a = width*scale*.5
            coords.extend(((x-a,y-a,0),(x+a,y-a,0),(x+a,y+a,0),
                           (x-a,y-a,0),(x+a,y+a,0),(x-a,y+a,0)))
        plot('TRIS',coords,color)
    def polyline(knots, closed):
        line = []
        for i in range(len(knots) if closed else len(knots)-1):
            a,b = knots[i],knots[(i+1)%len(knots)]
            line.extend(project(p) for p in interpolate_bezier(a[1],a[2],b[0],b[1],25))
        return line
    line = polyline(data, not sketching(n) and c.splines[si].use_cyclic_u)
    dark,ice,gold = (.01,.026,.05,1),(.11,.88,1,1),(1,.46,.05,1)
    scale = ctx.preferences.system.ui_scale
    previous_width = gpu.state.line_width_get()
    try:
        if ctx.area.type == 'IMAGE_EDITOR':
            if sketching(n) and _draft.get('blank') and isinstance(z, Vector):
                viewers = [v for v in n.id_data.nodes if v.bl_idname == 'CompositorNodeViewer']
                if (len(viewers) == 1 and viewers[0].inputs[0].is_linked and
                        viewers[0].inputs[0].links[0].from_node == n):
                    w,h = ctx.space_data.image.size
                    a,b = center.x-z.x*w/2,center.y-z.y*h/2
                    x,y = center.x+z.x*w/2,center.y+z.y*h/2
                    plot('TRIS',[(a,b,0),(x,b,0),(x,y,0),(a,b,0),(x,y,0),(a,y,0)],(.25,.25,.25,1))
                    plot('LINE_STRIP',[(a,b,0),(x,b,0),(x,y,0),(a,y,0),(a,b,0)],(.48,.48,.48,1))
        alt = ctx.window.as_pointer() in _alt_windows
        radius = _drag.get('radius') if _drag.get('area') == ctx.area.as_pointer() else None
        if ctx.area.type == 'IMAGE_EDITOR' or alt or radius is not None:
            import blf
            if overlay.get('operation') == 'B':
                lines = [tr('Drag a box · Shift add · Ctrl subtract · Esc cancel')]
            elif overlay.get('operation'):
                lines = [tr('Click or Enter to confirm · Esc or RMB to cancel')]
            elif radius is not None:
                lines = [tr('Radius %.3f × stroke width') % radius, tr('Move horizontally · Shift fine · Click confirm · Esc cancel')]
            elif sketching(n):
                lines = ([tr('Alt click to add · Click a segment to split · Drag handles'), tr('Click first to close · Enter finish · Esc cancel')] if alt else
                         [tr('Click to place · Drag handles · Click first to close'), tr('Enter finish · Backspace undo point · Esc cancel')])
            elif alt:
                lines = [tr('Alt click to extend selection') if idx >= 0 else tr('Alt click for new spline'),
                         tr('Click segment to split · Drag handles · Alt S radius')]
            else:
                lines = [tr('B box select · Shift add · V handles'), tr('G move · R rotate · S scale · Alt S radius · K key')]
            blf.size(0,round(13*scale))
            blf.enable(0,blf.SHADOW)
            try:
                blf.shadow(0,5,0,0,0,1)
                for i, msg in enumerate(reversed(lines)):
                    if blf.dimensions(0,msg)[0] > ctx.region.width-32*scale:
                        msg = msg.split(' · ')[0]
                    blf.position(0,16*scale,(20+i*19)*scale,0)
                    blf.color(0,1,.8 if alt else 1,.35 if alt else 1,1)
                    blf.draw(0,msg)
            finally:
                blf.disable(0,blf.SHADOW)
        if not sketching(n) or _draft.get('append'):
            for j, path in enumerate(paths):
                if not sketching(n) and j == si:
                    continue
                other = polyline(path, c.splines[j].use_cyclic_u)
                gpu.state.line_width_set(3*scale)
                plot('LINE_STRIP',other,dark)
                gpu.state.line_width_set(1.5*scale)
                plot('LINE_STRIP',other,(.47,.72,.8,1))
                anchors = [project(p[1]) for p in path]
                squares(anchors,9,dark)
                squares(anchors,6,(.72,.85,.9,1))
        gpu.state.line_width_set(3*scale)
        plot('LINE_STRIP',line,dark)
        gpu.state.line_width_set(1.5*scale)
        plot('LINE_STRIP',line,ice)
        if idx>=0:
            p = [project(v) for v in data[idx]]
            plot('LINE_STRIP',p,gold)
            squares([p[0],p[2]],10,dark)
            squares([p[0],p[2]],7,gold)
        points = [project(p[1]) for p in data]
        squares(points,11,dark)
        squares(points,7,(1,1,1,1))
        if points and sketching(n):
            squares([points[0]],12,(.19,1,.48,1))
        if idx>=0:
            if radius is not None:
                import math
                width = n.inputs[9 if active_vector(n.id_data) else 3].default_value
                if active_vector(n.id_data) and not width and not c.splines[si].use_cyclic_u:
                    width = 6
                r = radius*width*.5
                ring = [project(data[idx][1] + Vector((r*math.cos(j*math.pi/32), r*math.sin(j*math.pi/32),0)))
                        for j in range(65)]
                plot('LINE_STRIP',ring,gold)
            squares([points[idx]],13,dark)
            squares([points[idx]],10,gold)
        if not sketching(n) and (not overlay or 'paths' in overlay):
            selected = [project(paths[k][i][1]) for k, i in K.selection(c)]
            squares(selected, 10, gold)
        if 'box' in overlay:
            (x, y), (u, v) = overlay['box']
            frame = [(x,y,0), (x,v,0), (u,v,0), (u,y,0), (x,y,0)]
            gpu.state.line_width_set(3 * scale)
            plot('LINE_STRIP', frame, dark)
            gpu.state.line_width_set(scale)
            plot('LINE_STRIP', frame, ice)
    finally:
        gpu.state.line_width_set(previous_width)


def panel(layout,ctx,n):
    c = n.curve
    s = c.splines[K.active_index(c)]
    i = K.selected(c)
    box = layout.box()
    def button(row,mode,label,icon='NONE',down=False):
        row.operator('node.mg_action',text=label,icon=icon,depress=down).action=mode
    image = ctx.area.type == 'IMAGE_EDITOR'
    if sketching(n):
        box.label(text=tr('Pen Draft · %d points') % len(_draft['points']),icon='GREASEPENCIL')
        box.label(text='Drag handles, click first to close')
        row = box.row(align=True)
        button(row,'POP','Undo Point','BACK')
        button(row,'ABORT','Cancel','X')
        row = box.row(align=True)
        button(row,'FINISH','Finish Open Path','CHECKMARK')
        button(row,'CLOSE','Close')
        return
    row = box.row(align=True)
    button(row,'APPEND','New Spline','ADD')
    button(row,'SKETCH','Draw New Path','GREASEPENCIL')
    row = box.row(align=True)
    button(row,'PEN','Pen','GREASEPENCIL',editing(n))
    button(row,'FOCUS','Select Object','RESTRICT_SELECT_OFF')
    if editing(n):
        box.label(text=tr('Alt click to add · Alt drag for handles'))
        box.label(text=tr('Click select · Delete point · K key'))
    if image:
        if editing(n):
            box.label(text=tr('B box · G move · R rotate · S scale'))
            if i >= 0:
                selected = K.selection(c)
                policy = K.modes(c)
                kinds = {policy[k][j] for k, j in selected}
                current = dict((key, tr(name)) for key, name, icon in HANDLES)
                labels = {current.get(mode, current['S']) for mode in kinds}
                label = next(iter(labels)) if len(labels) == 1 else tr('Mixed')
                box.label(text=tr('Selected points · %d') % len(selected))
                box.operator_menu_enum('node.mg_handles', 'mode', text=tr('Handles · %s    V') % label)
        button(box,'DETACH','Exit Pen Canvas','X')
    if len(c.splines) > 1:
        row = box.row(align=True)
        button(row,'PREV_PATH','','TRIA_LEFT')
        row.label(text=tr('Spline %d / %d') % (K.active_index(c)+1, len(c.splines)))
        button(row,'NEXT_PATH','','TRIA_RIGHT')
        row.operator_context = 'INVOKE_DEFAULT'
        button(row,'REMOVE_PATH','','TRASH')
    if i >= 0:
        button(box,'CLEAR','Deselect Points','X')
        try:
            value = _drag.get('radius') if _drag.get('si') == K.active_index(c) else None
            if value is None:
                value = K.radius(c, i)
            radius_row = box.row()
            radius_row.operator_context = 'INVOKE_DEFAULT'
            radius_row.operator('node.mg_radius', text=tr('Radius %.3f    Alt + S') % value, icon='DRIVER_DISTANCE')
        except ValueError:
            pass
    row = box.row(align=True)
    button(row,'PREV','','TRIA_LEFT')
    row.label(text=(tr('Point %d / %d')%(i+1,len(s.bezier_points))) if i>=0 else 'Select a Point')
    button(row,'NEXT','','TRIA_RIGHT')
    row = box.row(align=True)
    row.enabled = i>=0
    button(row,'CORNER','Corner')
    button(row,'SMOOTH','Smooth')
    delete = box.row()
    delete.enabled = i>=0 and len(s.bezier_points) > (3 if s.use_cyclic_u else 2)
    button(delete,'DELETE','Delete Point','X')
    button(box,'CLOSE','Open Path' if s.use_cyclic_u else 'Close Path','CURVE_BEZCURVE')
    box.separator()
    if not K.supported():
        box.label(text='Update QCycles for curve shape keys',icon='INFO')
        return
    try:
        keys = K.frame_keys(c)
    except ValueError as e:
        box.label(text=str(e),icon='INFO')
        return
    f = ctx.scene.frame_current
    button(box,'KEY',tr('Frame %d · %s Shape Key')%(f,tr('Update') if f in keys else tr('Create')),
           'KEYFRAME_HLT' if f in keys else 'KEYFRAME')
    if keys:
        box.label(text=tr('%d keyed frames · Drag to key')%len(keys))
        box.label(text='Point edits affect all shape keys',icon='INFO')
        row = box.row(align=True)
        button(row,'BEFORE','Previous Shape','PREV_KEYFRAME')
        button(row,'AFTER','Next Shape','NEXT_KEYFRAME')


class IMAGE_PT_mg_pen(bpy.types.Panel):
    bl_space_type = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_label = 'Pen Tools'
    bl_category = 'Motion Graphics'

    @classmethod
    def poll(cls, ctx):
        return binding(ctx.space_data) is not None

    def draw(self, ctx):
        panel(self.layout, ctx, binding(ctx.space_data))


@bpy.app.handlers.persistent
def clear_state(*_):
    _draft.clear()
    _drag.clear()
    _seen.clear()
    _picked.clear()
    _alt_windows.clear()


@bpy.app.handlers.persistent
def reset_file(*_):
    clear_state()
    _canvases.clear()


def register():
    if bpy.app.background:
        return
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        for name,space in [('Node Editor','NODE_EDITOR'),('Image Generic','IMAGE_EDITOR'),('Image Editor Tool: Sample','IMAGE_EDITOR')]:
            km = kc.keymaps.new(name=name,space_type=space,tool=name.startswith('Image Editor Tool'))
            shortcuts = [('K','KEY'), ('RET','FINISH'), ('NUMPAD_ENTER','FINISH'),
                         ('ESC','ABORT'), ('BACK_SPACE','POP')]
            shortcuts.append(('DEL','DELETE'))
            for key in ('LEFT_ALT', 'RIGHT_ALT'):
                item = km.keymap_items.new('node.mg_hint', key, 'PRESS', any=True, head=True)
                _maps.append((km, item))
            for key,action in shortcuts:
                item = km.keymap_items.new('node.mg_action',key,'PRESS',head=True)
                item.properties.action = action
                _maps.append((km,item))
            item = km.keymap_items.new('node.mg_radius','S','PRESS',alt=True,head=True)
            _maps.append((km,item))
            if space == 'IMAGE_EDITOR':
                _maps.append((km, km.keymap_items.new('node.mg_handles', 'V', 'PRESS', head=True)))
                for key in 'BGRS':
                    item = km.keymap_items.new('node.mg_transform', key, 'PRESS', head=True)
                    item.properties.operation = key
                    _maps.append((km, item))
                _maps.append((km, km.keymap_items.new('node.mg_pen', 'LEFTMOUSE', 'PRESS',
                                                      shift=True, head=True)))
            for alt in (True,False):
                item = km.keymap_items.new('node.mg_pen','LEFTMOUSE','PRESS',alt=alt,head=True)
                item.properties.add = alt
                _maps.append((km,item))
    for cls in (bpy.types.SpaceNodeEditor, bpy.types.SpaceImageEditor):
        _draw.append((cls,cls.draw_handler_add(draw,(), 'WINDOW','POST_PIXEL')))
    bpy.app.handlers.load_pre.append(reset_file)
    bpy.app.handlers.undo_pre.append(clear_state)
    bpy.app.handlers.redo_pre.append(clear_state)
    bpy.app.timers.register(sync,persistent=True)


def unregister():
    if bpy.app.timers.is_registered(sync):
        bpy.app.timers.unregister(sync)
    for cls, handle in _draw:
        cls.draw_handler_remove(handle,'WINDOW')
    _draw.clear()
    for handlers, fn in ((bpy.app.handlers.load_pre, reset_file), (bpy.app.handlers.undo_pre, clear_state),
                         (bpy.app.handlers.redo_pre, clear_state)):
        if fn in handlers:
            handlers.remove(fn)
    for km,item in _maps:
        km.keymap_items.remove(item)
    _maps.clear()
    reset_file()
