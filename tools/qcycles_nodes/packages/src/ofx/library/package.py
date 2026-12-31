# SPDX-License-Identifier: GPL-3.0-or-later
from profiles import *
from programs import add_custom
from scan import ROOT,locate,scan,local_sources,curate
from pathlib import Path
import json,struct,zipfile,argparse
VER='2.0.0'
BINDING_VERSION='QXOFX2.8'
PACKAGE='qx_ofx_library'
KEY=PACKAGE+'@'+VER
def compact(obj):return json.dumps(obj,separators=(',',':'),ensure_ascii=False,allow_nan=False)
def encode(info):
    def u(i):return struct.pack('<I',int(i))
    def d(v):return struct.pack('<d',v)
    def s(text):
        raw=text.encode();return u(len(raw))+raw
    buf=bytearray(s(BINDING_VERSION)+s(info['key'])+u(len(info['sources'])))
    for binary in info['sources']:
        path=binary['path'].encode('utf-16le')
        buf+=u(len(path)//2)+path+bytes.fromhex(binary['sha'])
    buf+=u(len(info['fx']))
    for p in info['fx']:
        buf+=s(p['id'])+s(p['uid'])
        for k in (p['source'],p['index'],*p['version'],p['frame'],p['last'],p['views'],p['mode'],p['identity'],p['continuous'],p.get('canvas',0)):buf+=u(k)
        buf+=s(p['curve'])+d(p['xspan'])+s(p['button'])
        buf+=u(len(p['images']))
        for c in p['images']:buf+=s(c['id'])+s(c['clip'])+u(c['ch'])+u(c['view'])+u(c['required'])+d(c['dt'])+u(c.get('absolute',False))
        buf+=u(len(p['values']))
        for k,v in p['values'].items():buf+=s(k)+u(len(v))+b''.join(map(d,v))
        buf+=u(len(p['controls']))
        for c in p['controls']:
            buf+=s(c['id'])+s(c['param'])+u(c['width'])+u(c['offset'])+u(c['mode'])
            if p.get('canvas'):buf+=u(c.get('wire',0))
            for i in range(c['width']):
                for k in ('lo','hi','ref'):buf+=d(c[k] if c['width']==1 else c[k][i])
        buf+=u(len(p['outputs']))
        for a in p['outputs']:buf+=s(a['id'])+s(a['param'])+u(a['component'])
        buf+=u(len(p['presets']))
        for presets in p['presets']:
            buf+=u(len(presets))
            for k,v in presets.items():buf+=s(k)+s(v)
    return buf
def socket(port,width,shape='SINGLE'):
    result=dict(id=port['id'],name=port.get('socket_label',port['label']),type='NodeSocket'+{1:'Float',3:'Vector',4:'Color'}[width],structure=shape)
    if 'd' in port:
        d=port['d']
        if d!=0 and d!=[0]*width:result['default']=d
    return result
def schema(p):
    inputs=[socket(i,i['ch'],'DYNAMIC') for i in p['images']]
    inputs.extend(socket(c,c['width']) for c in p['controls'])
    out=dict(id='result',name='Image',type='NodeSocketColor',structure='DYNAMIC')
    if p.get('canvas'):out['structure']='CANVAS'
    elif p['images'][0]['ch']==4:out['mute']=p['images'][0]['id']
    return dict(version=1,tree='CompositorNodeTree',inputs=inputs,outputs=[out]+[socket(o,1) for o in p['outputs']])
def manifest(name,title):
    return f'''schema_version = "1.0.0"
id = "{name}"
version = "2.1.1"
name = "{title}"
tagline = "Run trusted local OpenFX effects in separate processes"
maintainer = "QCycles OFX Lab"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-3.0-or-later"]
platforms = ["windows-x64"]
'''
def describe(data,selected=None,missing_test=False,custom=None):
    sources=[];fx=[]
    for j,b in enumerate(data):
        path,sha=locate(b['path'])
        if sha!=b['sha']:raise ValueError('扫描后文件已变更')
        if missing_test and j==0:path=ROOT/'absent'/path.name
        sources.append(dict(path=str(path),sha=sha,name=path.stem))
        for r in b['rows']:
            if selected is not None and (j,r['index']) not in selected:continue
            if not r['ok']:
                if selected is not None:raise ValueError(r['why'])
                continue
            variants=r.get('variants',[r])
            nodes=[profile(v,j,sha,multiple=len(variants)>1) for v in variants]
            if 'variants' not in r and r['gpu'] and r.get('cpu'):raise ValueError('请以新版重新扫描多后端插件。')
            for p in nodes:
                if custom and sha==SHADER:
                    ctl=next(c for c in p['controls'] if c['param']=='$text')
                    for title,glsl in custom.items():
                        src=glsl.encode()
                        if not (0<len(src)<=65536) or b'\0' in src or not title.strip() or len(ctl['options'])>=64:raise ValueError('无效的着色器预设')
                        ctl['options'].append(label(title));add_custom(p,{'imageShaderSource':glsl})
                        ctl['hi']+=1
                fx.append(p)
    if not fx or len({p['id'] for p in fx})!=len(fx):raise ValueError('请确认效果不为空，且没有重复的 ID 和版本')
    if selected is not None and len({(p['source'],p['index']) for p in fx})!=len(selected):raise ValueError('有项目未能生成')
    pins=local_sources()
    official=selected is None and not custom and len(pins)==19 and [s['sha']for s in sources]==[r['sha'] for r in pins]
    if official:
        counts=collections.Counter((p['source'],p['mode']) for p in fx)
        if len(fx)!=344 or any(counts[j,m] != (255 if j==0 else 68 if j==1 else 1) for j,pin in enumerate(pins) for m in pin['modes']):
            raise ValueError('缺少本机完整库所需的设备路径。请选择子集并生成独立 ZIP。')
    latest={p['uid']:max(q['version'] for q in fx if q['uid']==p['uid']) for p in fx}
    for p in fx:p['legacy']=p['version']!=latest[p['uid']]
    tag=hashlib.sha256(compact([[s['sha'] for s in sources],fx]).encode()).hexdigest()[:10]
    name=PACKAGE if official else 'qx_ofx_'+tag
    title='OFX Library' if official else 'OFX '+tag[:6]
    return dict(key=name+'@'+VER,title=title,sources=sources,fx=fx,tag=tag)
def descriptor(info):
    name=info['key'].split('@')[0]
    spec=dict(id=name,version=VER,protocol=1,platform='windows-x64',worker='worker.exe',dependencies={},budget_mb=2688,
        worker_memory_mb=3072,max_children=4,timeout_ms=70000,menu_label=info['title'],nodes=[])
    tr={};labels=collections.Counter(p['label'].lower() for p in info['fx'] if not p['legacy'])
    for p in info['fx']:
        base=p['label']
        if labels[base.lower()]>1:base+=' '+p['uid'].split('.')[-1].removesuffix('Plugin')[:21]
        if p['legacy']:base+=' v'+'.'.join(map(str,p['version']))
        sub=(['Legacy'] if p['legacy'] else [])+[label(k) for k in p['group'].split('/') if k][:3]
        if p['cat'] in CATS:tr[p['cat']]=CATS[p['cat']]
        if not sub:sub=['Other']
        node=dict(id=p['id'],label=label(base),description=clean_hint(p['uid']+'   '+p['hint'])[:240].strip(),
                  submenu=sub,compute='gpu' if p['gpu'] else 'cpu',gpu_compositor='stage',schema=schema(p))
        if p['gizmo']:node['gizmo']=p['gizmo']
        if p['zh'] and not p['legacy'] and not p['id'].endswith('_cpu'):tr[node['label']]=label(base+' · '+p['zh'])
        spec['nodes'].append(node)
    used={t for n in spec['nodes']for t in [n['label'],*n['submenu']]}
    tr['Legacy']='历史版本'
    spec['translations']={'zh_HANS':{k:v for k,v in tr.items() if k in used}}
    return spec
def build(data,destination,selected=None,missing_test=False,custom=None):
    from socket_ui import apply_hints
    info=describe(data,selected,missing_test,custom);spec=descriptor(info)
    apply_hints(data,info,spec)
    from canvas_profiles import extend
    extend(info,spec)
    name=spec['id'];code=(ROOT/'addon.py').read_text('utf8').replace('qxstudio',name).replace('QXSTUDIO',name.upper())
    packed=compact(spec).encode()
    if len(packed)>1024*1024:raise ValueError('节点清单超过 SDK 默认 1 MiB，请缩小选择')
    dest=Path(destination)
    entries={'__init__.py':code.encode(),'blender_manifest.toml':manifest(name,info['title']).encode(),'nodes.json':packed,
             'catalog.json':compact(info).encode(),'loader.dat':encode(info)}
    for f in ['worker.exe','ofx_child.exe','NOTICE.txt','COPYING']:entries[f]=(ROOT/f).read_bytes()
    if dest.suffix.lower()!='.zip':raise ValueError('输出请选择 .zip 文件')
    with zipfile.ZipFile(dest,'x',zipfile.ZIP_DEFLATED) as z:
        for f,v in entries.items():z.writestr(zipfile.ZipInfo(f,(2026,12,27,0,0,0)),v,compress_type=zipfile.ZIP_DEFLATED,compresslevel=8)
    return info['key']
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('bundle',nargs='+')
    a.add_argument('--trusted',required=True,action='store_true',help='仅扫描确认可信且获授权的本地插件')
    a.add_argument('--out',type=Path,required=True,help='新 ZIP 或仅扫描时的新 JSON')
    a.add_argument('--indices',help='仅单包，逗号分隔的 OFX 序号')
    a.add_argument('--list',action='store_true')
    a.add_argument('--plugin-gpu',help='仅限单包。由作者确认自行在设备上运算、仍接收主存图像的 OFX 序号，以逗号分隔')
    a.add_argument('--shader',type=Path,action='append',help='只添加自己信任的本地 GLSL 到新生成的 ZIP')
    args=a.parse_args()
    if args.out.exists():a.error('目标已存在')
    if args.indices and len(args.bundle)!=1:a.error('选择序号仅限单个包')
    data=[scan(b,lambda i,n,s:print(i,n,s,flush=True),tmpdir=args.out.resolve().parent) for b in args.bundle]
    if args.plugin_gpu:
        from scan import set_private_device
        if len(data)!=1:a.error('自管 GPU 索引仅限单包')
        for k in set(map(int,args.plugin_gpu.split(','))):set_private_device(data[0],k,True)
    if args.list:
        with args.out.open('x',encoding='utf8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
    else:
        custom={p.stem:p.read_text('utf8') for p in args.shader or []}
        if custom and SHADER not in {b['sha'] for b in data}:a.error('自定义 GLSL 需要已验证的 Shadertoy 包')
        print(build([curate(b)for b in data],args.out,{(0,int(i))for i in args.indices.split(',')} if args.indices else None,custom=custom))
