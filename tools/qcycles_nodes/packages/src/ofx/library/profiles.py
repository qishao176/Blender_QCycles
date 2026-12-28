# SPDX-License-Identifier: GPL-3.0-or-later
"""Descriptor to Wire 1 adapter. Names and versions are stable across rescans.
OFX-specific UI hints change the initial composition, never replace an effect's render."""
import re,hashlib,math,collections,json
from pathlib import Path
UI_FILE=Path(__file__).with_name('reactive.json')
REACTIVE=json.loads(UI_FILE.read_text('utf8')) if UI_FILE.is_file() else {}
GPU_NAMES={'ACES':'ACES 色彩管理','ChannelBox':'通道工具','Convolution':'卷积滤镜','FilmGrade':'胶片调色','FreqEQ':'频率均衡','FreqSep':'高低频分离','HueConverge':'色相收敛','Matrix':'通道矩阵','Qualifier':'限定器','Replace':'颜色替换','ResolveMath':'表达式','ResolveMathxtra':'扩展表达式','Scan':'取样分析','SoftClip':'柔和裁切','VideoGrade':'视频调色','GPUGain':'增益校准'}
def organize(p,sha):
    # Stable sockets first. UI group and ordinary presentation changes never
    # rewrite a link or change the plug-in's parameter identifier.
    if p['uid'].startswith(('BaldavengerOFX.','com.OpenFXSample.')):
        p['zh']=GPU_NAMES.get(p['uid'].split('.')[-1].removesuffix('Plugin'),p['zh'])
        picker={'exposure','temp','tint','hue','sat','expswatch','contswatch','satswatch','exp','cont','h_input','h_lmt','h_odt','k_idt','scale','scalecomponents','choice','channelbox','convolutionfilter','adjust1','adjust2','adjust3','gang','gang1','gang2','colourspace','contrast','display','outputalpha','sample','mix','srccolour','dstcolour','huerotation','displayalpha','whitebalance','sourcelog','highlight','scalea','matrixr','matrixg','matrixb','scalerr','scalerg','param1','param2','texture','blend','eq1','eq2','eq3'}
        selected=0
        for c in p['controls']:
            n=c['param'].casefold()
            if n in picker and selected<7 and 'export' not in c['group'].lower():
                c['group']='Main';selected+=1
            elif c['group']=='Other' and re.fullmatch(r'(gain|lift|offset|gamma)[rgb]',n):c['group']='Channel grade'
        if not selected:
            for c in p['controls'][1:6]:
                if 'export' not in c['group'].lower():c['group']='Main'
    if sha in REACTIVE and REACTIVE[sha]['mode']==p['mode'] and REACTIVE[sha]['uid']==p['uid']:
        p['reactive']=REACTIVE[sha]
    if p.get('reactive'):
        for c in p['controls']:
            n=c['param']
            if re.fullmatch(r'Row[123]',n):c['group']='Kernel rows'
            if any(n in delta and delta[n][1]!=c['label'] for conditions,delta in p['reactive']['cases']):
                c['socket_label']=label(re.sub('([a-z])([A-Z0-9])',r'\1 \2',n))
        targets={c['param'] for c in p['controls']}
        switches={n for conditions,delta in p['reactive']['cases'] for n in conditions}
        if not switches<=targets:raise ValueError('缺少动态参数选择器')
    return p
from scan import KNOWN,MISC,SHADER,CIMG,API_NAMES
from programs import UNIFORMS,named_programs,link_params
def label(t):
    s=' '.join(''.join(c if c.isprintable() and c not in '/\\' else ' ' for c in t).split())
    return s.encode()[:62].decode('utf8','ignore').strip() if s not in ('','.','..') else 'OFX'
def sid(value,used):
    s=re.sub('[^a-z0-9_]+','_',value.lower()).strip('_')
    if not s or not s[0].isalpha():s='p_'+s
    if s in used or len(s)>37:s=s[:26]+'_'+hashlib.sha256(value.encode()).hexdigest()[:9]
    if s in used:raise ValueError('duplicate socket '+value)
    used.add(s);return s
def ftag(r):
    return 'e'+hashlib.sha256((r['uid']+'@'+'.'.join(map(str,r['version']))).encode()).hexdigest()[:15]
def clean_hint(s):return ' '.join(''.join(c if c.isprintable() else ' ' for c in s).split())
ZH={'Transform':'变换','TransformMasked':'带遮罩变换','FrameBlend':'帧混合','Grade':'调色','Glint':'星芒','ColorLookup':'颜色曲线','HueCorrect':'色相校正','HueKeyer':'色相抠像','LensDistortion':'镜头畸变','Keyer':'亮度抠像','Mirror':'镜像','Clamp':'限幅','Add':'加色','Multiply':'乘色','Invert':'反相','Saturation':'饱和度','Gamma':'伽马','Threshold':'阈值','ColorCorrect':'颜色校正','ChromaKeyer':'色度抠像','Retime':'变速','TimeBlur':'时间模糊','FrameHold':'定帧','timeOffset':'时间偏移','TrackerPM':'点跟踪','Merge':'合并','Reformat':'重设画幅','CImgBlur':'模糊','CImgBloom':'辉光','CImgChromaBlur':'色度模糊','CImgDenoise':'降噪','CImgSharpen':'锐化','CImgExpression':'表达式','Rectangle':'矩形','Crop':'裁剪','CornerPin':'四角定位','CheckerBoard':'棋盘格','Radial':'径向渐变','Ramp':'渐变','Solid':'纯色','Constant':'常量色','Dissolve':'叠化','ImageStatistics':'图像统计','Crosstalk':'通道串扰','Shadertoy':'着色器','Anaglyph':'红青立体','anaglyph':'红青立体','sideBySide':'并排立体','mixViews':'混合视图','oneView':'选择视图','MatchGrade':'色彩匹配','SlitScan':'狭缝扫描','Noise':'噪波','Switch':'切换','Blur':'模糊'}
CATS={'Image':'图像','Views':'视图','Color':'颜色','Filter':'滤镜','Transform':'变换','Merge':'合并','Keyer':'抠像','Draw':'绘制','Time':'时间','Other':'其他','Channel':'通道'}
ZH.update({'Sampler':'像素取样','ColorBars':'彩条','ColorWheel':'色轮','MergeRoto':'遮罩合并','LayerRename':'图层改名','LayerContactSheetOFX':'图层拼图','ContactSheetOFX':'接触印样','AdjustRoD':'扩展边界','ColorMatrix':'颜色矩阵','ColorSuppress':'颜色抑制','FrameRange':'帧范围','AppendClip':'拼接片段','TimeDissolve':'时间叠化','Deinterlace':'去隔行','DirBlur':'方向模糊','GodRays':'放射光','Sparkles':'闪光','Flare':'耀斑','Position':'位置','PIK':'色键','joinViews':'合并视图','STMap':'贴图变形','Roto':'描绘','Grain':'颗粒','WhiteBalance':'白平衡','Unpremult':'取消预乘','Premult':'预乘','Shuffle':'通道重排','Copy':'通道复制','switch':'切换','VectorBlur':'矢量模糊','ScreenKeyer':'屏幕抠像','DenoiseSharpen':'降噪锐化','CImgBilateral':'双边滤波','CImgDilate':'膨胀','CImgErode':'腐蚀','EdgeDetect':'查找边缘','CImgMedian':'中值','CImgDefocus':'散焦','CImgZDefocus':'深度散焦','Inpaint':'修复','CImgNoise':'噪声','CImgEqualize':'均衡化','CImgSmooth':'平滑','CImgConvolve':'卷积','CImgPlasma':'等离子','Card3D':'三维卡片','NoOp':'直通','AddMix':'相加混合','KeyMix':'抠像混合'})
PRIORITY=['translate','transformTranslate','scale','rotate','center','mix','operation','value','multiply','gamma','offset','saturation','k1','k2','size','radius','length','amount','intensity','exposure','filter','strength','decay','frameRange','division','shutter','timeOffset','firstFrame','speed','tolerance','softness','color','direction','flop','flip','minimum','maximum','output','show']
def presets(sha,r):
    fields=r['fields']
    if 'param1' in fields and 'expr1' in fields and all(fields.get(k,{}).get('type')=='String' for k in ('red','green','blue')):
        return {'插件默认':{},'RGB × Param1':{'red':'r*param1','green':'g*param1','blue':'b*param1'},
                'RGB 平方':{'red':'r*r','green':'g*g','blue':'b*b'},
                '通道轮换':{'red':'g','green':'b','blue':'r'},
                '负片':{'red':'1-r','green':'1-g','blue':'1-b'}}

    if sha==MISC and {'find','replace','renameColor'}<=r['fields'].keys():
        return {'保留原名':{},'Diffuse → Beauty':{'find':'Diffuse','replace':'Beauty'},
                'Specular → Reflection':{'find':'Specular','replace':'Reflection'}}
    if sha==SHADER and 'imageShaderSource' in r['fields']:
        colors={'插件默认':None,'HDR 调色测试':'vec4(0.5*a.r+0.125*a.a,a.g*1.5,a.b*-0.25,a.a)',
                '通道轮换':'a.gbra','高光反差':'vec4(a.rgb*1.25-a.a*0.125,a.a)',
                '亮度灰阶':'vec4(vec3(dot(a.rgb,vec3(0.2126,0.7152,0.0722))),a.a)',
                '预乘反相':'vec4(vec3(a.a)-a.rgb,a.a)',
                '双图叠加':'a+(1.-a.a)*texture2D(iChannel1,t)',
                '径向衰减':'vec4(a.rgb*(1.-smoothstep(.25,.73,distance(t,vec2(.5)))),a.a)'}
        return {k:({} if not v else {'imageShaderSource':'void mainImage(out vec4 c, in vec2 uv) {vec2 t=uv/iResolution.xy; vec4 a=texture2D(iChannel0,t); c='+v+';}'}) for k,v in colors.items()}|named_programs()
    if sha==CIMG and 'expression' in r['fields']:
        return {'插件默认':{},'RGB × 0.5':{'expression':'c==3?i:i*0.5'},'RGB 平方':{'expression':'c==3?i:i*i'},'RGB 绝对值':{'expression':'c==3?i:abs(i)'},'RGBA × 0.5':{'expression':'i*0.5'},'RGBA 平方':{'expression':'i*i'}}
    return {}
def planes(r,name,ofxmisc):
    slots=[s for s in r['slots'] if s['name']!='Output']
    if not slots:slots=[dict(name='$canvas',label='Canvas',ch=4,optional=True,temporal=False)]
    def order(s):
        k=s['name']
        return (0 if k=='Source' else 1 if k=='B' else 2 if k in ('Left','A') else 3 if s['ch']==4 else 4,int(k) if k.isdigit() else 0,k)
    slots.sort(key=order)
    ret=[];time=1;last=1
    for j,s in enumerate(slots):
        k=s['name'];stereo=r['view'] and k=='Source'
        times=[0]
        absolute=ofxmisc and name=='AppendClip'
        if absolute:times=[0,1,2]
        elif ofxmisc and name=='FrameRange':times=[0,-1,1,-2,2,-3,3]
        elif ofxmisc and name=='ContactSheetOFX' and k=='Source':times=[0,-1,1,-2,2]
        elif s['temporal']:
            if ofxmisc and name=='TimeBlur':times=[round(i*.05,2) for i in range(10)]
            elif ofxmisc and name=='SlitScan':times=list(range(0,-11,-1))
            elif ofxmisc and name=='TrackerPM':times=[0,-1]
            elif ofxmisc and name in ('FrameBlend','FrameHold'):times=list(range(0,-6,-1))
            elif ofxmisc and name=='Deinterlace':times=[0,-1,1]
            else:times=[0,-1,1,-2,2,-3,3]
        time=max(time,int(1-min(times)))
        last=max(last,1+math.ceil(max(times)))
        for v in range(2 if stereo else 1):
            for dt in times:
                title=('Image' if k=='Source' else 'Canvas' if k=='$canvas' else k)
                if k=='Source' and any(x['name']=='A' for x in slots):title='B · Source'
                if stereo:title='Right' if v else 'Left'
                if absolute:title+='  F'+str(dt+1)
                elif len(times)>1:title+='  T'+(f'{dt:+g}' if dt else '')
                required=not s['optional'] or j==0
                if name in ('PIK',) and k=='C' and ofxmisc:required=True
                if dt and name not in ('TrackerPM','Deinterlace','TimeBlur','SlitScan','FrameBlend'):required=False
                if dt and s['optional']:required=False
                ret.append(dict(clip=k,label=label(title),ch=s['ch'],dt=dt,required=required,view=v,absolute=absolute))
    if ofxmisc and name in ('LayerContactSheetOFX','LayerRename','MergeRoto'):
        if name=='MergeRoto':
            for slot in ret:
                if slot['clip']=='Mask':
                    slot.update(clip='Mask::RotoMask',label='Mix · RotoMask')
        named=[('Source','Diffuse',4),('Source','Specular',4)] if name!='MergeRoto' else [('A','RotoMask',1),('Source','RotoMask',1)]
        for k,plane,width in named:
            title=plane if width==4 else ('B' if k=='Source' else k)+' · '+plane
            ret.append(dict(clip=k+'::'+plane,label=title,ch=width,dt=0,required=False,view=0))
    return ret,time,time+last-1
def profile(r,source,sha,gpu=None,multiple=False):
    if not r['ok']:raise ValueError(r['why'])
    if gpu is None:gpu=r['gpu']
    name=r['uid'].split('.')[-1].removesuffix('Plugin')
    title=r['title'].removesuffix('OFX')
    if sha==CIMG:title='CImg '+title.removeprefix('CImg').removesuffix('CImg').strip()
    if name.startswith('Merge') and name!='Merge':title='Merge '+title
    mode=r.get('mode',1) if gpu else 0
    mode_suffix=['_cpu' if (multiple or r['gpu'] or sha==SHADER) else '','' if sha==SHADER else '_gl','_cuda','_clbuf','_climg','_device'][mode]
    if gpu or multiple or sha==SHADER:title+=' · '+(['CPU','GL','CUDA','CL Buffer','CL Image','GPU 自管'][mode])
    ofxmisc=sha==MISC
    images,frame,last=planes(r,name,ofxmisc)
    dynamic=REACTIVE.get(sha,{})
    if dynamic.get('uid')!=r['uid'] or dynamic.get('mode')!=mode:dynamic={}
    unlocked={n for conditions,delta in dynamic.get('cases',[]) for n,(enabled,title) in delta.items() if enabled}
    fields=r['fields'];cat=label(r['category'].split('/')[0]);used={'result'}
    p=dict(id=ftag(r)+mode_suffix,mode=mode,backend=API_NAMES[mode],label=label(title),zh=ZH.get(name,''),cat=cat,group=r['category'],
           uid=r['uid'],index=r['index'],source=source,version=r['version'],old=r['obsolete'],identity=r['identity'],gpu=gpu,frame=frame,last=last,
           views=2 if r['view'] else 1,continuous=any(i['dt']%1!=0 for i in images),hint=clean_hint(r['description'])[:220],
           images=images,controls=[],outputs=[],curve='',lanes=[],xspan=1,button='',presets=[],values={},gizmo={},omitted={})
    for j,img in enumerate(images):
        img['id']=sid('image' if not j else 'in_'+img['clip']+('_right' if img['view'] else '')+(('_p' if img['dt']>0 else '_m')+str(round(abs(img['dt'])*100)) if img['dt'] else ''),used)
    def ctl(ident,title,kind,d,lo,hi,mode,target,options=(),offset=0,ref=None,group='Main',hint='',wide=1):
        idx=sid(ident,used)
        p['controls'].append(dict(id=idx,label=label(title),kind=kind,d=d,lo=lo,hi=hi,mode=mode,param=target,options=options,offset=offset,ref=ref if ref is not None else 0,group=clean_hint(group) or 'Main',hint=clean_hint(hint)[:200],width=wide))
        return idx
    for n,d in fields.items():
        if d['curve'] and any(len(c[1])>=2 for c in d['curve']):
            if p['curve']:raise ValueError('more than one parametric curve parameter')
            p['curve']=n;p['lanes']=d['curve']
            p['xspan']=max(1,max(x for lane in d['curve'] for x,y in lane[1]))
            ctl('curve_channel','Curve channel','Choice',0,0,len(d['curve'])-1,4,'$curve',[c[0] or 'Curve '+str(j) for j,c in enumerate(d['curve'])])
            p['gizmo']=dict(type='curve_2d')
    if ofxmisc and name in ('sideBySide','Reformat','Crop','AdjustRoD','LayerContactSheetOFX','ContactSheetOFX'):
        ctl('canvas_mode','Canvas','Choice',int(name=='sideBySide'),0,2,9,'$canvas',['保持画布','铺满输出','等比完整显示'],hint='先让 OFX 渲染真实边界，再回到合成画布。等比模式用透明边填充。')
    if ofxmisc and name=='ColorBars' and r['version'][0]>=2:
        ctl('opaque_rgb','Opaque RGB','Boolean',1,0,1,10,'$rgb',hint='此版本的 RGBA 色条 Alpha 为零。选 RGB 输出可得到不透明色条。')
    if ofxmisc and name=='LayerRename':
        ctl('output_layer','Output layer','Choice',0,0,2,11,'$layer',['Color','附加层 1','附加层 2'],hint='按 OFX 声明的输出顺序投影单层。仅连接一个附加层时请选 1。')
    if r['view'] and r['invariant']!=2:ctl('render_view','Output view','Choice',0,0,1,5,'$eye',['Left','Right'])
    if sha not in KNOWN.values() and len(images)==1 and images[0]['ch']==4 and images[0]['clip']=='Source' and not r['identity']:
        ctl('alpha_policy','Alpha policy','Choice',0,0,2,13,'$alpha',['插件原生结果','沿用输入 Alpha','直通 RGB 运算并重新预乘'],
            hint='原生模式遵从插件。沿用模式仅替换 Alpha。直通模式先去预乘，将不透明 RGB 送入插件，再以原 Alpha 预乘，零透明处 RGB 置零。抠像请用原生模式。')
    # The SDK transports premultiplied colors, not arbitrary straight color
    # samples. For color-space transforms we can do the whole operation (Mix
    # and optional Mask included) on straight samples. Keep an explicit raw
    # output option for intermediate, non-color data.
    if mode==5:p['private_device']=True
    transform=(ofxmisc and r['category']=='Color/Transform')
    if (transform or (sha in (MISC,CIMG) and (r['alpha']=='OfxImageAlphaUnPremultiplied' or cat=='Color'))) and images[0]['clip']=='Source' and images[0]['ch']==4 and all(im['ch']==1 for im in images[1:]) and not gpu and not r['identity']:
        ctl('encoding','Color samples','Choice',int(transform),0,2,14,'$encoding',
            ['预乘输入 · 正常输出','先去预乘 · 返回预乘','预乘输入 · 保留原始数据'],
            hint='颜色变换默认在直通 RGB 上计算并按 OFX 输出声明还原预乘。透明处 RGB 置零。原始数据模式仅适合中间通道，不自动乘 Alpha。避免与插件内部去预乘叠加。',group='Channels')
    pre=presets(sha,r)
    if pre:
        ctl('program','Program','Choice',0,0,len(pre)-1,6,'$text',list(pre))
        p['presets']=list(pre.values())
        if sha==SHADER:
            p['program_fields']=[]
            for item in p['presets']:
                p['program_fields'].append([k for k,*_ in UNIFORMS if k in item.get('imageShaderSource','')])
                item.update(link_params(p))
            p['values']['paramCount']=[len(UNIFORMS)]
            for j,(key,title,default,lo,hi,hint) in enumerate(UNIFORMS):
                param='paramValueFloat'+str(j)
                p['values']['paramType'+str(j)]=[fields['paramType'+str(j)]['options'].index('float')]
                p['values'][param]=[default]
                ctl(key,title,'Double',default,lo,hi,0,param,hint=hint)
                p['controls'][-1]['uniform']=key
    if cat in ('Draw','Image','Time') or r['temporal'] or sha==SHADER or name=='TimeDissolve':
        ctl('local_time','Local frame','Integer',frame,frame,100000,7,'$frame',hint='整数采样时刻。相邻帧插槽随它一起平移，可设置关键帧或驱动。')
    if r['identity'] and 'trackNext' in fields:
        p['button']='trackNext'
        for nm,k,j in [('Center X','center',0),('Center Y','center',1),('Score','correlation',0)]:
            p['outputs'].append(dict(id=sid('tracked_'+nm,used),label=nm,param=k,component=j))
    if ofxmisc and 'analyzeFrame' in fields and 'statMean' in fields:
        p['button']='analyzeFrame'
        for k in ('statMean','statMin','statMax'):
            for j,ch in enumerate('RGBA'):
                p['outputs'].append(dict(id=sid(k+'_'+ch,used),label=k[4:]+' '+ch,param=k,component=j))
    if ofxmisc and 'analyzeRefFrames' in fields:
        p['button']='analyzeRefFrames'
        ctl('analyse','Analyze inputs','Boolean',0,0,1,8,'$press',hint='每次执行重新计算两张图像的匹配，不写文件。')
    if ofxmisc and 'sampleCurrent' in fields:
        p['button']='sampleCurrent'
        ctl('sample_x','Position','Double',.5,0,1,12,'$sample',hint='沿 OFX 实际采样行按归一化位置读取 RGB 曲线。')
        for j,ch in enumerate('RGB'):
            p['outputs'].append(dict(id=sid('sample_'+ch,used),label='Sample '+ch,param='samples',component=j))
    def key(n):
        return (PRIORITY.index(n) if n in PRIORITY else 90 if n.startswith(('Natron','premult','mask','AChannels','BChannels','OutputChannels')) else 60,fields[n]['order'])
    handles=[]
    for n in sorted(fields,key=key):
        f=fields[n];kind=f['type'];values=f['v']
        if sha==CIMG and 'expression' in fields and n.startswith('NatronOfxParamProcess'):
            p['omitted'][n]='program controls all channels';continue
        if not values:
            if kind not in ('Page','Group','Parametric') and n!=p['button']:p['omitted'][n]=kind
            continue
        if (f['secret'] and n not in unlocked) or n in {'hidpi','interactive','NatronParamFormatChoice','NatronParamFormatSize','NatronParamFormatPar','outputComponents','cpuDriver','paramCount','correlation','transformInteractOpen','frameRangeFromSource','infinite','autoUpdate','extent','srcClipChanged','defaultsNormalisedGenerator'} or re.search('interactOpen|Changed$|initialised$',n,re.I) or (sha in KNOWN.values() and re.search('gpu|opencl|cuda',n,re.I)) or (sha==SHADER and n.startswith(('param','startDate','autoParams','imageShader'))) or (p['button']=='analyzeFrame' and n.startswith(('stat','minLumaPix','maxLumaPix','autoCrop'))):
            p['omitted'][n]='host' if not f['secret'] else 'hidden'
            continue
        if kind=='Choice' and not f['options']:
            p['omitted'][n]='dynamic choice';continue
        options=f['options'];base=[v[1] for v in values]
        mode=1 if kind.startswith('Integer') or kind in ('Boolean','Choice','ViewChooser','ViewPair') else 0
        if f['norm']:mode=3 if f['units'].endswith('Absolute') else 2
        display=f['label'] or n
        if n=='translate':display='Move'
        if kind in ('ViewChooser','ViewPair'):kind='Choice';options=['Left','Right']
        if ofxmisc and name=='FrameHold' and n=='firstFrame':base=[frame]
        if ofxmisc and name=='FrameRange' and n=='frameRange':base=[1,last]
        if ofxmisc and n=='resolution' and name in ('ContactSheetOFX','LayerContactSheetOFX'):
            base=[1,1];mode=2;kind='Double2D';display='Canvas factor'
        if any(not math.isfinite(x) or abs(x)>1.e7 for x in base):
            p['omitted'][n]='out of wire range';continue
        if n.startswith('NatronOfxParamProcess'):display='Process '+n[-1]
        if ofxmisc and f['units']=='XYAbsolute' and len(values)==2 and not f['norm'] and n in ('position','sampler','center','target','point0','point1','p0','p1'):
            # Adapt absolute presets made for a specific project size to the actual canvas.
            mode=3
            base=[.75,.5] if n=='target' else [.5,.25] if n in ('point0','p0') else [.5,.75] if n in ('point1','p1') else [.5,.5]
        if len(values)==2 and mode==3 and f['units']=='XYAbsolute':
            if n.lower().endswith('translate') or all(x==.5 for x in base):handles.append((0 if n.lower().endswith('translate') else 1,n))
        group=fields.get(f['group'],{}).get('label',f['group'])
        if group and 'export' in group.casefold() and r['uid'].startswith('BaldavengerOFX.'):
            p['omitted'][n]='export disabled';continue
        if not group:
            if n.startswith(('Natron','AChannels','BChannels','OutputChannels','premult','mask')):group='Channels'
            elif n not in PRIORITY:group='Other'
        if not f['enabled'] and not group:group='Other'
        p['values'][n]=base[:]
        wide=4 if kind=='RGBA' else 3 if kind in ('RGB','Double3D') else 1
        def limits(j):
            ax,df,l,h,dl,dh=values[j];v=base[j]
            if kind=='Boolean':l,h=0,1
            if kind=='Choice':l,h=0,len(options)-1
            if mode==3:v=0;l,h=-100000,100000
            if mode==2:l,h=max(0,l) if n in ('size','resolution') else -100,100
            if n=='resolution' and mode==2:l=.001
            if n=='division':h=min(256,h)
            if n in ('iterations','repeat','steps','pitieIterations'):h=min(h,1024)
            l=min(v,max(-1.e7,l));h=max(v,min(1.e7,h))
            return v,l,h
        if wide>1:
            v,l,h=[list(z) for z in zip(*(limits(j) for j in range(wide)))]
            if wide==4 and min(l)<0:
                # Color socket defaults are clamped to positive values by RNA.
                # OFX signed colour coefficients must round-trip negative numbers.
                ctl('p_'+n,display,'RGB',v[:3],l[:3],h[:3],mode,n,options,ref=[0]*3,group=group,hint=f['hint'],wide=3)
                ctl('p_'+n+'_a',display+' A','Double',v[3],l[3],h[3],mode,n,options,offset=3,group=group,hint=f['hint'])
            else:ctl('p_'+n,display,kind,v,l,h,mode,n,options,ref=[0]*wide,group=group,hint=f['hint'],wide=wide)
        else:
            for j,entry in enumerate(values):
                axis=entry[0] or 'XYZW'[j]
                suffix=(' '+axis) if len(values)>1 else ''
                v,l,h=limits(j)
                title2=display+suffix+(' Δpx' if mode==3 else ' ×' if mode==2 else '')
                ctl('p_'+n+('_'+'xyzw'[j] if len(values)>1 else ''),title2,kind,v,l,h,mode,n,options,j,base[j] if mode==3 else 0,group,f['hint'])
    if handles and not p['gizmo'] and images[0]['ch']==4:
        n=min(handles)[1]
        x,y=[c['id'] for c in p['controls'] if c['param']==n]
        p['gizmo']=dict(type='translate',image='image',x=x,y=y)
    return organize(p,sha)
