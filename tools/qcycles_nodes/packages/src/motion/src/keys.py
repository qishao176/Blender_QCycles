# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation lives entirely on the native Key ID. The overlay never drives rendering."""
import bpy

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
    check(supported(), '当前宿主未提供合成形态键求值')
    check(keys.get(TAG) == 1 and keys.use_relative and keys.is_editable, '保留外部形态键，请使用原生曲线工具')
    result = {}
    for k in list(keys.key_blocks)[1:]:
        check(k.name.startswith(PREFIX) and k.relative_key == keys.reference_key and not k.mute,
              '形态键设置已在外部修改')
        f = int(k.name[len(PREFIX):])
        check(f not in result and len(k.data) == len(c.splines[0].bezier_points), '形态键与曲线不匹配')
        result[f] = k
    return result


def validate(c):
    blocks = frame_keys(c)
    if not blocks:
        return
    ad = c.shape_keys.animation_data
    reason = '形态键动画已在外部修改，保留原动画'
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


def pose(c):
    if not c.shape_keys:
        return read(c.splines[0].bezier_points)
    blocks = frame_keys(c)
    base = read(c.shape_keys.reference_key.data)
    result = [[v.copy() for v in p] for p in base]
    for k in blocks.values():
        if k.value:
            for p, b, d in zip(result, base, read(k.data)):
                for i in range(3):
                    p[i] += (d[i]-b[i])*k.value
    return result


def put(points, data):
    check(len(points) == len(data), '顶点数不匹配')
    for p, xyz in zip(points, data):
        p.co = xyz[1]
        p.handle_left, p.handle_right = xyz[0], xyz[2]


def freeze(c):
    s = c.splines[0]
    data = read(s.bezier_points)
    for p in s.bezier_points:
        p.handle_left_type = p.handle_right_type = 'FREE'
    put(s.bezier_points, data)


def publish(c, tree):
    if c.shape_keys:
        c.shape_keys.update_tag()
    c.update_tag()
    tree.update_tag()


def add_key(obj, frame, data):
    check(supported(), '请在带合成形态键支持的 QCycles 中打帧')
    c = obj.data
    blocks = frame_keys(c)
    if frame in blocks:
        put(blocks[frame].data, data)
    else:
        if not c.shape_keys:
            freeze(c)
            obj.shape_key_add(name='Basis', from_mix=False)
            c.shape_keys[TAG] = 1
        keys = c.shape_keys
        ad = keys.animation_data
        if ad:
            check(not ad.drivers and not ad.nla_tracks and (not ad.action or ad.action.users == 1),
                  '请先解除共享动作、驱动或 NLA')
        block = obj.shape_key_add(name=PREFIX+str(frame), from_mix=False)
        put(block.data, data)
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
        p = data[-1][1] + delta
        data.append([p.copy() for _ in range(3)])
    else:
        split(data,seg,t)
        data[seg+1] = [v+delta for v in data[seg+1]]


def mark(c,i):
    for j,p in enumerate(c.splines[0].bezier_points):
        p.select_control_point = p.select_left_handle = p.select_right_handle = j == i


def selected(c):
    return next((i for i,p in enumerate(c.splines[0].bezier_points) if p.select_control_point),-1)


def resize(ctx,obj,index,change,delete):
    """Let Blender resize all KeyBlocks and preserve their IDs/action.
    Recompute every pose explicitly because native subdivide copies Basis to new knots."""
    c = obj.data
    pts = c.splines[0].bezier_points
    count = len(pts)
    check(not delete or count > 2, '开放路径至少需要两个顶点')
    check(not delete or not c.splines[0].use_cyclic_u or count > 3, '闭合曲线至少需要三个顶点')
    check(0 <= index < count and obj == ctx.view_layer.objects.active and obj.select_get(), '请先选择共享曲线物体')
    check(obj.visible_get() and not obj.hide_select and not obj.show_only_shape_key, '请解除隐藏、选择锁定或形态键独显')
    check(not any(p.hide for p in pts), '请先在曲线编辑模式取消隐藏所有点')
    frame_keys(c)
    frozen = [read(pts)]
    meta = [[(p.radius,p.tilt) for p in pts]]
    if c.shape_keys:
        for k in c.shape_keys.key_blocks:
            frozen.append(read(k.data))
            meta.append([(p.radius,p.tilt) for p in k.data])
    for data,extra in zip(frozen,meta):
        change(data)
        if delete:
            extra.pop(index)
        else:
            extra.insert(index+1,extra[index])
    active = obj.active_shape_key_index
    others = [o for o in ctx.view_layer.objects if o != obj and o.type=='CURVE' and o.select_get()]
    check(bpy.ops.object.mode_set.poll(), '请在物体模式编辑')
    for o in others:
        o.select_set(False)
    try:
        obj.active_shape_key_index = 0
        for j,p in enumerate(pts):
            flag = j == index if delete else j in (min(index,count-2), min(index,count-2)+1)
            p.select_control_point = p.select_left_handle = p.select_right_handle = flag
        try:
            check(bpy.ops.object.mode_set('EXEC_DEFAULT',False,mode='EDIT') == {'FINISHED'}, '无法编辑曲线')
            if delete:
                status = bpy.ops.curve.delete('EXEC_DEFAULT',False,type='VERT')
            else:
                status = bpy.ops.curve.subdivide('EXEC_DEFAULT',False,number_cuts=1)
            check(status == {'FINISHED'}, '无法更新曲线拓扑')
        finally:
            if obj.mode == 'EDIT':
                bpy.ops.object.mode_set('EXEC_DEFAULT',False,mode='OBJECT')
        freeze(c)
        sets = [c.splines[0].bezier_points]
        if c.shape_keys:
            sets.extend(k.data for k in c.shape_keys.key_blocks)
        for dst,src,extra in zip(sets,frozen,meta):
            put(dst,src)
            for p,(radius,tilt) in zip(dst,extra):
                p.radius,p.tilt = radius,tilt
    finally:
        obj.active_shape_key_index = active
        for o in others:
            o.select_set(True)
    mark(c, min(index,len(frozen[0])-1) if delete else index+1)
