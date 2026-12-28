# SPDX-License-Identifier: GPL-3.0-or-later
"""Run only on a local Win64 binary the operator trusts and has permission to host."""
import os,struct,subprocess,tempfile,hashlib,re
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MISC='86575ac85f0ab0a08e971212dfd6dca9406a2081bdb3a39a24f152d587a00df0'
def locate(path):
    p=Path(path).resolve(strict=True)
    if p.is_dir():
        if p.name.lower().endswith('.ofx.bundle'): p=p/'Contents'/'Win64'
        files=list(p.glob('*.ofx'))
        if len(files)!=1: raise ValueError('请选择一个包含单个 Win64 二进制的 .ofx.bundle 或直接选 .ofx')
        p=files[0].resolve(strict=True)
    if p.suffix.lower()!='.ofx' or str(p).startswith('\\\\') or not p.is_file(): raise ValueError('请指定本地 .ofx')
    with p.open('rb') as f:
        if f.read(2)!=b'MZ': raise ValueError('需要 Windows 二进制')
        f.seek(60); offset=struct.unpack('<I',f.read(4))[0]; f.seek(offset)
        if f.read(6)!=b'PE\0\0d\x86':raise ValueError('需要 Windows x86-64 OFX')
        f.seek(0);sha=hashlib.sha256()
        for b in iter(lambda:f.read(1024*1024),b''):sha.update(b)
    return p,sha.hexdigest()

CIMG='021662d55d30abb3e861fcbaF22e48e03081f6b0861474105cecbea3b01a5fdf'.lower()
SHADER='e6574a881cd5640d7e6da2da6e053fabf3ed87dd96c8b1c0a248c3750e83df76'
KNOWN={'Misc':MISC,'CImg':CIMG,'Shadertoy':SHADER}
def run(path,index,extra='',describe=False,tmpdir=None):
    with tempfile.TemporaryDirectory(dir=Path(tmpdir).resolve() if tmpdir else None,prefix='qx_scan_') as tmp:
        base=Path(tmp)
        (base/'case.txt').write_text('scene 96 64 11 21 2 0 continuous\nviews 2 0\n'+extra+'\n',encoding='utf8')
        env=dict(os.environ,OMP_NUM_THREADS='1',OFX_PLUGIN_PATH='',OPENBLAS_NUM_THREADS='1')
        env.update({k:tmp for k in ('TEMP','TMP','USERPROFILE','HOME','APPDATA','LOCALAPPDATA')})
        try:
            rc=subprocess.run([ROOT/'scanner.exe',path,str(index),base/'trace.txt',*(['--describe'] if describe else [])],stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,cwd=tmp,timeout=12,
                creationflags=subprocess.CREATE_NO_WINDOW).returncode
        except subprocess.TimeoutExpired:return -1,[]
        log=base/'trace.txt'
        if not log.exists() or log.stat().st_size>4000000:return rc or -2,[]
        return rc,log.read_text('utf8',errors='replace').splitlines()
def extract(lines,key):
    return [line[len(key)+1:] for line in lines if line.startswith(key+' ')]
def decode(s):
    if not s.startswith('x'):raise ValueError('不完整描述')
    return bytes.fromhex(s[1:]).decode('utf8',errors='replace')
def parse(item,rc,lines):
    i,uid,version=item.split()
    m=extract(lines,'title')
    fields={};slots=[]
    ok=not rc and 'closed' in lines and extract(lines,'plugin')==[item] and (len(extract(lines,'pixels'))==2 or bool(extract(lines,'identity_ok')))
    reason={-1:'扫描超时',1:'渲染失败，检查输入',4:'需要额外 Suite',5:'不支持的动作',21:'采样超出输入范围',7:'图像格式',23:'不完整或非有限像素',24:'重复不一致',115:'宿主或许可限制',71:'不支持 OpenGL',72:'OpenGL 上下文不可用',73:'OpenGL 渲染失败',74:'纹理交接失败',81:'GPU 驱动或设备不可用',82:'加载失败或缺少依赖',85:'CUDA 动作失败',86:'OpenCL 动作失败',87:'未声明所选设备接口',88:'设备图像交接失败',89:'插件不支持 CPU'}.get(rc,'进程状态 '+str(rc))
    row=dict(index=int(i),uid=uid,version=list(map(int,version.split('.'))),rc=rc,ok=bool(ok),why='检查通过' if ok else reason,
             title=uid.split('.')[-1],category='Other',description='',obsolete=False,view=False,invariant=0,fields=fields,slots=slots,
             temporal=any(s.startswith('1 ') for s in extract(lines,'time')),identity=bool(extract(lines,'identity_ok')),
             fetches=list(dict.fromkeys(extract(lines,'fetch'))),alpha=''.join(extract(lines,'premult')),gpu=bool(extract(lines,'gpu_ns')),
             missing=extract(lines,'unavailable'),runtime=extract(lines,'ms'),steps=extract(lines,'end'))
    if m:
        title,category,description,old,view,invariant=m[0].split()
        row.update(title=decode(title),category=decode(category),description=decode(description),obsolete=bool(int(old)),view=bool(int(view)),invariant=int(invariant))
    for t in extract(lines,'slot'):
        name,opt,temporal,channels,label=t.split()
        slots.append(dict(name=decode(name),optional=bool(int(opt)),temporal=bool(int(temporal)),ch=int(channels),label=decode(label)))
    for t in extract(lines,'meta'):
        name,kind,label,parent,secret,enabled,units,coord,order,hint=t.split()
        typ=decode(kind).split('OfxParamType')[-1]
        fields[decode(name)]=dict(type=typ,label=decode(label),group=decode(parent),secret=bool(int(secret)),enabled=bool(int(enabled)),
            units=decode(units).split('OfxParamDoubleType')[-1],norm=decode(coord).endswith('Normalised'),order=int(order),hint=decode(hint),v=[],options=[],curve=[])
    for t in extract(lines,'value'):
        name,j,axis,*values=t.split()
        fields[decode(name)]['v'].append([decode(axis),*map(float,values)])
    for t in extract(lines,'choice'):
        name,j,label=t.split()
        fields[decode(name)]['options'].append(decode(label))
    for t in extract(lines,'line'):
        name,j,label,*points=t.split()
        fields[decode(name)]['curve'].append([decode(label),list(zip(map(float,points[::2]),map(float,points[1::2])))])
    return row
CAPS={1:"OpenGLRenderSupported",2:"CudaRenderSupported",3:"OpenCLRenderSupported",4:"OpenCLSupported"}
API_NAMES=["CPU","OpenGL","CUDA","OpenCL Buffer","OpenCL Image","插件自管 GPU"]
def mode_case(mode):
    return 'opengl 1' if mode==1 else 'compute '+str(mode)
def supported(lines,mode):
    return any(x.startswith('OfxImageEffectProp'+CAPS[mode]+' ') and x.split()[-1] in ('true','needed') for x in extract(lines,'backend'))
def scan(path,progress=lambda *a:None,cancel=lambda:False,tmpdir=None,check_gl=True,trace_dir=None,all_apis=False):
    p,sha=locate(path)
    def call(i,case='',desc=False,tag=''):
        rc,lines=run(p,i,case,desc,tmpdir)
        if rc==115:raise ValueError('插件报告限制，已停止扫描')
        if trace_dir:
            (Path(trace_dir)/f'{i}{tag}.log').write_text('\n'.join(lines)+'\n',encoding='utf8')
        return rc,lines
    rc,lines=call(-1)
    if rc or 'closed' not in lines:raise ValueError(f'无法枚举，返回码 {rc}')
    items=extract(lines,'plugin')
    if not items or len(items)>4096:raise ValueError('无有效 OFX 项')
    rows=[]
    for i,item in enumerate(items):
        if cancel():raise InterruptedError('已取消')
        m=re.fullmatch(r'(\d+) ([\w.:+-]{1,160}) (\d+)\.(\d+)',item,re.ASCII)
        if not m or int(m[1])!=i:raise ValueError('无效的插件标识符')
        progress(i,len(items),m[2])
        rc,lines=call(i)
        d=parse(item,rc,lines)
        # Re-probe a valid input configuration, never fake an OFX return code.
        fixes=[]
        if rc in {1,5} and d['slots']:
            fixes=['connect "'+s['name']+'"' for s in d['slots'] if s['name']!='Output' and s['ch']==4 and s['optional'] and re.fullmatch(r'[a-zA-Z0-9 _]+',s['name'])]
        if rc==21 and 'firstFrame' in d['fields']:fixes=['set firstFrame 8']
        if rc==23 and 'trackNext' in d['fields']:fixes=['identity 1','press trackNext']
        if fixes:
            rc2,lines2=call(i,'\n'.join(fixes),tag='_alt')
            if not rc2:
                d=parse(item,rc2,lines2);d.update(initial=rc,fixes=fixes)
        # Each backend is described and rendered with its own truthful host
        # flags. Preserve the matching schema, including CPU-only parameters.
        d.update(cpu=d['ok'],mode=0,declared=extract(lines,'backend'))
        variants=[];probes={}
        for mode,prop in CAPS.items():
            if not check_gl:break
            if not (all_apis or supported(lines,mode) or (mode==1 and sha==SHADER) or sha not in KNOWN.values()):continue
            if cancel():raise InterruptedError('已取消')
            case=mode_case(mode);title=API_NAMES[mode];tag='_'+str(mode)
            rc3,lines3=call(i,case,True,tag+'desc')
            admitted=not rc3 and supported(lines3,mode)
            probes[title]=dict(describe=rc3,offered=admitted)
            if not admitted:continue
            rc4,lines4=call(i,case+'\n'+'\n'.join(fixes),tag=tag)
            g=parse(item,rc4,lines4)
            device=extract(lines4,'gl_renderer')+extract(lines4,'gpu_device')
            intervals=extract(lines4,'gpu_ns')
            good=bool(g['ok'] and device and len(intervals)==2 and all(int(k.split()[0])>0 for k in intervals))
            probes[title].update(render=rc4,verified=good,device=device,timing=intervals)
            if good:
                g.update(cpu=d['ok'],mode=mode,device=device,declared=extract(lines4,'backend'))
                variants.append(g)
        if variants:
            if d['ok']:variants.append(d)
            result=variants[0].copy()
            result['variants']=variants
        else:result=d
        result['probes']=probes
        rows.append(result)
    if locate(p)[1]!=sha:raise ValueError('扫描期间文件已变更')
    return dict(path=str(p),sha=sha,rows=rows)

def local_sources():
    import json
    pins=ROOT/'local_paths.json'
    if not pins.exists():return []
    return json.loads(pins.read_text('utf8'))
def local_paths():
    records=local_sources()
    if not records:raise ValueError('找不到本机路径表。请手选可信的 Win64 插件。')
    out=[]
    for r in records:
        p,sha=locate(r['path'])
        if sha!=r['sha']:raise ValueError('本机插件与记录不一致，已停止  '+p.name)
        out.append(p)
    return out
def curate(bundle,strict=False):
    """The local release only offers the modes tested with non-default controls."""
    import copy
    pin=next((r for r in local_sources()if r['sha']==bundle['sha']),None)
    if not pin:return bundle
    curated=copy.deepcopy(bundle)
    for row in curated['rows']:
        sections={v['mode']:v for v in row.get('variants',[row]) if v['ok']}
        modes=pin['modes']
        selected=[sections[mode] for mode in modes if mode in sections]
        if not selected or (strict and len(selected)!=len(modes)):
            if strict:raise ValueError(f"{pin['name']} {row['index']} 未通过所需路径 {modes}")
            row['ok']=False
            row['why']='所需设备路径未通过'
        elif 'variants' in row or len(selected)!=1 or selected[0] is not row:
            row['variants']=selected
            row['cpu']=0 in modes and 0 in sections
    return curated


def set_private_device(bundle,index,enabled):
    """An author assertion, never inferred from timing. The wire passes host images.
    Renderer discovery remains empty unless an OFX device API was used."""
    if bundle['sha'] in {it['sha']for it in local_sources()}:
        raise ValueError('已核验库使用实测设备策略，无需手动更改。')
    row=next((r for r in bundle['rows'] if r['index']==index),None)
    if row is None or not row.get('ok') or row.get('identity'):raise ValueError('需要通过主存图像试渲的效果。')
    variants=row.get('variants',[row])
    selected=next((v for v in variants if v['mode']==(0 if enabled else 5)),None)
    if selected is None:raise ValueError('当前入口不适用自管设备设置。')
    selected.update(mode=5 if enabled else 0,gpu=bool(enabled),private_device=bool(enabled),
                    why='主存试渲通过 · GPU 由用户声明' if enabled else '检查通过')
    if row is selected:row['cpu']=not enabled
    else:row['cpu']=any(v['mode']==0 for v in variants)
