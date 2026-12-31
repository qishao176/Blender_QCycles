# SPDX-License-Identifier: GPL-3.0-or-later
"""Trusted UI only. All OFX calls, including GPU calls, happen in the child."""
import bpy,json,math,textwrap,re
from pathlib import Path
from bpy.props import StringProperty,BoolProperty,IntProperty,EnumProperty,FloatProperty
from bpy.types import Operator,Panel,WindowManager
INFO={};FX={};OPTIONS={};SEARCH={}
PAGE=8
CATS={'Image':'图像','Views':'视图','Color':'颜色','Filter':'滤镜','Transform':'变换','Merge':'合并','Keyer':'抠像','Draw':'绘制','Time':'时间','Other':'其他','Channel':'通道'}
CN={'Alpha policy':'透明度处理','Exposure':'曝光','Exposure R':'红色曝光','Scale X':'横向缩放','Scale Y':'纵向缩放','Gain':'增益','Gamma':'伽马','Offset':'偏移','Mix':'混合','Tolerance':'容差','Center':'中心','Minimum':'下限','Maximum':'上限','Amount':'强度','Saturation':'饱和度','Factor':'系数','Level':'阈值','Softness':'柔和度','Rotate':'旋转','Angle':'角度','Length':'长度','Filter':'过滤方式','Invert':'反相','Invert Mask':'反转遮罩','Clamp Black':'裁黑','Clamp White':'裁白','Operation':'运算','Local frame':'局部帧','Program':'预设','Curve channel':'曲线通道','Output view':'输出视图','Reverse':'反向','Output layer':'输出层','Output':'输出','Canvas':'画幅适配','Opaque RGB':'不透明 RGB','Enabled':'启用','Translate X Δpx':'水平位移','Translate Y Δpx':'垂直位移','Center X Δpx':'中心 X 偏移','Center Y Δpx':'中心 Y 偏移','Size':'尺寸','Radius':'半径','Direction':'方向','Intensity':'强度','Decay':'衰减','Position':'取样位置','Analysis Type':'分析方式','Flip':'上下翻转','Flop':'左右翻转','Vertical':'垂直排列','Uniform':'统一缩放','Main':'常用','Other':'其他','Channels':'通道'}
CN.update({'Kernel rows':'卷积矩阵','Strength':'强度','Color samples':'颜色与预乘','Unpremult':'插件去预乘','Premult':'插件预乘','(Un)premult':'插件内部去预乘','Channel grade':'分通道调色','Channel Swap':'通道替换','3x3 Matrix':'矩阵系数','RGB Mixer':'RGB 混合','Clean Alpha':'清理 Alpha','Exposure RGB':'分通道曝光','Contrast RGB':'分通道对比度','Saturation RGB':'分通道饱和度','Highlights RGB':'分通道高光','Midtones RGB':'分通道中间调','Shadows RGB':'分通道阴影','Advanced':'高级','Highlights':'高光','Shadows':'阴影','Colour Replacement':'替换颜色','Hue Range':'色相范围','Luma Range':'亮度范围','Saturation Range':'饱和度范围','Sample Region':'取样区域','Components':'分通道','Scale Components':'分通道调节','Process':'处理方式','Source Colour':'原色','Destination Colour':'目标色','Transfer Function':'传递函数','Display Frequencies':'显示频段','Global Blend':'全局混合','Base Frequency':'基础频率','Contrast':'对比度'})
CN.update({'temp':'色温','tint':'色调','hue':'色相','sat':'饱和度','gamma':'伽马','lift':'暗部','lift anchor':'暗部锚点','gain anchor':'增益锚点','gang rgb':'联动 RGB','gang all':'联动通道','colour space':'颜色空间','process':'处理方式','options':'选项','filter type':'滤镜类型','blur':'模糊','sharpen':'锐化','threshold':'阈值','scale':'缩放','normalise':'归一化','display':'显示','output alpha':'输出 Alpha','display alpha':'显示 Alpha','display highlights':'显示高光','source log':'输入对数空间','display high frequency':'显示高频','preserve luma':'保留亮度','preserve saturation':'保留饱和度','luma math':'亮度算法','red channel':'红通道','green channel':'绿通道','blue channel':'蓝通道','red':'红','green':'绿','blue':'蓝','alpha':'Alpha','row 1':'第一行','row 2':'第二行','row 3':'第三行'})
for _k,_v in [('gain','增益'),('lift','暗部'),('offset','偏移'),('gamma','伽马')]:
    for _ch in 'RGB':CN[_k+' '+_ch]=_v+' '+_ch
CN.update({
    'Size w ×':'宽度倍率','Size h ×':'高度倍率','Bottom Left X Δpx':'左下角 X（像素）',
    'Bottom Left Y Δpx':'左下角 Y（像素）','Add Pixels w':'每侧增宽（像素）',
    'Add Pixels h':'每侧增高（像素）','Border Conditions':'边界条件','Color':'颜色',
    'Color A':'透明度','Reformat':'原点归零','Intersect':'与输入取交集',
    'Black Outside':'附加黑边','Bounding Box':'画幅范围','Type':'类型',
    'Size X':'宽度（像素）','Size Y':'高度（像素）','Force This Shape':'强制尺寸',
    'Pixel Aspect Ratio':'像素宽高比','Resize Type':'调整方式','Use Source RoD':'使用输入边界',
    'Keep Origin':'保留原点','Preserve BBox':'保留原边界','Turn':'转向',
    'Time Offset (Frames)':'帧偏移','Frame Interval':'采样间隔','Frame Range first':'起始帧',
    'Frame Range last':'结束帧','Divisions':'采样数','Shutter':'快门','Shutter Offset':'快门偏移',
    'Union':'并集','Intersection':'交集','To Format':'预设格式','To Box':'指定尺寸',
    'Scale':'缩放','To Project Format':'项目尺寸','Width':'按宽度','Height':'按高度',
    'Fit':'完整显示','Fill':'填满','Distort':'拉伸','None':'无','Black':'黑色',
    'Nearest':'最近像素','Impulse':'最近邻','Bilinear':'双线性','Cubic':'三次插值',
    'Average':'平均','Max':'最大','Min':'最小','Sum':'求和','Product':'乘积',
})
CN_FOLD={k.casefold():v for k,v in CN.items()}
def tr(t):return CN.get(t,CN_FOLD.get(t.casefold(),t))
def tree_of(ctx):
    s=ctx.space_data
    return s.edit_tree if s and s.type=='NODE_EDITOR' and s.tree_type=='CompositorNodeTree' else None
def selected(tree):
    n=tree.nodes.active if tree else None
    if n and n.get('qx_package')==INFO.get('key'):return n,FX.get(n.get('qx_effect'))
    return None,None
def focus(tree,node):
    for n in tree.nodes:n.select=n==node
    tree.nodes.active=node
def ctl_socket(n,p,i):return n.inputs[len(p['images'])+i]
def socket(n,p,key):
    return n.inputs[next(i for i,d in enumerate(p['images']+p['controls']) if d['id']==key)]
def locked(s):
    if s.is_linked:return '连线'
    ad=s.id_data.animation_data
    if not ad:return ''
    if ad.nla_tracks:return 'NLA'
    path=s.path_from_id('default_value')
    if any(fc.data_path==path for fc in ad.drivers):return '驱动'
    if ad.action:
        for layer in ad.action.layers:
            for strip in layer.strips:
                for bag in getattr(strip,'channelbags',()):
                    if any(fc.data_path==path for fc in bag.fcurves):return '动画'
    return ''
def populate_curve(n,curve,scene):
    p=FX[n.get("qx_effect")]
    if locked(socket(n,p,'curve_channel')):raise ValueError('曲线通道由连线或动画控制')
    index=max(0,min(len(p['lanes'])-1,math.floor(socket(n,p,'curve_channel').default_value+.5)))
    name,knots=p['lanes'][index]
    if len(knots)<2:raise ValueError('此通道没有可编辑的初始曲线')
    curve.name='OFX · '+p['label']+' · '+name
    curve.dimensions='2D'
    sp=curve.splines.new('BEZIER');sp.bezier_points.add(len(knots)-1)
    for pt,(x,y) in zip(sp.bezier_points,knots):
        pt.co=(320*x/p['xspan']-160,200*y-100,0)
        pt.handle_left_type=pt.handle_right_type='VECTOR'
def points(n):
    c=n.curve
    if c and c.dimensions=='2D' and len(c.splines)==1:
        s=c.splines[0]
        if s.type=='BEZIER' and not s.use_cyclic_u and 2<=len(s.bezier_points)<=1024:return s.bezier_points
def curve_lock(n):
    c=n.curve
    if not c:return '请先创建曲线'
    if not c.is_editable or c.is_editmode or c.shape_keys or c.animation_data or c.users>1:return '曲线共享、动画或只读，建议创建独立副本'
    if not points(n):return '需要一条开放的二维贝塞尔样条'
    return ''
def compact(n,p,on=True):
    keep=set(p['gizmo'].values())
    if p.get('canvas'):
        keep.update(('p_color','p_size_x','p_size_y','p_boxsize_x','p_boxsize_y',
                     'p_frameinterval','p_timeoffset','p_addpixels_x','p_addpixels_y'))
    count=0
    for i,c in enumerate(p['controls']):
        s=ctl_socket(n,p,i)
        small=c['width']==1 and c['kind'] not in ('Boolean','Choice') and c['mode']!=7 and c['group']=='Main'
        show=c['id'] in keep or (count<3 and small)
        if show:count+=1
        if not s.is_linked:s.hide=bool(on and not show)
    for i,c in enumerate(p['images']):
        s=n.inputs[i]
        # Sparse is allowed, but keep the temporal Source sockets discoverable.
        show_sample=p.get('canvas') and c['clip']=='Source' and c['dt']!=0
        if not s.is_linked:s.hide=bool(on and not show_sample and not c['required'] and (i>=4 or c['dt']!=0))
    for i in range(1,len(n.outputs)):
        if not n.outputs[i].is_linked:n.outputs[i].hide=bool(on and i>4)
def new_node(tree,k,attach=True,condensed=True):
    p=FX[k];src=tree.nodes.active
    port=next((s for s in src.outputs if s.type=='RGBA' and s.enabled and not s.hide),None) if src and attach and p['images'] and p['images'][0]['ch']==4 else None
    node=bpy.qcycles_nodes.new(tree,INFO['key'],k)
    try:
        node.width=220
        if src:node.location=(src.location_absolute.x+src.width+65,src.location_absolute.y)
        else:node.location=tree.view_center
        if port:tree.links.new(port,node.inputs[0])
        if condensed:compact(node,p,True)
        focus(tree,node)
        return node
    except Exception:
        tree.nodes.remove(node)
        raise
def control_value(s,c):
    # RNA menu identifiers are the original item names. OFX and the SDK
    # wire store stable integer IDs for this exact version of the effect.
    v=s.default_value
    if c.get('wire')==20:
        return c['options'].index(v) if v in c['options'] else -1
    return v
def set_control(s,c,v):
    wire=c.get('wire')
    if wire==20:
        index=math.floor(v+.5)
        if not 0<=index<len(c['options']):raise ValueError('枚举选项不在范围内')
        v=c['options'][index]
    elif wire==13:v=bool(v>=.5)
    elif wire==12:v=int(math.copysign(math.floor(abs(v)+.5),v))
    s.default_value=v
def reset(n,p,mode):
    count=0
    for i,c in enumerate(p['controls']):
        s=ctl_socket(n,p,i)
        if locked(s) or (mode=='CENTER' and c['id'] not in (p['gizmo'].get('x'),p['gizmo'].get('y'))):continue
        set_control(s,c,c['d']);count+=1
    return count
def preview(tree,n,space):
    viewer=next((v for v in tree.nodes if v.bl_idname=='CompositorNodeViewer' and v.get('ofx_preview_package')==INFO['key'] and not v.parent),None)
    if not viewer:
        viewer=tree.nodes.new('CompositorNodeViewer')
        viewer['ofx_preview_package']=INFO['key']
        viewer.label='OFX Preview'
        viewer.location=(n.location_absolute.x+n.width+65,n.location_absolute.y-180)
    tree.links.new(n.outputs[0],viewer.inputs[0])
    tree.nodes.active=viewer
    # Selecting an RNA node alone does not make it the active compositor
    # viewer if the user already has a different Viewer in this tree.
    try:
        if tree_of(bpy.context)==tree and bpy.ops.node.activate_viewer.poll():
            bpy.ops.node.activate_viewer()
    finally:
        focus(tree,n)
    # Preserve the editor’s chosen backdrop and overlay settings.
    p=FX[n.get('qx_effect')]
    if p['curve'] and n.curve:n.show_curve_gizmo=True
    tree.update_tag()
    return viewer
def sequence_frames(tree,n,p):
    if not p['images'] or not n.inputs[0].is_linked:raise ValueError('先把图像序列连接到 T')
    source=n.inputs[0].links[0].from_node
    if source.bl_idname!='CompositorNodeImage' or not source.image or source.image.source not in ('SEQUENCE','MOVIE'):
        raise ValueError('T 必须直接连接图像序列或影片节点')
    if source.has_layers or source.has_views or n.inputs[0].links[0].from_socket!=source.outputs[0]:
        raise ValueError('仅支持直接使用单视图序列的图像输出')
    if any(locked_attr(source,name) for name in ('frame_offset','frame_duration','frame_start','use_cyclic')):
        raise ValueError('源节点由动画或驱动控制，请显式连接邻帧')
    targets=[(i,im) for i,im in enumerate(p['images']) if im['clip']==p['images'][0]['clip'] and im['dt'] and float(im['dt']).is_integer() and not im['view'] and not n.inputs[i].is_linked]
    if not targets:raise ValueError('没有待连接的整数邻帧，子帧需另行提供')
    created=[]
    try:
        for j,(i,im) in enumerate(targets):
            v=tree.nodes.new('CompositorNodeImage');created.append(v)
            v.image=source.image
            for field in ('frame_duration','frame_start','use_cyclic','use_auto_refresh'):setattr(v,field,getattr(source,field))
            v.frame_offset=source.frame_offset+int(im['dt'])
            if v.frame_offset!=source.frame_offset+int(im['dt']):raise ValueError('帧偏移超出原生范围')
            v.label=im['label'];v.hide=True
            v.location=(n.location_absolute.x-278,n.location_absolute.y-335-60*j)
            n.inputs[i].hide=False
            tree.links.new(v.outputs[0],n.inputs[i])
    except Exception:
        for v in created:tree.nodes.remove(v)
        raise
    focus(tree,n)
    return len(created)
def locked_attr(n,name):
    ad=n.id_data.animation_data
    if not ad:return False
    if ad.nla_tracks:return True
    path=n.path_from_id(name)
    if any(c.data_path==path for c in ad.drivers):return True
    return bool(ad.action and any(fc.data_path==path for layer in ad.action.layers for strip in layer.strips for bag in getattr(strip,'channelbags',()) for fc in bag.fcurves))
def filter_fx(wm):
    terms=wm.qxstudio_search.casefold().split()
    cat=wm.qxstudio_category;mode=wm.qxstudio_kind
    def match(p):
        if INFO['sources'][p['source']].get('unavailable'):return False
        if not wm.qxstudio_legacy and p['legacy']:return False
        if cat!='ALL' and p['cat']!=cat:return False
        if mode=='GPU' and not p['gpu']:return False
        if mode=='GIZMO' and not p['gizmo']:return False
        if mode=='CANVAS' and not p.get('canvas'):return False
        if mode=='TEMP' and not p.get('sequence') and not any(i['dt'] for i in p['images']):return False
        if mode=='ANALYSIS' and not p['outputs']:return False
        return all(q in SEARCH[p['id']] for q in terms)
    return sorted((p for p in FX.values() if match(p)),key=lambda p:(p['label'].lower(),p['legacy'],[-v for v in p['version']]))
def first_page(wm,ctx):wm.qxstudio_page=0
def allowed(ctx):
    tree=tree_of(ctx)
    return bool(tree and tree.is_editable and bpy.qcycles_nodes.is_trusted())
def choices(self,ctx):return OPTIONS.get((self.effect,self.index),[])
class QXSTUDIO_OT_choice(Operator):
    bl_idname='qxstudio.choose'
    bl_label='选择 OFX 参数'
    bl_options={'UNDO'}
    bl_property='option'
    effect:StringProperty()
    target:StringProperty()
    index:IntProperty()
    option:EnumProperty(items=choices)
    @classmethod
    def poll(cls,ctx):return allowed(ctx)
    @classmethod
    def description(cls,ctx,props):
        p=FX.get(props.effect)
        if p and 0<=props.index<len(p['controls']):return p['controls'][props.index]['hint'] or '按名称筛选选项'
        return '搜索选项'
    def invoke(self,ctx,event):
        ctx.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}
    def execute(self,ctx):
        n,p=selected(tree_of(ctx))
        if not p or n.name!=self.target or p['id']!=self.effect or not (0<=self.index<len(p['controls'])):return {'CANCELLED'}
        s=ctl_socket(n,p,self.index);opts=p['controls'][self.index]['options']
        if locked(s) or not self.option.isdigit() or not (0<=int(self.option)<len(opts)):return {'CANCELLED'}
        set_control(s,p['controls'][self.index],int(self.option))
        return {'FINISHED'}
class QXSTUDIO_OT_coordinate(Operator):
    bl_idname='qxstudio.coordinate'
    bl_label='编辑 OFX 曲线坐标'
    bl_description='用原插件的输入输出坐标编辑。标准曲线通常为 0 到 1，可输入负值或超出 1 的值'
    bl_options={'UNDO'}
    target:StringProperty(options={'HIDDEN'})
    data_name:StringProperty(options={'HIDDEN'})
    index:IntProperty(options={'HIDDEN'},min=0)
    part:EnumProperty(items=[('co','锚点',''),('handle_left','左柄',''),('handle_right','右柄','')],options={'HIDDEN'})
    x:FloatProperty(name='输入 X',precision=5,soft_min=0,soft_max=1,min=-10000,max=10000)
    y:FloatProperty(name='输出 Y',precision=5,soft_min=0,soft_max=1,min=-10000,max=10000)
    @classmethod
    def poll(cls,ctx):return allowed(ctx)
    def read(self,ctx):
        n,p=selected(tree_of(ctx))
        if not p or not p['curve'] or n.name!=self.target or curve_lock(n) or n.curve.name!=self.data_name:return None
        pts=points(n)
        if self.index>=len(pts):return None
        if self.part!='co' and getattr(pts[self.index],self.part+'_type') not in ('FREE','ALIGNED'):return None
        return n,p,pts
    def invoke(self,ctx,event):
        state=self.read(ctx)
        if not state:return {'CANCELLED'}
        n,p,pts=state
        pt=getattr(pts[self.index],self.part)
        self.x=(pt.x+160)/320*p['xspan'];self.y=(pt.y+100)/200
        return ctx.window_manager.invoke_props_dialog(self,width=290)
    def execute(self,ctx):
        state=self.read(ctx)
        if not state:return {'CANCELLED'}
        n,p,pts=state
        i=self.index;pt=pts[i]
        x=self.x*320/p['xspan']-160;y=self.y*200-100
        if not math.isfinite(x) or not math.isfinite(y):return {'CANCELLED'}
        if self.part=='co':
            if (i>0 and x<=pts[i-1].co.x+.0001)or(i+1<len(pts) and x>=pts[i+1].co.x-.0001):
                self.report({'WARNING'},'必须保持锚点 X 递增')
                return {'CANCELLED'}
            delta=pt.co.copy();delta.x=x-pt.co.x;delta.y=y-pt.co.y;delta.z=0
            left=pt.handle_left.copy()+delta;right=pt.handle_right.copy()+delta
            pt.co=(x,y,0)
            if pt.handle_left_type in ('FREE','ALIGNED'):pt.handle_left=left
            if pt.handle_right_type in ('FREE','ALIGNED'):pt.handle_right=right
        else:
            if (self.part=='handle_left'and x>pt.co.x)or(self.part=='handle_right'and x<pt.co.x):
                self.report({'WARNING'},'手柄不可反向')
                return {'CANCELLED'}
            setattr(pt,self.part,(x,y,0))
        n.curve.update_tag();tree_of(ctx).update_tag()
        return {'FINISHED'}
def peer_modes(p):
    return [v for v in FX.values() if v['uid']==p['uid'] and v['version']==p['version'] and v['source']==p['source'] and v['id']!=p['id']]
def copy_peer(tree,n,p,other,condensed):
    # A/B comparison. Never steal the original outputs, animation or viewer.
    if not any(other is alt for alt in peer_modes(p)):raise ValueError('没有相同版本的计算路径')
    if any(locked(s) and not s.is_linked for s in n.inputs):raise ValueError('原参数由动画或驱动控制，请手动复制节点')
    old={d['id']:(s,d)for s,d in zip(n.inputs,p['images']+p['controls'])}
    new=new_node(tree,other['id'],False,False)
    try:
        for s,d in zip(new.inputs,other['images']+other['controls']):
            if d['id'] not in old:continue
            src,desc=old[d['id']]
            if desc.get('param')!=d.get('param') or desc.get('clip')!=d.get('clip'):continue
            if src.is_linked:
                if src.type==s.type:tree.links.new(src.links[0].from_socket,s)
            elif 'd' in d and desc.get('kind')==d['kind']:
                v=control_value(src,desc)
                if desc.get('options') and desc['options']!=d.get('options'):
                    i=math.floor(v+.5)
                    if not (0<=i<len(desc['options']) and desc['options'][i] in d.get('options',[])):continue
                    v=d['options'].index(desc['options'][i])
                set_control(s,d,v)
        new.location=(n.location.x+n.width+60,n.location.y-120)
        if p['curve'] and p['curve']==other['curve'] and n.curve:
            unused=new.curve
            new.curve=n.curve.copy()
            if unused and not unused.users:bpy.data.curves.remove(unused)
        if condensed:compact(new,other)
        focus(tree,new)
    except Exception:
        tree.nodes.remove(new);focus(tree,n);raise
    return new

class QXSTUDIO_OT_tool(Operator):
    bl_idname='qxstudio.tool'
    bl_label='OFX 节点工具'
    bl_options={'UNDO'}
    mode:StringProperty()
    effect:StringProperty()
    index:IntProperty(default=0)
    @classmethod
    def description(cls,ctx,props):
        if props.mode=='ADD' and props.effect in FX:
            p=FX[props.effect]
            return p['uid']+' · '+'.'.join(map(str,p['version']))+'\n'+p['hint']
        return {'GROUP':'展开或收起这组参数，保留所有连线与数值','PEER':'创建对应计算路径的独立节点，复制兼容的输入和静态参数，保留原输出和预览','VIEW':'连接本包专用 Viewer，保留合成输出和当前背景显示设置',
            'RESET':'仅重置未连接、无动画且无驱动的参数，保留曲线数据','CENTER':'将可编辑的 X、Y 偏移归零',
            'NEIGHBORS':'从已连接的序列创建整数帧偏移节点，保留已有连接。请核实首尾范围',
            'CURVE':'为当前通道新建一条默认曲线，不修改原有数据块',
            'FRAME':'聚焦当前节点','BYPASS':'切换原图与效果，保留连线',
            'PORT':'在节点上显示或收起这个输入端口','COMPACT':'收起未连接的次要参数，侧栏仍可编辑',
            'ALL':'展开全部输入和输出','TOGGLE':'切换布尔值','NEXT':'下一页','PREV':'上一页','CLEAR':'恢复全部分类和最新版本筛选'}.get(props.mode,'OFX')
    @classmethod
    def poll(cls,ctx):return allowed(ctx)
    def execute(self,ctx):
        tree=tree_of(ctx);wm=ctx.window_manager
        n,p=selected(tree);op=self.mode
        try:
            if op=='ADD' and self.effect in FX:
                n=new_node(tree,self.effect,wm.qxstudio_link,wm.qxstudio_compact)
                wm.qxstudio_group='';wm.qxstudio_find='';wm.qxstudio_point=1
                if FX[self.effect]['images'] and not n.inputs[0].is_linked:self.report({'INFO'},'请连接首个图像输入以确定画幅')
            elif op=='CLEAR':
                wm.qxstudio_category='ALL';wm.qxstudio_legacy=False;wm.qxstudio_search='';wm.qxstudio_kind='ALL'
            elif op in ('PREV','NEXT'):
                wm.qxstudio_page=max(0,min((len(filter_fx(wm))-1)//PAGE,wm.qxstudio_page+(-1 if op=='PREV' else 1)))
            elif not p:return {'CANCELLED'}
            elif op=='GROUP':
                tag=p['id']+'/'+self.effect
                wm.qxstudio_group='' if wm.qxstudio_group==tag else tag
            elif op=='PEER' and self.effect in FX:
                copy_peer(tree,n,p,FX[self.effect],wm.qxstudio_compact)
                self.report({'INFO'},'已复制可用输入和静态参数，原输出接线不变')
            elif op=='VIEW':preview(tree,n,ctx.space_data)
            elif op=='BYPASS':n.mute=not n.mute
            elif op=='FRAME':
                focus(tree,n)
                region=next(r for r in ctx.area.regions if r.type=='WINDOW')
                with ctx.temp_override(region=region):bpy.ops.node.view_selected()
            elif op in ('RESET','CENTER'):
                count=reset(n,p,op)
                self.report({'INFO'},'已重置 %d 个可编辑参数'%count)
            elif op in ('COMPACT','ALL'):compact(n,p,op=='COMPACT')
            elif op=='NEIGHBORS':
                count=sequence_frames(tree,n,p)
                self.report({'INFO'},'已连接 %d 个偏移帧，请检查序列首尾'%count)
            elif op=='CURVE' and p['curve']:
                if locked(socket(n,p,'curve_channel')):raise ValueError('曲线通道由连线或动画控制')
                bpy.qcycles_nodes.new_curve(n,ctx.scene)
                n.show_curve_gizmo=True
            elif op=='COPY' and p['curve'] and n.curve:n.curve=n.curve.copy()
            elif op=='PORT' and 0<=self.index<len(n.inputs):
                s=n.inputs[self.index]
                if not s.is_linked:s.hide=not s.hide
            elif op=='TOGGLE' and 0<=self.index<len(p['controls']):
                s=ctl_socket(n,p,self.index)
                if locked(s) or p['controls'][self.index]['kind']!='Boolean':return {'CANCELLED'}
                set_control(s,p['controls'][self.index],int(s.default_value<.5))
            elif op in ('SMOOTH','VECTOR','ADD_POINT','DELETE_POINT') and p['curve'] and not curve_lock(n):
                pts=points(n);i=min(wm.qxstudio_point-1,len(pts)-1)
                if op in ('SMOOTH','VECTOR'):pts[i].handle_left_type=pts[i].handle_right_type='AUTO' if op=='SMOOTH' else 'VECTOR'
                else:
                    if op=='DELETE_POINT' and (len(pts)<=2 or i==0 or i==len(pts)-1):raise ValueError('只可移除中间锚点')
                    if op=='ADD_POINT' and len(pts)>=1024:raise ValueError('已达 1024 个锚点')
                    # Use a new spline to avoid in-place pointer shifts. Subdivision
                    # preserves each original cubic segment using de Casteljau.
                    data=[[pt.handle_left.copy(),pt.co.copy(),pt.handle_right.copy(),pt.handle_left_type,pt.handle_right_type] for pt in pts]
                    if op=='DELETE_POINT':data.pop(i)
                    else:
                        i=min(i,len(pts)-2)
                        a,b,c,d=data[i][1],data[i][2],data[i+1][0],data[i+1][1]
                        ab=(a+b)/2;bc=(b+c)/2;cd=(c+d)/2
                        abc=(ab+bc)/2;bcd=(bc+cd)/2
                        data[i][2]=ab;data[i][4]='FREE'
                        data[i+1][0]=cd;data[i+1][3]='FREE'
                        data.insert(i+1,[abc,(abc+bcd)/2,bcd,'FREE','FREE'])
                        wm.qxstudio_point=i+2
                    old=n.curve.splines[0];sp=n.curve.splines.new('BEZIER');sp.bezier_points.add(len(data)-1)
                    for pt,(l,co,r,lt,rt) in zip(sp.bezier_points,data):
                        pt.co=co;pt.handle_left_type=pt.handle_right_type='FREE'
                        pt.handle_left=l;pt.handle_right=r
                        pt.handle_left_type=lt;pt.handle_right_type=rt
                    n.curve.splines.remove(old)
                    wm.qxstudio_point=min(wm.qxstudio_point,len(data))
                n.curve.update_tag();tree.update_tag()
            else:return {'CANCELLED'}
        except (RuntimeError,ValueError,TypeError,IndexError,KeyError) as error:
            self.report({'WARNING'},str(error));return {'CANCELLED'}
        return {'FINISHED'}
def button(layout,text,mode,icon='NONE',effect='',idx=0):
    op=layout.operator('qxstudio.tool',text=text,icon=icon)
    op.mode=mode;op.effect=effect;op.index=idx
def heading(layout,wm,prop,title):
    layout.prop(wm,prop,text=title,icon='DISCLOSURE_TRI_DOWN' if getattr(wm,prop) else 'DISCLOSURE_TRI_RIGHT',emboss=False)
    return getattr(wm,prop)
def lines(layout,msg,width=32):
    for part in textwrap.wrap(msg,width=width):layout.label(text=part)
def live_states(n,p):
    rule=p.get('reactive')
    if not rule:return {},False
    switches={k for conditions,delta in rule['cases'] for k in conditions}
    values={}
    for i,c in enumerate(p['controls']):
        if c['param'] not in switches:continue
        s=ctl_socket(n,p,i)
        if s.is_linked:return {},True
        value=control_value(s,c)
        if not math.isfinite(value):return {},True
        values[c['param']]=math.floor(value+.5)
    states=rule['base'].copy()
    matches=[(conditions,delta) for conditions,delta in rule['cases'] if all(values.get(k)==v for k,v in conditions.items())]
    # One option can reveal its own secondary selector. Compute selector
    # visibility before applying the branch-dependent child labels.
    visible=states.copy()
    for conditions,delta in matches:visible.update(delta)
    for conditions,delta in matches:
        if all(visible.get(k,(True,''))[0] for k in conditions):states.update(delta)
    return states,False
def visible_groups(n,p,query,advanced):
    program=socket(n,p,'program') if 'program_fields' in p else None
    active=math.floor(program.default_value+.5) if program and not program.is_linked else -1
    states,unknown=live_states(n,p)
    groups={}
    for i,c in enumerate(p['controls']):
        if c.get('uniform') and not query and not advanced and 0<=active<len(p['program_fields']) and c['uniform'] not in p['program_fields'][active]:continue
        on,title=states.get(c['param'],(True,c['label']))
        s=ctl_socket(n,p,i)
        if not on and not locked(s):continue
        if not title or c['mode'] in (2,3) or c['offset'] or (c['param'] in states and sum(k['param']==c['param']for k in p['controls'])>1):title=c['label']
        if not on:title+=' · 暂未生效'
        if query and query not in (' '.join([title,tr(title),c['label'],c['param'],tr(c['group'])])).casefold():continue
        groups.setdefault(c['group'],[]).append((i,c,title))
    return (dict(sorted(groups.items(),key=lambda item:item[0]!='Main')),unknown)
def draw_control(box,n,p,i,c,title=None):
    s=ctl_socket(n,p,i);lock=locked(s);label=tr(title or c['label'])
    row=box.row(align=True);v=control_value(s,c)
    if s.is_linked:
        row.label(text=label+' · 连线控制',icon='LINKED')
        return
    if c['width']>1:
        row.alert=any(x<lo or x>hi for x,lo,hi in zip(v,c['lo'],c['hi']))
    else:row.alert=v<c['lo'] or v>c['hi']
    if c.get('wire'):
        row.prop(s,'default_value',text=label)
        if lock:row.label(text=lock,icon='KEY_HLT')
    elif c['kind']=='Choice' and c['options'] and not lock:
        pick=math.floor(v+.5);opts=c['options']
        row.label(text=label)
        op=row.operator('qxstudio.choose',text=tr(opts[pick]) if 0<=pick<len(opts) else '超出范围',icon='DOWNARROW_HLT')
        op.effect=p['id'];op.target=n.name;op.index=i
    elif c['kind']=='Boolean' and not lock:button(row,label,'TOGGLE','CHECKBOX_HLT' if v>=.5 else 'CHECKBOX_DEHLT',idx=i)
    elif c['width']==3:
        col=row.column(align=True);col.label(text=label)
        group=col.row(align=True)
        for j,k in enumerate('RGB' if c['kind']=='RGB' else 'XYZ'):group.prop(s,'default_value',index=j,text=k)
    else:
        row.prop(s,'default_value',text=label)
        if lock:row.label(text=lock,icon='KEY_HLT')
    button(row,'','PORT','HIDE_ON' if s.hide else 'HIDE_OFF',idx=len(p['images'])+i)
    if row.alert:box.label(text='超出 OFX 支持的范围',icon='ERROR')
def draw_curve(box,wm,n,p):
    row=box.row(align=True)
    row.template_ID(n,'curve')
    button(row,'新曲线','CURVE','ADD')
    if not n.curve:return
    row=box.row(align=True)
    row.prop(n,'show_curve_gizmo',text='背景曲线',icon='GIZMO')
    button(row,'独立副本','COPY','DUPLICATE')
    reason=curve_lock(n)
    if reason:box.label(text=reason,icon='LOCKED');return
    pts=points(n)
    if any(b.co.x<=a.co.x for a,b in zip(pts,list(pts)[1:])):box.label(text='锚点 X 必须从左到右递增',icon='ERROR')
    if not heading(box,wm,'qxstudio_handles','锚点与手柄 · '+str(len(pts))):return
    i=min(wm.qxstudio_point,len(pts))-1;pt=pts[i]
    row=box.row(align=True);row.prop(wm,'qxstudio_point',text='锚点')
    button(row,'','ADD_POINT','ADD')
    cut=row.row(align=True);cut.enabled=0<i<len(pts)-1;button(cut,'','DELETE_POINT','REMOVE')
    box.label(text='X %.4g    Y %.4g   ·   %d / %d'%((pt.co.x+160)/320*p['xspan'],(pt.co.y+100)/200,i+1,len(pts)))
    row=box.row(align=True);button(row,'直线','VECTOR','IPO_LINEAR');button(row,'平滑','SMOOTH','IPO_BEZIER')
    for code,title in [('co','锚点'),('handle_left','左柄'),('handle_right','右柄')]:
        row=box.row(align=True);row.label(text=title)
        if code!='co':
            row.enabled=getattr(pt,code+'_type') in ('FREE','ALIGNED')
        xy=getattr(pt,code)
        op=row.operator('qxstudio.coordinate',text='X %.4g    Y %.4g'%((xy.x+160)/320*p['xspan'],(xy.y+100)/200),icon='GREASEPENCIL')
        op.target=n.name;op.data_name=n.curve.name;op.index=i;op.part=code
    row=box.row(align=True)
    row.prop(pt,'handle_left_type',text='左');row.prop(pt,'handle_right_type',text='右')
    box.label(text='点击坐标精调，自由或对齐模式可编辑手柄')
# Read-only observations from local image tests. Never alter an OFX value,
# the node identity, or a render based on these advisory labels.
OBSERVATIONS={
 '86575ac85f0ab0a08e971212dfd6dca9406a2081bdb3a39a24f152d587a00df0':{
     **dict.fromkeys([59,60,61,62],('709 往返有舍入误差','本机测试峰值约 0.00318')),
     **dict.fromkeys([133,134],('默认会重写 Alpha','混合为零时仍请检查输出透明度')),
     246:('图像直通，跟踪结果由数值端口输出',)},
 '021662d55d30abb3e861fcbaf22e48e03081f6b0861474105cecbea3b01a5fdf':{
     2:('此旧版忽略混合，请用新版或外接混合',),
     **dict.fromkeys([25,26],('边缘结果写入 Alpha','混合为零时仍请检查输出透明度'))},
 '6a484405ed76f5edca508804edb448cc7416f30d6132f576fd14bc04950bbdfd':{
     0:('混合 0 全效果，1 恢复输入 RGB','原生 Alpha 为 1，可选沿用输入')}}
def observations(p):
    return OBSERVATIONS.get(INFO['sources'][p['source']]['sha'],{}).get(p['index'],())
def trace_device(st):
    # The SDK exposes the most recent package request, not the active node.
    message=st.get('message','')
    m=re.fullmatch(r'(\w+) WARNING OFX reuse (\d+)/(\d+) worker (\d+) child (\d+) (CPU|Identity|GPU|PluginGPU) (\d+) ns (\d+) in (\d+) out *(.*)',message)
    if not m or m[1] not in FX or st.get('fallback'):return None
    return dict(effect=FX[m[1]],section=int(m[2]),blocks=int(m[3]),worker=int(m[4]),child=int(m[5]),
                route=m[6],milliseconds=int(m[7])*1.e-6,inputs=int(m[8]),outputs=int(m[9]),renderer=m[10])
def draw_device(box,st):
    t=trace_device(st)
    box.label(text='整包最近请求    '+str(st.get('requests',0))+'     '+str(st.get('width',0))+' × '+str(st.get('height',0)))
    if st.get('gpu_staging'):box.label(text='合成器 GPU 已中转主存')
    if not t:
        box.label(text='SDK 计算路径   '+str(st.get('backend') or '—'))
        lines(box,st.get('message','') or '未启用逐次计时或尚无请求',34)
        return
    p=t['effect']
    box.label(text=p['label'],icon='NODE')
    if t['route']=='GPU':
        box.label(text='设备区间  %.3f ms    %d 入 %d 出'%(t['milliseconds'],t['inputs'],t['outputs']))
        lines(box,t['renderer'],33)
        box.label(text='共享区%s  ·  复用 %d 个设备资源'%('复用' if t['section'] else '新建',t['blocks']))
    elif t['route']=='PluginGPU':box.label(text='插件自管设备，宿主无法计时')
    else:box.label(text='图像直通' if t['route']=='Identity' else 'CPU 接口')
    box.label(text='Worker %d  ·  OFX %d'%(t['worker'],t['child']))
def draw_node(layout,wm,tree,n,p):
    box=layout.box()
    title=(p['zh']+' · ' if p['zh'] else '')+p['label']
    row=box.row(align=True)
    row.label(text=title,icon='NODE')
    button(row,'','FRAME','VIEWZOOM')
    box.label(text=('GPU · '+p['backend'] if p['gpu'] else 'CPU 接口')+'   /   '+INFO['sources'][p['source']]['name']+'    v'+'.'.join(map(str,p['version'])))
    if p.get('canvas'):
        box.label(text='生成器 · 无需图像输入' if p['canvas']==2 else '独立画幅 · 保留像素位置',icon='IMAGE_DATA')
        if p['canvas']==2:
            box.label(text='尺寸倍率以当前渲染分辨率为准')
        elif any(im['dt'] for im in p['images']):
            box.label(text='按需连接，缺失采样将报错',icon='TIME')
        if any(c['param']=='blackOutside' for c in p['controls']):
            box.label(text='黑边会在四周各增加一像素')
        if any(c['param']=='reformatType' for c in p['controls']):
            box.label(text='改尺寸时先选类型和调整方式')
    if p.get('private_device'):
        box.label(text='主存图像 · 插件自行调度设备',icon='INFO')
        box.label(text='运算方式由作者声明，无宿主 GPU 计时')
    peers=peer_modes(p)
    if peers:
        row=box.row(align=True)
        for other in peers:
            role='独立画幅' if other.get('canvas') else '原画幅' if p.get('canvas') else other['backend'].replace('OpenCL ','CL ')
            button(row,'复制为 '+role,'PEER','DUPLICATE',other['id'])
    for note in observations(p):box.label(text=note,icon='INFO')
    if not observations(p) and 'alpha_policy' in {c['id'] for c in p['controls']} and not p['uid'].startswith('com.OpenFXSample.'):
        box.label(text='原生输出可能改变 Alpha',icon='INFO')
    if p['group']=='Color/Transform':
        enc=next((ctl_socket(n,p,i)for i,c in enumerate(p['controls']) if c['id']=='encoding'),None)
        if enc and not enc.is_linked:
            detail=next((ctl_socket(n,p,i) for i,c in enumerate(p['controls']) if c['param']=='premult' and c['label']=='Unpremult'),None)
            if enc.default_value==1 and detail and not detail.is_linked and detail.default_value>.5:box.label(text='已去预乘两次，请检查通道设置',icon='ERROR')
            elif enc.default_value==2:box.label(text='原始数据输出，后续请检查预乘',icon='INFO')
    if p['legacy']:box.label(text='历史版本 · 用于兼容已有工程',icon='INFO')
    source=INFO['sources'][p['source']]
    if source.get('unavailable') or not Path(source['path']).is_file():
        box.label(text=source['name']+' 缺失或版本不符，保留节点与连线',icon='ERROR')
    row=box.row(align=True)
    button(row,'预览与手柄' if p['gizmo'] else '预览','VIEW','HIDE_OFF')
    if p['images']:button(row,'恢复效果' if n.mute else '旁路','BYPASS','RESTRICT_VIEW_ON' if n.mute else 'RESTRICT_VIEW_OFF')
    missing=[s.name for s,i in zip(n.inputs,p['images']) if i['required'] and not s.is_linked]
    if missing:box.label(text='待连接  '+'、'.join(missing[:2])+(' 等 %d 路'%len(missing) if len(missing)>2 else ''),icon='ERROR')
    if p.get('sequence'):
        box.label(text='连接一路图像序列，自动采样',icon='TIME')
        box.label(text=p['sequence'])
    elif p['continuous']:box.label(text='需要真实子帧，请按时间接线',icon='TIME')
    elif any(im.get('absolute') for im in p['images']):box.label(text='每个片段从 F1 顺序接入，最多 3 帧',icon='TIME')
    elif any(im['dt'] for im in p['images']):button(box,'从序列连接整数邻帧','NEIGHBORS','TIME')
    if p['gizmo'].get('type')=='translate':
        if n.mute or any(locked(socket(n,p,p['gizmo'][j])) for j in ('x','y')):box.label(text='位移受连线、动画或旁路保护',icon='LOCKED')
        else:box.label(text='在背景图拖动原生手柄',icon='GIZMO')
    if p['curve']:
        draw_curve(box,wm,n,p)
        if len(p['lanes'])>1:box.label(text='当前曲线应用于一个选定通道',icon='INFO')
    row=box.row(align=True)
    button(row,'精简','COMPACT','REMOVE');button(row,'全部端口','ALL','ADD')
    if p['gizmo'].get('type')=='translate':button(row,'归零','CENTER','PIVOT_CURSOR')
    button(row,'重置','RESET','LOOP_BACK')
    if p['controls'] and heading(layout,wm,'qxstudio_controls','参数  /  '+str(len(p['controls']))):
        if len(p['controls'])>7:layout.prop(wm,'qxstudio_find',text='',icon='VIEWZOOM',placeholder='筛选参数')
        query=wm.qxstudio_find.strip().casefold() if len(p['controls'])>7 else ''
        groups,unknown=visible_groups(n,p,query,wm.qxstudio_advanced)
        if unknown:layout.label(text='选项由连线控制，显示可用参数全集',icon='LINKED')
        if not groups:layout.label(text='没有匹配参数')
        if len(groups)>1 and not query:
            layout.prop(wm,'qxstudio_advanced',text='展开全部参数',toggle=True)
        for g,items in groups.items():
            visible=query or wm.qxstudio_advanced or len(p['controls'])<=7 or g=='Main' or ('Main' not in groups and g==next(iter(groups))) or wm.qxstudio_group==p['id']+'/'+g
            if g!='Main':
                title=tr(g)+'  ·  '+str(len(items))
                if query or wm.qxstudio_advanced or len(p['controls'])<=7 or ('Main' not in groups and g==next(iter(groups))):layout.label(text=title)
                else:button(layout,title,'GROUP','DISCLOSURE_TRI_DOWN' if visible else 'DISCLOSURE_TRI_RIGHT',g)
            if visible:
                for i,c,title in items:draw_control(layout,n,p,i,c,title)
    if heading(layout,wm,'qxstudio_details','端口与说明'):
        box=layout.box()
        lines(box,p['hint'],34)
        for i,im in enumerate(p['images']):
            s=n.inputs[i];row=box.row(align=True)
            row.label(text=s.name+('  ·  必接' if im['required'] else '')+('  ·  单通道' if im['ch']==1 else ''),icon='LINKED' if s.is_linked else 'UNLINKED')
            if not s.is_linked:button(row,'','PORT','HIDE_ON' if s.hide else 'HIDE_OFF',idx=i)
        if p['outputs']:box.label(text='附加分析输出  '+str(len(p['outputs']))+' 路')
        if p['omitted']:box.label(text='部分原插件内部控件未映射',icon='INFO')
        lines(box,p['uid'])
def draw_library(layout,wm):
    if not heading(layout,wm,'qxstudio_library','效果库  /  '+str(len(filter_fx(wm)))+' 项'):return
    missing=sum(bool(INFO['sources'][fx['source']].get('unavailable')) for fx in FX.values())
    if missing:layout.label(text=f'已隐藏 {missing} 项，详见计算诊断与本地依赖',icon='INFO')
    row=layout.row(align=True)
    row.prop(wm,'qxstudio_search',text='',icon='VIEWZOOM',placeholder='名称、类别或 OFX ID')
    button(row,'','CLEAR','LOOP_BACK')
    row=layout.row(align=True)
    row.prop(wm,'qxstudio_category',text='');row.prop(wm,'qxstudio_kind',text='')
    row=layout.row(align=True)
    row.prop(wm,'qxstudio_link',text='自动接线');row.prop(wm,'qxstudio_compact',text='精简');row.prop(wm,'qxstudio_legacy',text='旧版')
    items=filter_fx(wm)
    if not items:layout.label(text='没有匹配项');return
    pages=math.ceil(len(items)/PAGE);index=min(wm.qxstudio_page,pages-1)
    for p in items[PAGE*index:PAGE*(index+1)]:
        title=p['label']
        if p['zh']:title+=' · '+p['zh']
        if p['legacy']:title+='  v'+'.'.join(map(str,p['version']))
        icon='CURVE_DATA' if p['curve'] else 'GIZMO' if p['gizmo'] else 'SHADING_RENDERED' if p['gpu'] else 'ADD'
        button(layout,title,'ADD',icon,p['id'])
    row=layout.row(align=True)
    left=row.row(align=True);left.enabled=index>0;button(left,'','PREV','TRIA_LEFT')
    row.label(text='  %d 项    %d / %d'%(len(items),index+1,pages))
    right=row.row(align=True);right.enabled=index+1<pages;button(right,'','NEXT','TRIA_RIGHT')
class QXSTUDIO_PT_tools(Panel):
    bl_space_type='NODE_EDITOR'
    bl_region_type='UI'
    bl_category='OFX'
    bl_label='OFX Loader'
    @classmethod
    def poll(cls,ctx):return tree_of(ctx) is not None
    def draw(self,ctx):
        layout=self.layout;wm=ctx.window_manager;tree=tree_of(ctx)
        if not bpy.qcycles_nodes.is_trusted():
            layout.label(text='节点扩展已停用',icon='ERROR');return
        if not tree.is_editable:layout.label(text='只读节点树',icon='LOCKED');return
        n,p=selected(tree)
        if p:draw_node(layout,wm,tree,n,p)
        elif n:layout.label(text='节点版本不匹配，保留原图结构',icon='ERROR')
        if heading(layout,wm,'qxstudio_info','计算诊断与本地依赖'):
            box=layout.box()
            draw_device(box,bpy.qcycles_nodes.status(INFO['key']))
            box.label(text='子进程 60 秒，整包 70 秒')
            for s in INFO['sources']:
                box.label(text=s['name']+'   '+s['sha'][:10],icon='CHECKMARK' if not s.get('unavailable') and Path(s['path']).is_file() else 'ERROR')
            lines(box,INFO['key'])
        draw_library(layout,wm)
CLASSES=(QXSTUDIO_OT_coordinate,QXSTUDIO_OT_tool,QXSTUDIO_OT_choice,QXSTUDIO_PT_tools)
PROPS=[]
def bind_portable(root,info):
    """Materialize only the path table. The worker checks the binary pin again before loading."""
    import hashlib,struct,tempfile
    template=root/'loader.template'
    if not template.is_file():return  # Locally built packages use an absolute loader.dat.
    def sized(raw):return struct.pack('<I',len(raw))+raw
    def record(path,sha):
        raw=path.encode('utf-16le')
        if len(raw)>64000 or '\0' in path:raise ValueError('Invalid OFX path')
        return struct.pack('<I',len(raw)//2)+raw+bytes.fromhex(sha)
    sources=info['sources']
    header=sized(b'QXOFX2.8')+sized(info['key'].encode())+struct.pack('<I',len(sources))
    original=header+b''.join(record(s['path'],s['sha']) for s in sources)
    blob=template.read_bytes()
    if not blob.startswith(original):raise ValueError('OFX catalog and loader template do not match')
    for src in sources:
        if src.get('bundled'):
            path=(root/src['path']).resolve()
            if not path.is_relative_to(root) or path.suffix.lower()!='.ofx':
                raise ValueError('Invalid bundled OFX path')
            src['path']=str(path)
        else:
            path=Path(src['path'])
        if not path.is_absolute() or len(path.drive)!=2:
            raise ValueError('OFX Library requires a local Windows drive')
        try:
            with path.open('rb') as stream:
                src['unavailable']=hashlib.file_digest(stream,'sha256').hexdigest()!=src['sha']
        except OSError:
            src['unavailable']=True
    payload=header+b''.join(record(s['path'],s['sha']) for s in sources)+blob[len(original):]
    dest=root/'loader.dat'
    if dest.is_file() and dest.stat().st_size==len(payload) and dest.read_bytes()==payload:return
    # Other QCycles sessions may read this file. Never expose an incomplete table.
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=root,delete=False) as handle:
            temp=Path(handle.name)
            handle.write(payload)
        temp.replace(dest)
    except OSError as exc:
        if not dest.is_file() or dest.read_bytes()!=payload:
            raise RuntimeError('Install OFX Library in a writable local extension repository') from exc
    finally:
        if temp:temp.unlink(missing_ok=True)

def register():
    api=bpy.qcycles_nodes
    required={'curve_defaults_v1','socket_ui_v1','socket_schema_v1','worker_children_v1','worker_memory_v1','node_description_v1','label_translations_v1','resource_policy_v1','optional_timeout_v1','worker_warning_v1'}
    INFO.update(json.loads(Path(__file__).with_name('catalog.json').read_text('utf8')))
    FX.update({p['id']:p for p in INFO['fx']})
    if any(p.get('canvas') for p in FX.values()):required.add('image_domain_v1')
    if any(p.get('sequence') for p in FX.values()):required.add('sequence_samples_v1')
    if any(c.get('wire') for p in FX.values() for c in p['controls']):required.add('typed_inputs_v1')
    required.update(p['gizmo']['type']+'_v1' for p in FX.values() if p['gizmo'])
    if not api.is_trusted() or api.PROTOCOL!=1 or not required<=set(api.FEATURES):
        raise RuntimeError('请使用兼容的 QCycles SDK 并启用节点扩展。缺失能力 '+', '.join(sorted(required-set(api.FEATURES))))
    bind_portable(Path(__file__).resolve().parent,INFO)
    for p in FX.values():
        SEARCH[p['id']]=' '.join([p['label'],p['zh'],p['uid'],p['group'],CATS.get(p['cat'],''),INFO['sources'][p['source']]['name'],'gpu '+p['backend'] if p['gpu'] else 'cpu']).casefold()
        for i,c in enumerate(p['controls']):
            if c['options']:OPTIONS[p['id'],i]=[(str(j),tr(label) or '(空)',c['hint'] or label or '',j)for j,label in enumerate(c['options'])]
    QXSTUDIO_PT_tools.bl_label=INFO['title']
    api.register_node_module(__name__,__file__,curve_factories={
        p['id']:populate_curve for p in FX.values() if p['curve']})
    try:
        def prop(k,typ,**kw):
            field='qxstudio_'+k;setattr(WindowManager,field,typ(options={'SKIP_SAVE'},**kw));PROPS.append(field)
        prop('page',IntProperty,min=0);prop('point',IntProperty,min=1,max=1024,default=1)
        prop('search',StringProperty,update=first_page);prop('find',StringProperty);prop('group',StringProperty)
        prop('category',EnumProperty,items=[('ALL','全部类别','')]+[(c,CATS.get(c,c),'')for c in sorted(set(p['cat']for p in FX.values()))],update=first_page)
        prop('kind',EnumProperty,items=[('ALL','全部功能',''),('GPU','GPU 计算','仅 OFX 子进程使用 GPU 的节点'),('GIZMO','操控器',''),('TEMP','邻帧',''),('CANVAS','独立画幅',''),('ANALYSIS','分析输出','')],update=first_page)
        prop('legacy',BoolProperty,update=first_page)
        for k in ('link','compact','library','controls','info','advanced','handles','details'):prop(k,BoolProperty,default=k in ('link','compact','library','controls'))
        for cls in CLASSES:bpy.utils.register_class(cls)
    except Exception:
        unregister();raise
def unregister():
    for cls in reversed(CLASSES):
        if cls.is_registered:bpy.utils.unregister_class(cls)
    for k in PROPS:
        if hasattr(WindowManager,k):delattr(WindowManager,k)
    PROPS.clear();bpy.qcycles_nodes.unregister_node_module(__name__)
    FX.clear();INFO.clear();OPTIONS.clear();SEARCH.clear()
