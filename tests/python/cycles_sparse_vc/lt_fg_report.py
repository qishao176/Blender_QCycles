# SPDX-License-Identifier: Apache-2.0
"""Offline diagnostics on the same optical model. Use Blender Python."""
from pathlib import Path
import sys
import json
import base64

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, render

root = BASE / 'fg_plus'
labels = np.load(BASE/'glass/mask1.npy')[0]
y = np.array([.2126,.7152,.0722])
names = ['floor','glass','mirror']


def blocks(a,n):
    return np.lib.stride_tricks.sliding_window_view(a,(n,n))


masks = [np.pad(blocks(labels == i,3).all((2,3)),1) for i in range(3)]


def load(folder,name):
    return render.read_passes(root/folder/(name+'.exr'))


def rel(a,b):
    return float(np.linalg.norm(a-b)/max(np.linalg.norm(b),1e-10))


def metrics(img, ref, mask):
    a,b = img @ y,ref @ y
    active = mask & (b >= np.quantile(b[mask],.8)) & (b > 1e-7)
    inside = blocks(mask,4).all((2,3))
    target = blocks(b,4).sum((2,3))
    valid = inside & (target >= np.quantile(target[inside],.7)) & (target>1e-5)
    ratio = blocks(a,4).sum((2,3))[valid] / target[valid]
    diff = (img-ref)[mask]
    color = diff - (diff @ y)[:,None]
    # Edge response at the same support as the reference. Noise perpendicular
    # to its gradients is not counted as increased sharpness.
    ax,ay = np.gradient(a)
    bx,by = np.gradient(b)
    edge = bx**2+by**2
    sharp = mask & (edge>=np.quantile(edge[mask],.9))
    return dict(energy=float(a[mask].sum()/b[mask].sum()-1),l2=rel(a[mask],b[mask]),
                rgb=rel(img[mask],ref[mask]),chroma=float(np.linalg.norm(color)/np.linalg.norm(ref[mask])),
                missing=int((a[active]<=0).sum()),support=int(active.sum()),
                dark4=int((ratio<.5).sum()),blocks=int(valid.sum()),
                peak=float(a[mask].max()),edge=float((ax*bx+ay*by)[sharp].sum()/edge[sharp].sum()))


def visual(img, exposure):
    a=np.maximum(0,img*exposure)
    return base64.b64encode(np.uint8((a/(1+a))**(1/2.2)*255).tobytes()).decode()


def analyze():
    reference = [load('ref',key)['Caustics'].astype(float) for key in ('ref','ref2')]
    ref = np.mean(reference,0)
    pt = load('gather','pt')['Combined']
    marked = load('gather','marked')
    direct = load('gather','direct')
    global_on = load('gather','g1_41_128')
    report = dict(reference_split={k:rel(reference[0][m],reference[1][m])
                                   for k,m in zip(names,masks)}, rows=[])
    print('MASKS', [m.sum() for m in masks], report['reference_split'])
    checks = {
        'receiver_flag':rel(marked['Caustics'],global_on['Caustics']),
        'beauty_minus_pt':rel(global_on['Combined']-pt,global_on['Caustics']),
        'direct_pass':rel(direct['Caustics'],global_on['LPE_Ground']),
        'direct_original':rel(direct['Caustics'],render.read_passes(BASE/'light_tracing/projection.exr')['Caustics']),
        'glass_delta':float((global_on['Caustics']-direct['Caustics'])[masks[1]].sum()),
        'mirror_delta':float((global_on['Caustics']-direct['Caustics'])[masks[2]].sum())}
    print('CHECKS',checks)
    report['checks']=checks
    frames = {'ref':visual(ref,4)}
    profiles = {'ref':(ref[60:68,40:123]@y).mean(0).tolist()}
    imgs = {}
    for method in ('gather','ris'):
        folder = root / method
        log = (folder/'run.log').read_text(encoding='utf8',errors='replace')
        mem = np.array(json.loads((folder/'memory.json').read_text()))
        chunks={s.split()[0]:s for s in log.split('BEGIN ')[1:]}
        mode = 1 if method=='gather' else 2
        for g in (0,1):
            for n in (128,256,512):
                data = []
                for seed in (41,73,107):
                    key = f'g{g}_{seed}_{n}'
                    segment = chunks[key]
                    assert f'Light Tracing gather mode {mode}' in segment, key
                    assert ('Light Tracing 3D Gaussian' in segment)==bool(g), key
                    r = json.loads((folder/(key+'.json')).read_text())
                    sel = mem[(mem[:,0]>=r['start']) & (mem[:,0]<r['start']+r['wall'])]
                    a = load(method,key)
                    ca = a['Caustics'].astype(float)
                    imgs[method,g,seed,n] = ca
                    stages = [l.split('\t',3) for l in (folder/(key+'.tsv')).read_text().splitlines()]
                    internal = [int(l[1])*1e-9 for l in stages if 'NVIDIA internal' in l[3]]
                    stop = next(i for i,l in enumerate(stages) if 'kernel_gpu_integrator_reset' in l[3])
                    phases = stages[stop-4*n:stop]  # one launch per phase, prepass before PT
                    assert len(phases)==4*n and all('NVIDIA internal' in l[3] for l in phases)
                    times = np.array([int(l[1])*1e-9 for l in phases]).reshape(-1,4)
                    assert np.median(times[:,3]) < .25*np.median(times[:,1])
                    r.update(zip(('emit_grid','project','eye_gather','commit'),times.sum(0).tolist()))
                    r.update(peak_mib=float(sel[:,1].max()),extra_mib=float(sel[:,1].max()-mem[0,1]),
                             optix_launches=len(internal),model='gaussian' if g else 'base')
                    for k,m in zip(names,masks):
                        r[k]=metrics(ca,ref,m)
                    if seed==41:
                        uid=f'{method}_{g}_{n}'
                        frames[uid]=visual(ca,4)
                        profiles[uid]=(ca[60:68,40:123]@y).mean(0).tolist()
                    if method=='ris':
                        r['matched_L2']=rel(ca,imgs['gather',g,seed,n])
                        r['matched_direct']=rel(a['LPE_Ground'],load('gather',key)['LPE_Ground'])
                    data.append(r)
                    report['rows'].append(r)
                print(method,g,n,'wall gpu peak',*[round(float(np.median([r[k] for r in data])),4)
                     for k in ('wall','gpu','peak_mib')], 'floor glass mirror',
                     [[round(float(np.mean([r[part][k] for r in data])),4)
                       for k in ('l2','energy','chroma','dark4','edge')] for part in names])
    # The two extra budgets were rendered, not inferred from 256 and 512 spp.
    measured = {}
    for method, n in (('gather',392), ('ris',408)):
        folder = root / ('wall_'+method)
        log = (folder/'run.log').read_text(encoding='utf8',errors='replace')
        chunks = {s.split()[0]:s for s in log.split('BEGIN ')[1:]}
        for g in (0,1):
            label = f'{method}_{g}'
            rows = []
            for seed in (41,73,107):
                key = f'g{g}_{seed}_{n if g else 512}'
                source = folder if g else root/method
                if g:
                    assert 'Light Tracing 3D Gaussian' in chunks[key]
                    assert f"Light Tracing gather mode {1 if method=='gather' else 2}" in chunks[key]
                r = json.loads((source/(key+'.json')).read_text())
                assert r['mode']==method and r['guide']==bool(g) and not r['dropped']
                ca = load(source.name,key)['Caustics'].astype(float)
                for k,m in zip(names,masks):
                    r[k] = metrics(ca,ref,m)
                if seed==41:
                    frames[label+'_wall'] = visual(ca,4)
                    profiles[label+'_wall'] = (ca[60:68,40:123]@y).mean(0).tolist()
                rows.append(r)
            out = dict(spp=rows[0]['spp'],seeds=rows)
            for k in ('wall','gpu'):
                out[k] = float(np.median([r[k] for r in rows]))
            for part in names:
                out[part] = {k:float(np.mean([r[part][k] for r in rows]))
                             for k in ('l2','energy','chroma','dark4','edge','missing','peak')}
                out[part]['sd_l2'] = float(np.std([r[part]['l2'] for r in rows],ddof=1))
            measured[label] = out
            print('WALL',label,out['spp'],round(out['wall'],4),round(out['gpu'],4),
                  [[round(out[p][k],5) for k in ('l2','sd_l2','energy','dark4','edge','chroma')] for p in names])
    report['measured_wall'] = measured
    # Compare the *same* shadow and the non-occluded part of the front plate.
    report['layers'] = {}
    for mode in ('gather','ris'):
        for key in ('direct','layers'):
            img = load('check_'+mode,key)['Caustics'].astype(float).mean(2)
            p = img[34:62].mean(0)
            layer = dict(profile_63_87=p[63:88].tolist(), shadow=float(img[16:80,67:72].max()),
                         inner_shadow=float(img[16:80,70:72].max()),
                         center_flag=float(img[33:63,83].max()),
                         lit=float(p[75:80].mean()))
            report['layers'][mode+'_'+key] = layer
            print('LAYER',mode,key,np.round(p[64:74],5),layer['center_flag'])
    # Matched time by interpolation only inside measured wall-clock support.
    series={}
    for method in ('gather','ris'):
        for g in (0,1):
            rows=[r for r in report['rows'] if r['mode']==method and r['guide']==bool(g)]
            series[f'{method}_{g}']=[[float(np.median([r['wall'] for r in rows if r['spp']==n])),
                 *[float(np.mean([r[k]['l2'] for r in rows if r['spp']==n])) for k in names]]
                 for n in (128,256,512)]
    t = min(v[-1][0] for v in series.values())
    if all(v[0][0]<=t and np.all(np.diff(np.array(v)[:,0])>0) for v in series.values()):
        report['matched_seconds'] = t
        report['interpolated_l2'] = {k:[float(np.interp(t,np.array(v)[:,0],np.array(v)[:,i]))
                                         for i in (1,2,3)] for k,v in series.items()}
        print('Matched',t,report['interpolated_l2'])
    report['curves'] = series
    (root/'metrics.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    template=r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>QCycles · 灯端引导与同轮重采样</title>
<style>
body{background:#15191e;color:#edf2f6;font:15px system-ui;max-width:1160px;margin:32px auto;padding:0 16px}h1{font-size:24px}p,small{color:#bcc6d1}button{border:1px solid #5a6980;background:none;color:inherit;padding:6px 16px;border-radius:6px;margin:0 8px 8px 0}button.active{background:#38796f}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:12px}article{padding:12px;border:1px solid #38414a;border-radius:8px}canvas{width:100%;image-rendering:pixelated;background:black;margin-top:7px}#line{image-rendering:auto;background:#101318}small{display:block;margin:6px 0}
</style>
<h1>色散玻璃猴头 · 焦散分量</h1>
<p>128 × 72　RTX 5070　同一灯位、光谱模型和半径　每轮 9,216 条灯路</p>
<div id="budget"></div><div id="crop"></div>
<section id="grid"></section>
<h3>地面细线剖面</h3>
<p>纵轴为未降噪线性亮度，横轴为第 40 至 122 列。对第 60 至 67 行取平均。</p>
<canvas id="line" width="1100" height="240"></canvas>
<p>画面使用种子 41 和统一显示变换。耗时为三个种子的中位墙钟，误差取三者均值。近同墙钟各档均为实测。参考取同一有限半径模型的两张独立 4096 spp 图的均值。两张参考在玻璃区的 RGB 相对差仍有 27.3%，小幅差距需谨慎解读。图中只显示焦散，黑色区域可能没有对应光路。</p>
<div id="preview" hidden>
<h3>Blender 工程回读 · 512 × 288</h3>
<p>高斯全求和，128 spp，每轮 131,072 条灯路。直视与间接相加得到全部焦散。一次镜反和仅透射前缀均属于间接分量。</p>
<div id="passes"></div><canvas id="pass" width="512" height="288" style="max-width:1024px"></canvas>
</div>
<script>
const [frames,profiles,series,preview]=__DATA__;
let n='wall',region=0;
const rects=[[0,0,128,72],[32,10,64,44],[0,0,128,48],[40,50,84,22]];
const colors=['#bfc8d2','#74bdf4','#ffb46e','#80dbc2','#f1de83'];
function buttons(id,labels,current,change){
 const bar=document.getElementById(id);bar.replaceChildren();
 labels.forEach((label,i)=>{const b=document.createElement('button');b.textContent=label;b.classList.toggle('active',i==current);b.onclick=()=>{change(i);draw()};bar.append(b)})
}
function draw(){
 const samples=[128,256,512,'wall'],i=samples.indexOf(n);
 buttons('budget',samples.map(x=>x==='wall'?'近同墙钟 · 约 2.2 秒':x+' spp'),i,j=>n=samples[j]);
 buttons('crop',['整幅','玻璃局部','镜面与上半幅','地面细线'],region,j=>region=j);
 const grid=document.getElementById('grid');grid.replaceChildren();
 const ctx=document.getElementById('line').getContext('2d');ctx.clearRect(0,0,1100,240);
 const upper=Math.max(...Object.values(profiles).flat())*1.05;
 const labels=['原发射 · 全求和','原发射 · RIS','高斯 · 全求和','高斯 · RIS','同模型参考'];
 ['gather_0','ris_0','gather_1','ris_1','ref'].forEach((k,j)=>{
  const key=k==='ref'?k:k+'_'+n, raw=atob(frames[key]), box=document.createElement('article');
  const title=document.createElement('strong');title.textContent=labels[j];title.style.color=colors[j];box.append(title);
  const image=document.createElement('canvas'),[x,y,w,h]=rects[region];image.width=w;image.height=h;
  const g=image.getContext('2d'),d=g.createImageData(w,h);
  for(let a=0;a<w*h;a++){let p=3*(128*(y+Math.floor(a/w))+x+a%w);for(let b=0;b<3;b++)d.data[4*a+b]=raw.charCodeAt(p+b);d.data[4*a+3]=255}
  g.putImageData(d,0,0);box.append(image); grid.append(box);
  if(k!=='ref'){const v=series[k][i],s=document.createElement('small');s.textContent=(v[4]||n)+' spp · '+v[0].toFixed(3)+' 秒 · 亮度相对 L2（地面 / 玻璃 / 镜面） '+v.slice(1,4).map(a=>(a*100).toFixed(1)+'%').join(' / ');box.append(s)}
  ctx.beginPath();ctx.strokeStyle=colors[j];ctx.lineWidth=j===4?2.5:1.5;
  profiles[key].forEach((v,a)=>ctx.lineTo(40+a*12.5,218-v/upper*205));ctx.stroke();
 });
 ctx.fillStyle='#d9dde4';ctx.font='14px sans-serif';ctx.fillText(upper.toFixed(3),2,14);ctx.fillText('0',18,218);for(let t=0;t<=80;t+=10)ctx.fillText(t+40,32+t*12.5,235)
}
draw()
function showPass(index){
 const names=Object.keys(preview);
 if(!names.length)return;
 document.getElementById('preview').hidden=false;
 buttons('passes',names,index,showPass);
 const ctx=document.getElementById('pass').getContext('2d'),d=ctx.createImageData(512,288);
 const raw=atob(preview[names[index]]);
 for(let i=0;i<512*288;i++){
   for(let c=0;c<3;c++)d.data[4*i+c]=raw.charCodeAt(3*i+c);
   d.data[4*i+3]=255;
 }
 ctx.putImageData(d,0,0);
}
showPass(0)
</script></html>
"""
    for k,r in measured.items():
        series[k].append([r['wall'],*[r[p]['l2'] for p in names],r['spp']])
    preview = {}
    if (root/'FG_preview.exr').exists():
        a = render.read_passes(root/'FG_preview.exr')
        assert a['Caustics'].shape == (288,512,3)
        assert rel(a['LPE_Direct']+a['LPE_Indirect'], a['Caustics']) < 1e-5
        for title,k in [('主图','Combined'),('全部焦散','Caustics'),('直视','LPE_Direct'),
                        ('间接','LPE_Indirect'),('一次镜反','LPE_Mirror'),
                        ('仅透射前缀','LPE_TransmitOnly')]:
            preview[title] = visual(a[k],4)
    payload = json.dumps([frames,profiles,series,preview],ensure_ascii=False)
    (root/'compare.html').write_text(template.replace('__DATA__',payload),encoding='utf8')


if __name__ == '__main__':
    analyze()
