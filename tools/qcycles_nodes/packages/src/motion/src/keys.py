# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation lives entirely on the native Key ID. The overlay never drives rendering."""
import bpy
from .i18n import tr

PREFIX = "MG · "
TAG = "motion_frames_v1"
FIELDS = ('handle_left', 'co', 'handle_right')


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def supported():
    return 'curve_shape_keys_v1' in bpy.qcycles_nodes.FEATURES


def frame_keys(c):
    keys = c.shape_keys
    if not keys:
        return {}
    check(supported(), tr('This host cannot evaluate compositor shape keys'))
    check(keys.get(TAG) == 1 and keys.use_relative and keys.is_editable, tr('Use the native curve tools for external shape keys'))
    total = sum(len(s.bezier_points) for s in c.splines)
    check(len(keys.reference_key.data) == total, tr('Basis does not match the curve'))
    result = {}
    for k in list(keys.key_blocks)[1:]:
        check(k.name.startswith(PREFIX) and k.relative_key == keys.reference_key and not k.mute,
              tr('Shape key settings changed outside the pen'))
        f = int(k.name[len(PREFIX):])
        check(f not in result and len(k.data) == total, tr('Shape keys do not match the curve'))
        result[f] = k
    return result


def validate(c):
    blocks = frame_keys(c)
    if not blocks:
        return
    ad = c.shape_keys.animation_data
    reason = tr('External shape key animation was preserved')
    check(ad and not ad.drivers and not ad.nla_tracks and ad.action and ad.action.users == 1 and
          ad.action.is_editable and len(ad.action.layers)==1 and len(ad.action.layers[0].strips)==1,reason)
    bag = ad.action.layers[0].strips[0].channelbag(ad.action_slot) if ad.action_slot else None
    check(bag is not None,reason)
    curves = {fc.data_path:fc for fc in bag.fcurves}
    fs = sorted(blocks)
    for i,f in enumerate(fs):
        fc = curves.get(blocks[f].path_from_id('value'))
        expected = fs[max(0,i-1):i+2]
        check(fc and not fc.mute and not fc.lock and not fc.modifiers and
              len(fc.keyframe_points)==len(expected) and
              all(pt.interpolation=='LINEAR' and pt.co.x==t and pt.co.y==float(f==t)
                  for pt,t in zip(fc.keyframe_points,expected)),reason)


def read(points):
    return [[getattr(p, attr).copy() for attr in FIELDS] for p in points]


def active_index(c):
    active = c.splines.active
    return next((i for i,s in enumerate(c.splines) if s == active), 0)


def span(c, si=None):
    if si is None:
        si = active_index(c)
    start = sum(len(c.splines[j].bezier_points) for j in range(si))
    return slice(start, start + len(c.splines[si].bezier_points))


def all_points(c):
    return [p for s in c.splines for p in s.bezier_points]


def mixed(c):
    """One native KeyBlock spans all splines in Curve order."""
    if not c.shape_keys:
        pts = all_points(c)
        return read(pts), [(p.radius, p.tilt) for p in pts]
    blocks = frame_keys(c)
    basis = c.shape_keys.reference_key.data
    base = read(basis)
    result = [[v.copy() for v in p] for p in base]
    meta = [[p.radius, p.tilt] for p in basis]
    for k in blocks.values():
        if k.value:
            for i, (p, b, d) in enumerate(zip(result, base, k.data)):
                for j, attr in enumerate(FIELDS):
                    p[j] += (getattr(d, attr)-b[j])*k.value
                meta[i][0] += (d.radius-basis[i].radius)*k.value
                meta[i][1] += (d.tilt-basis[i].tilt)*k.value
    return result, meta


def poses(c):
    data = mixed(c)[0]
    result = []
    start = 0
    for s in c.splines:
        end = start + len(s.bezier_points)
        result.append(data[start:end])
        start = end
    return result


def pose(c, si=None):
    return mixed(c)[0][span(c, si)]


def radius(c, i):
    j = span(c).start + i
    if not c.shape_keys:
        return c.splines[active_index(c)].bezier_points[i].radius
    blocks = frame_keys(c)
    base = c.shape_keys.reference_key.data[j].radius
    return base + sum((k.data[j].radius-base)*k.value for k in blocks.values() if k.value)


def put(points, data):
    check(len(points) == len(data), tr('Point count mismatch'))
    for p, xyz in zip(points, data):
        p.co = xyz[1]
        p.handle_left, p.handle_right = xyz[0], xyz[2]


# Handle policy belongs to a knot, like the native type. KeyBlocks store
# coordinates only. A blank entry retains the original native handle types.
MODES = {'S': 'ALIGNED', 'L': 'ALIGNED', 'F': 'FREE', 'A': 'AUTO', 'V': 'VECTOR'}
POLICY = "mg_handle_modes"


def modes(c):
    counts = [len(s.bezier_points) for s in c.splines]
    saved = c.get(POLICY)
    if isinstance(saved, str):
        rows = saved.split('|')
        if list(map(len, rows)) == counts and all(x in 'SLFAV-' for row in rows for x in row):
            return [list(row) for row in rows]
    return [['-'] * count for count in counts]


def save_modes(c, rows):
    c[POLICY] = '|'.join(''.join(row) for row in rows)


def native_types(c):
    return [[(p.handle_left_type, p.handle_right_type) for p in s.bezier_points] for s in c.splines]


def restore_types(points, types):
    for p, (left, right) in zip(points, types):
        if p.handle_left_type != left:
            p.handle_left_type = left
        if p.handle_right_type != right:
            p.handle_right_type = right


def freeze(c):
    pts = all_points(c)
    data = read(pts)
    for p in pts:
        p.handle_left_type = p.handle_right_type = 'FREE'
    put(pts, data)


def publish(c, tree):
    if c.shape_keys:
        c.shape_keys.update_tag()
    c.update_tag()
    tree.update_tag()


def add_key(obj, frame, data, radius_edit=None, *, paths=None):
    check(supported(), tr('Use QCycles with compositor shape key support'))
    c = obj.data
    blocks = frame_keys(c)
    coords, meta = mixed(c)
    region = span(c)
    check(len(data) == region.stop-region.start, tr('Point count mismatch'))
    if paths is None:
        coords[region] = data
    else:
        check([len(path) for path in paths] == [len(s.bezier_points) for s in c.splines], tr('Point count mismatch'))
        coords = [xyz for path in paths for xyz in path]
    if radius_edit is not None:
        i, value = radius_edit
        j = region.start + i
        meta[j] = (value, meta[j][1])
    if frame not in blocks:
        if not c.shape_keys:
            # Freeze evaluated tangents before creating the Basis. Keep the
            # explicit policy for subsequent canvas edits of individual keys.
            freeze(c)
            obj.shape_key_add(name='Basis', from_mix=False)
            c.shape_keys[TAG] = 1
        keys = c.shape_keys
        ad = keys.animation_data
        if ad:
            check(not ad.drivers and not ad.nla_tracks and (not ad.action or ad.action.users == 1),
                  tr('Unlink shared actions, drivers or NLA first'))
        block = obj.shape_key_add(name=PREFIX+str(frame), from_mix=False)
        blocks[frame] = block
        fs = sorted(blocks)
        j = fs.index(frame)
        # Only three sparse, piecewise linear weight channels change on insertion.
        for i in range(max(0,j-1), min(j+2,len(fs))):
            k = blocks[fs[i]]
            k.keyframe_insert(data_path="value", frame=fs[i])
            ad = keys.animation_data
            bag = ad.action.layers[0].strips[0].channelbag(ad.action_slot)
            fc = bag.fcurves.find(k.path_from_id('value'))
            fc.keyframe_points.clear()
            for t in fs[max(0,i-1):i+2]:
                pt = fc.keyframe_points.insert(t, float(t == fs[i]), options={'FAST'})
                pt.interpolation = 'LINEAR'
            fc.extrapolation = 'CONSTANT'
            fc.update()
        for f,k in blocks.items():
            k.value = float(f == frame)
    dst = blocks[frame].data
    put(dst, coords)
    for p, (r, tilt) in zip(dst, meta):
        p.radius, p.tilt = r, tilt
    obj.active_shape_key_index = c.shape_keys.key_blocks.find(blocks[frame].name)
    return blocks[frame]


def split(data, seg, t):
    j = (seg+1) % len(data)
    a,b = data[seg],data[j]
    l = a[1].lerp(a[2],t)
    m = a[2].lerp(b[0],t)
    r = b[0].lerp(b[1],t)
    u,v = l.lerp(m,t),m.lerp(r,t)
    a[2],b[0] = l,r
    data.insert(seg+1, [u,u.lerp(v,t),v])


def insert(data, seg, t, delta):
    if t is None:
        # seg == -1 extends the first point backwards.
        p = data[max(0, seg)][1] + delta
        data.insert(seg+1, [p.copy() for _ in range(3)])
    else:
        split(data, seg, t)


def selection(c):
    return {(si, i) for si, s in enumerate(c.splines)
            for i, p in enumerate(s.bezier_points) if p.select_control_point}


def select_points(c, points, si):
    if points and not any(k == si for k, i in points):
        si = min(points)[0]
    c.splines.active = c.splines[si]
    for k, s in enumerate(c.splines):
        for j, p in enumerate(s.bezier_points):
            p.select_control_point = p.select_left_handle = p.select_right_handle = (k, j) in points


def mark(c, i, si=None):
    if si is None:
        si = active_index(c)
    select_points(c, {(si, i)} if i >= 0 else set(), si)


def selected(c):
    pts = c.splines[active_index(c)].bezier_points
    return next((i for i,p in enumerate(pts) if p.select_control_point), -1)


def resize(ctx, obj, index, change, delete, *, si=None, t=None, append=None, close=False, remove=False):
    """Use native topology edits to preserve the Key ID, action and all spline offsets."""
    c = obj.data
    if si is None:
        si = active_index(c)
    s = c.splines[si]
    count = len(s.bezier_points)
    check(not remove or len(c.splines) > 1, tr('Keep at least one spline'))
    check(not delete or remove or count > 2, tr('An open path needs at least two points'))
    check(not delete or remove or not s.use_cyclic_u or count > 3, tr('A closed path needs at least three points'))
    check((-1 if not delete else 0) <= index < count and obj == ctx.view_layer.objects.active
          and obj.select_get(), tr('Select the shared curve object'))
    check(obj.visible_get() and not obj.hide_select and not obj.show_only_shape_key, tr('Unhide and unlock the curve and disable Pin Shape Key'))
    pts = all_points(c)
    check(not any(p.hide for p in pts), tr('Unhide all curve points in Edit Mode first'))
    frame_keys(c)
    region = span(c, si)
    counts = [len(sp.bezier_points) for sp in c.splines]
    if append is not None:
        check(2 <= len(append) <= 1002, tr('A draft needs 2 to 1002 points'))
        counts.append(len(append))
    elif remove:
        counts.pop(si)
    else:
        counts[si] += -1 if delete else 1
    def layers():
        yield all_points(c)
        if c.shape_keys:
            for k in c.shape_keys.key_blocks:
                yield k.data
    policy, types = modes(c), native_types(c)
    if append is not None:
        policy.append(['-'] * len(append))
        types.append([('FREE', 'FREE')] * len(append))
    elif remove:
        policy.pop(si)
        types.pop(si)
    elif delete:
        policy[si].pop(index)
        types[si].pop(index)
    else:
        if t is not None:
            # Exact subdivision has priority over automatic recalculation.
            for j in (index, (index + 1) % count):
                types[si][j] = ('FREE', 'FREE')
                if policy[si][j] in ('A', 'V'):
                    policy[si][j] = '-'
        policy[si].insert(index + 1, '-')
        types[si].insert(index + 1, ('FREE', 'FREE'))
    snapshots = []
    for layer in layers():
        data = read(layer)
        meta = [(p.radius,p.tilt) for p in layer]
        if append is not None:
            data.extend(append)
            meta.extend([(1.0, 0.0)] * len(append))
        elif remove:
            del data[region]
            del meta[region]
        else:
            local, extra = data[region], meta[region]
            change(local)
            if delete:
                extra.pop(index)
            else:
                value = extra[max(0,index)]
                if t is not None:
                    other = extra[(index+1) % count]
                    value = tuple(a+(b-a)*t for a,b in zip(value,other))
                extra.insert(index+1, value)
            data[region], meta[region] = local, extra
        check(len(data) == len(meta) == sum(counts), tr('Invalid point edit'))
        snapshots.append((data,meta))
    active = obj.active_shape_key_index
    others = [o for o in ctx.view_layer.objects if o != obj and o.type=='CURVE' and o.select_get()]
    check(bpy.ops.object.mode_set.poll(), tr('Switch to Object Mode'))
    for o in others:
        o.select_set(False)
    try:
        obj.active_shape_key_index = 0
        mark(c, -1, si)
        first = max(0,min(index,count-2))
        indices = range(count) if remove else [index] if delete else [first,first+1]
        for j in indices:
            p = s.bezier_points[j]
            p.select_control_point = p.select_left_handle = p.select_right_handle = True
        # A closed two-knot spline has two edges between the selected pair.
        # Temporarily open it so native subdivision inserts exactly one knot.
        reopen = not delete and count == 2 and s.use_cyclic_u
        if reopen:
            s.use_cyclic_u = False
        try:
            check(bpy.ops.object.mode_set('EXEC_DEFAULT',False,mode='EDIT') == {'FINISHED'}, tr('Cannot edit this curve'))
            if delete:
                status = bpy.ops.curve.delete('EXEC_DEFAULT',False,type='VERT')
            elif append is not None:
                status = bpy.ops.curve.duplicate('EXEC_DEFAULT',False)
                if status == {'FINISHED'} and len(append) > 2:
                    status = bpy.ops.curve.subdivide('EXEC_DEFAULT',False,number_cuts=len(append)-2)
            else:
                status = bpy.ops.curve.subdivide('EXEC_DEFAULT',False,number_cuts=1)
            check(status == {'FINISHED'}, tr('Cannot update curve topology'))
        finally:
            if obj.mode == 'EDIT':
                bpy.ops.object.mode_set('EXEC_DEFAULT',False,mode='OBJECT')
            if reopen:
                c.splines[si].use_cyclic_u = True
        check(counts == [len(sp.bezier_points) for sp in c.splines], tr('Unexpected point count after the curve edit'))
        if append is not None:
            si = len(counts)-1
            c.splines[si].use_cyclic_u = close
        for p in all_points(c):
            p.handle_left_type = p.handle_right_type = 'FREE'
        for dst,(coords,meta) in zip(layers(),snapshots):
            put(dst,coords)
            for p,(r,tilt) in zip(dst,meta):
                p.radius,p.tilt = r,tilt
        if not c.shape_keys:
            for sp, row in zip(c.splines, types):
                restore_types(sp.bezier_points, row)
        save_modes(c, policy)
    finally:
        obj.active_shape_key_index = active
        for o in others:
            o.select_set(True)
    if remove:
        mark(c, 0, min(si,len(counts)-1))
    elif append is not None:
        mark(c, 0 if close else len(append)-1, si)
    else:
        mark(c, min(index,counts[si]-1) if delete else index+1, si)
