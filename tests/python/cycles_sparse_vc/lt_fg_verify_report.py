# SPDX-License-Identifier: Apache-2.0
"""Read linear EXRs from lt_fg_validation.py. No render or kernel initialisation."""
import base64
import json
import re
import sys
from pathlib import Path

import numpy as np
import OpenImageIO as oiio
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parent))
from glass_render import BASE, render

root = BASE/'fg_plus'/'validation'
report = {}
y = np.array([.2126,.7152,.0722])
keys = ['Combined','Caustics','LPE_Direct','LPE_Indirect','LPE_Mirror','LPE_Transmission']


def read(folder,name):
    return {k:v.astype(np.float64) for k,v in render.read_passes(root/folder/(name+'.exr')).items()
            if k.startswith('LPE_') or k in ('Combined','Caustics')}


def meta(folder,name):
    return json.loads((root/folder/(name+'.json')).read_text())


def l2(a,b):
    return float(np.linalg.norm(a-b)/max(np.linalg.norm(b),1e-15))


def measure(a,b):
    x,z = a@y,b@y
    def center(p):
        return np.average(np.arange(p.shape[1]),weights=p.sum(0))
    def bin4(p):
        h,w = p.shape
        return p.reshape(h//4,4,w//4,4).mean((1,3))
    return dict(l2=l2(x,z),rgb=l2(a,b),energy=float(x.sum()/z.sum()-1),
                dx=float(center(x)-center(z)),block=l2(bin4(x),bin4(z)))


def check_multi():
    d = {p.stem:read('multi',p.stem) for p in (root/'multi').glob('*.exr')}
    ab = d['raw_AB']
    results = dict(split=max(l2(a['LPE_A']+a['LPE_B'],a['Caustics']) for a in d.values()),
                   fill=max(float(np.max(np.abs(a['LPE_Fill']))) for a in d.values()),
                   only=max(l2(ab['LPE_'+k],d['raw_'+k]['Caustics']) for k in ('A','B')),
                   combined=l2(ab['Combined']-d['raw_off']['Combined'],ab['Caustics']),
                   linear=l2(.1*ab['LPE_B'],d['raw_dim']['LPE_B']),
                   full_fill=l2(ab['LPE_FullFill'],d['raw_off']['LPE_FullFill']),
                   split_a=max(l2(a['LPE_Direct']+a['LPE_Indirect'],a['LPE_A']) for a in d.values()))
    print('MULTI',results)
    assert max(results.values())<1e-5 and ab['LPE_FullFill'].sum()>0
    report['multi_checks'] = results
    v = read('multi_split','marked_AB')
    report['split_rgb'] = meta('multi_split','marked_AB')['rgb']
    results['marked_a'] = l2(v['LPE_Direct']+v['LPE_Indirect'],v['LPE_A'])
    results['split_b'] = l2(v['LPE_BDirect']+v['LPE_BIndirect'],v['LPE_B'])
    results['marked_all'] = l2(v['LPE_A']+v['LPE_B'],v['Caustics'])
    assert max(results.values())<1e-5
    report['multi'] = {}
    for n in [128,256,512]:
        for prefix,target in [('both','ref'),('dim','ref_dim')]:
            name = f'{prefix}_{n}'
            res = {k:measure(d[name][k],d[target][k]) for k in ['Combined','Caustics','LPE_A','LPE_B']}
            res['ratio'] = float(d[f'dim_{n}']['LPE_B'].sum()/d[f'both_{n}']['LPE_B'].sum())
            res['wall'] = meta('multi',name)['wall']
            report['multi'][name] = res
            print('BUDGET',name,round(meta('multi',name)['wall'],3),
                  [round(res[k]['l2'],4) for k in ('Combined','Caustics','LPE_A','LPE_B')],res['ratio'])


def average(folder,f,stem='slice',ramp=False):
    n = 16 if folder=='ref16' else 8
    for i in range(n):
        v = meta(folder,f'{stem}_{f}_{i}')
        assert not v['blur'] and abs(v['frame']-(f+.8*((i+.5)/n-.5)))<1e-5
    slices = [read(folder,f'{stem}_{f}_{i}') for i in range(n)]
    w = .05+.95*(np.arange(n)+.5)/n if ramp else np.ones(n)
    return {k:np.average([a[k] for a in slices],axis=0,weights=w) for k in slices[0]}


def coverage(a,b):
    """Fixed support from the slice reference, never from the test image."""
    def windows(p):
        return np.lib.stride_tricks.sliding_window_view(p@y,(4,4)).sum((2,3))
    src,ref = windows(a),windows(b)
    valid = (ref>0) & (ref>=np.quantile(ref[ref>0],.7))
    err = a-b
    return dict(windows=int(valid.sum()),dark=int(np.count_nonzero(valid & (src<.5*ref))),
                chroma=float(np.linalg.norm(err-(err@y)[...,None])/np.linalg.norm(b)))


def check_motion():
    closed = read('motion','closed')
    report['static'] = {name:{k:l2(read('motion',name)[k],closed[k]) for k in keys}
                        for name in ('static','static_shutter')}
    print('STATIC',report['static'])
    report['time'] = {}
    for folder,f,n,kind in ([('motion',f,256,'uniform') for f in (19,20,21)]+
           [('motion',20,n,'uniform') for n in (128,512)]+
           [('motion',20,256,'ramp'),('camera',20,256,'uniform')]):
        name = f'mb_{f}_{n}' if kind=='uniform' else 'ramp_20'
        source = 'ref16' if folder=='motion' and f==20 else folder
        a,b = read(folder,name),average(source,f,ramp=kind=='ramp')
        m = {k:measure(a[k],b[k]) for k in keys}
        for k in keys[1:]:
            m[k].update(coverage(a[k],b[k]))
        m['partition'] = l2(a['LPE_Direct']+a['LPE_Indirect'],a['Caustics'])
        assert m['partition']<1e-5
        m['wall'] = meta(folder,name)['wall']
        if f==20:
            m['closed_vs_slices'] = measure(closed['Caustics'],b['Caustics'])
        else:
            m['wrong_time'] = measure(closed['Caustics'],b['Caustics'])
        report['time'][folder+'_'+name] = m
        print('TIME',folder,name,round(m['wall'],3),np.round([[m[k][p] for p in
              ('l2','block','energy','dx')] for k in keys],4).tolist())
    ref = average('ref16',20)
    report['audit'] = {}
    for folder,name in [('motion','mb_20_256')]+[('shutter_audit',key) for key in (
                         'seed_73','seed_107','seed_211','ref_uniform')]+[('glass_check','narrow')]:
        a = read(folder,name)
        report['audit'][name] = {k:measure(a[k],ref[k]) for k in keys}
        print('AUDIT',name, np.round([report['audit'][name][k]['energy'] for k in keys],5))
    for n in (128,256,512):
        name = f'mb_20_{n}'
        a = read('pglass',name)
        # Descriptive photon statistics only. These paths include deeper diffuse events.
        report.setdefault('photon',{})[name] = dict(wall=meta('pglass',name)['wall'],
            rgb=meta('pglass',name)['rgb'], partition=l2(a['LPE_Direct']+a['LPE_Indirect'],a['Caustics']),
            only=l2(a['LPE_OnlyPhoton'],a['Caustics']))
        assert max(report['photon'][name][k] for k in ('only','partition'))<1e-5
    for k in ('Caustics','LPE_Mirror','LPE_Transmission'):
        errors = []
        for f in [19,20,21]:
            a = read('motion',f'mb_{f}_256')[k]@y
            b = average('ref16' if f==20 else 'motion',f)[k]@y
            errors.append((a-b,b))
        def blocks(img):
            return img.reshape(18,4,32,4).mean((1,3))
        flicker = [float(np.linalg.norm(blocks(x-u))/np.linalg.norm(blocks((z+v)*.5)))
                   for (x,z),(u,v) in zip(errors,errors[1:])]
        report.setdefault('temporal_residual',{})[k]=flicker
        print('TEMPORAL',k,flicker)
    for name,stem in [('moving','slice'),('moving_direct','direct')]:
        a,b = read('plates_motion',name),average('plates_motion',20,stem=stem)
        res = {k:measure(a[k],b[k]) for k in ('Combined','Caustics')}
        res['shadow_profile'] = l2((a['Caustics']@y)[35:61,70:91].mean(0),
                                   (b['Caustics']@y)[35:61,70:91].mean(0))
        print('MOVING_FLAG',name,res)
        report['time'][name] = res


def edge(a):
    p = a[16:80].mean(0)
    high = p[57:63].mean()
    def cross(t):
        i = np.nonzero(p[61:71]<t*high)[0][0]+61
        return i-.5+(p[i-1]-t*high)/(p[i-1]-p[i])
    return float(cross(.1)-cross(.9))


def check_layers():
    truth = np.load(BASE/'lt_layers/lt.npz')['truth']
    print('TRUTH',edge(truth),truth[:,72:].sum(),truth[:,:72].sum())
    report['layers'] = {}
    report['truth'] = dict(width=edge(truth),profile=truth[34:62,60:90].mean(0).tolist())
    for folder in ('plates','plates_photon','plates_radius','plates_motion','plates_check'):
        for path in sorted((root/folder).glob('*.exr')):
            name = path.stem
            if name.startswith(('warm','slice_','direct_20_')):
                continue
            a = read(folder,name)
            front = a['LPE_Front']+a['LPE_FrontDirect']
            rear = a['LPE_Rear']+a['LPE_RearDirect']
            img = (front+rear).mean(2)
            raw = a['Caustics'].mean(2)
            matched = a['Caustics']-front-rear
            # Only the flag moves, well away from the rear step.
            m = dict(width=edge(img),leak=float(img[16:80,67:72].max()),
                     deep_shadow=float(img[16:80,70:72].max()),
                     leak_mean=float(img[16:80,67:72].mean()),
                     wrong=max(float(np.abs(front[:,:71]).max()),float(np.abs(rear[:,73:]).max())),
                     front=float(img[:,72:].sum()/truth[:,72:].sum()-1),
                     rear=float(img[:,:72].sum()/truth[:,:72].sum()-1),
                     residual=float(matched.sum()),partition=l2(front+rear,a['Caustics']),
                     residual_peak=float(np.abs(matched).max()),
                     extra_left=float(matched[:,:72].sum()),extra_right=float(matched[:,72:].sum()),
                     flat=float(img[15:81,31:58].std()/img[15:81,31:58].mean()),
                     l2=l2(img,truth),edge_l2=l2(img[16:80,63:79],truth[16:80,63:79]),
                     raw_l2=l2(raw,truth),wall=meta(folder,name)['wall'],
                     profile=img[34:62,60:90].mean(0).tolist())
            if name.startswith('moving'):
                for k in ('front','rear','l2','edge_l2','raw_l2'):
                    m.pop(k)
            report['layers'][folder+'/'+name] = m
            print('PLATE',folder,name,np.round([m.get(k,np.nan) for k in
                  ('width','leak','wrong','front','rear','residual','flat','l2','edge_l2','wall')],5).tolist())
    a = read('plates_extra','depth4')
    b = read('glass_check','old_file')
    checks = dict(photon_depth=l2(a['LPE_Diffuse1']+a['LPE_Diffuse2']+a['LPE_Diffuse3'],a['Caustics']),
                  photon_plate=l2(a['LPE_Front']+a['LPE_Rear'],a['LPE_Diffuse1']),
                  glass_legacy=l2(b['Caustics'],read('motion','mb_20_128')['Caustics']),
                  glass_direct=l2(b['LPE_Direct'],read('glass_check','narrow')['LPE_Direct']),
                  board_direct=l2(read('plates_check','direct')['Caustics'],read('plates','direct_128')['Caustics']),
                  board_old=l2(read('plates_check','old_file')['Caustics'],read('plates','layers_128')['Caustics']),
                  board_new=l2(read('plates_check','separate')['Caustics'],read('plates_radius','r10_256')['Caustics']))
    print('CHECKS',checks)
    report['checks'] = checks
    assert max(checks.values())<1e-5
    assert max(m['wrong'] for m in report['layers'].values())<1e-7


def check_production():
    report['reconstruction'] = {}
    for tag,expected in [('proof_lt/MotionFG',0),('proof_photon/MotionPhoton4096',128),
                         ('plates_proof/LayersPhoton4096',256)]:
        rows = (root/(tag+'.tsv')).read_text().splitlines()
        calls = [int(r.split()[1]) for r in rows if 'photon_caustics_reconstruct' in r]
        report['reconstruction'][tag] = dict(calls=len(calls),duration_ms=sum(calls)*1e-6)
        assert len(calls)==expected
    report['production'] = {}
    for fg,photon,stem in [('motion','pglass','mb_20_'),('plates','plates_photon','layers_')]:
        logs = BASE.parents[1]/'logs'
        log = '\n'.join(p.read_text(encoding='utf-8',errors='replace') for p in
                        sorted(logs.glob('lt_verify_'+photon+'.*log')))
        for n in (128,256,512):
            name = stem+str(n)
            p,f = meta(photon,name),meta(fg,name)
            for key in ('spp','seed','energy','frame','shutter','blur','guide','interval','neural'):
                assert p[key]==f[key],(name,key)
            assert p['method']=='PHOTON' and p['paths']==4096 and p['adaptive'] and p['guide']
            assert p['footprint']=='DIFFERENTIAL' and p['reconstruction']=='ELLIPSE_COVERAGE'
            assert p['guard'] and p['interval']==1 and not p['neural']
            assert f['method']=='LIGHT_TRACING' and f['paths']==9216 and not f['adaptive']
            stats = dict(rounds=n,fg_attempts=n*f['paths'],photon_attempts=n*p['paths'],
                         photon_wall=p['wall'],fg_wall=f['wall'])
            if 'BEGIN '+name+' ' in log:
                section = log.split('BEGIN '+name+' ')[1].split('FRAME '+name+' ')[0]
                stored = re.findall(r'OptiX photon caustics: emitted 4096, stored (\d+)',section)
                assert len(stored)==n and 'fitted epoch' in section,(name,len(stored))
                stats.update(stored=sum(map(int,stored)),fits=section.count('fitted epoch'))
            report['production'][name] = stats
    report['depth_rgb'] = {folder:meta(folder,name)['rgb'] for folder,name in
                           [('plates_extra','depth4'),('pglass_extra','depth')]}
    print('PRODUCTION',report['production'],report['reconstruction'])


def preview_launchers():
    """Stable paths relative to the build directory. Leave existing user launchers untouched."""
    for label,blend in [('MotionFG','proof_lt/MotionFG'),('MotionPhoton4096','proof_photon/MotionPhoton4096'),
                        ('LayersFG','plates_check/TwoLayers'),('LayersPhoton4096','plates_proof/LayersPhoton4096')]:
        path = root/(blend+'.blend')
        assert path.is_file()
        launcher = root/('Open_'+label+'.cmd')
        if launcher.exists():
            continue
        with launcher.open('x',encoding='ascii',newline='\r\n') as f:
            f.write('@echo off\nsetlocal\n')
            for cache in ('optix','cuda','cycles'):
                f.write(f'set "{cache.upper()}_CACHE_PATH=%~dp0..\\..\\cache\\{cache}"\n')
            mode = 'gather' if label.endswith('FG') else ''
            f.write(f'set "QCYCLES_LT_FG={mode}"\nset "CYCLES_PHOTON_TEST_DEVICES="\n')
            f.write('set "exe=%~dp0..\\..\\..\\..\\bin\\Release\\blender.exe"\n')
            f.write(f'set "scene=%~dp0{path.relative_to(root)}"\n')
            f.write('if not exist "%exe%" exit /b 1\nif not exist "%scene%" exit /b 2\n')
            f.write('if /i "%~1"=="--check" exit /b 0\n')
            f.write('start "" "%exe%" --factory-startup --disable-autoexec "%scene%" '
                    '--python-expr "import bpy; p=bpy.context.preferences.addons[\'cycles\'].preferences; '
                    'p.compute_device_type=\'OPTIX\'; p.get_device_list(\'OPTIX\'); '
                    '[setattr(d,\'use\',d.type==\'OPTIX\') for d in p.devices]; '
                    'bpy.context.scene.render.filepath=\'//preview.exr\'"\n')


def write_reference(name,passes):
    # Flat multilayer EXR, same channel naming as read_passes(). No display transform.
    path = root/'references'/(name+'.exr')
    path.parent.mkdir(exist_ok=True)
    layer = bpy.context.view_layer.name
    data = np.ascontiguousarray(np.concatenate(list(passes.values()),axis=2),dtype=np.float32)
    h,w,n = data.shape
    spec = oiio.ImageSpec(w,h,n,oiio.FLOAT)
    spec.channelnames = [f'{layer}.{k}.{c}' for k in passes for c in 'RGB']
    output = oiio.ImageOutput.create(str(path))
    assert output.open(str(path),spec)
    assert output.write_image(data)
    assert output.close()
    reread = render.read_passes(path)
    for k,a in passes.items():
        np.testing.assert_array_equal(a.astype(np.float32),reread[k])


def make_page():
    images = {}
    def add(path,fields,ref=None):
        a = read(*path.split('/')) if ref is None else ref
        info = meta(*path.split('/')) if ref is None else {}
        row = dict(wall=info.get('wall'),spp=info.get('spp'),images={})
        for k in fields:
            x = a[k]
            scale = 3 if k=='Combined' else 10
            p = np.maximum(0,x*scale)
            pixels = np.uint8(255*(p/(1+p))**(1/2.2))
            row['images'][k] = base64.b64encode(pixels.tobytes()).decode()
            row['w'],row['h'] = x.shape[1],x.shape[0]
            if k=='LPE_Transmission':
                row['profile'] = (x@y).sum(0).tolist()
        images[path] = row

    for n in (128,256,512):
        for folder in ('motion','pglass'):
            add(f'{folder}/mb_20_{n}',keys)
        for folder in ('both','dim'):
            add(f'multi/{folder}_{n}',['Caustics','LPE_A','LPE_B','Combined'])
    for path in ('motion/mb_19_256','motion/mb_21_256','motion/closed',
                 'motion/ramp_20','camera/mb_20_256','shutter_audit/ref_uniform'):
        add(path,keys)
    for f in (19,20,21):
        a = average('ref16' if f==20 else 'motion',f)
        write_reference('f'+str(f),a)
        add('references/f'+str(f),keys,a)
    for name,a in [('ramp',average('ref16',20,ramp=True)),('camera',average('camera',20))]:
        write_reference(name,a)
        add('references/'+name,keys,a)
    add('multi_split/marked_AB',['LPE_Direct','LPE_Indirect','LPE_BDirect','LPE_BIndirect',
                                 'LPE_FullFill','LPE_Fill'])
    def plate(path,a):
        a['Front'] = a['LPE_Front']+a['LPE_FrontDirect']
        a['Rear'] = a['LPE_Rear']+a['LPE_RearDirect']
        a['Matched'] = a['Front']+a['Rear']
        add(path,['Matched','Front','Rear','Caustics','Combined'],a)
        if not path.startswith('references/'):
            cfg = meta(*path.split('/'))
            images[path].update(spp=cfg['spp'],wall=cfg['wall'])
    for path in report['layers']:
        if path.startswith(('plates/','plates_photon/','plates_radius/','plates_motion/','plates_check/')):
            plate(path,read(*path.split('/')))
    for name,stem in [('flag','slice'),('flag_direct','direct')]:
        a = average('plates_motion',20,stem)
        write_reference(name,a)
        plate('references/'+name,a)
    ideal = np.repeat(np.load(BASE/'lt_layers/lt.npz')['truth'][...,None],3,axis=2)
    add('truth',['Matched'],dict(Matched=ideal))
    html = r"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>QCycles · 焦散终渲检查</title>
<style>
*{box-sizing:border-box}body{background:#101418;color:#f0f3f5;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;margin:0 auto;max-width:1280px;padding:30px 4vw 60px;font-variant-numeric:tabular-nums}
h1,h2,p{margin:.45em 0}h1{font-size:clamp(25px,3.4vw,40px);letter-spacing:.03em}h2{font-size:20px;margin-top:22px}
header,footer{border-bottom:1px solid #364248;padding-bottom:18px}footer{border:0;border-top:1px solid #364248;padding-top:15px;margin-top:28px}
nav,div.controls{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:12px 0}nav{margin-top:24px}nav button{font-size:16px;padding:7px 16px}
button{border:1px solid #3b494e;background:#171f24;color:#c8d4d9;padding:6px 12px;cursor:pointer;border-radius:5px;font:inherit;font-size:14px}
button[aria-pressed=true],button:hover{color:#10191b;background:#74ddcd;border-color:#74ddcd}
p,small,footer,th{color:#adc0c8}small{display:block;font-size:13px}a,.tag{color:#74ddcd}.tag{letter-spacing:.12em;font-size:12px;font-weight:650}
#grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr));gap:12px;margin-top:18px}
article{background:#192126;border:1px solid #304047;padding:12px;border-radius:7px;min-width:0}article a{float:right;font-size:13px}
canvas{width:100%;display:block;background:#070b0e}article canvas{image-rendering:pixelated;margin:10px 0}
#graph{border:1px solid #334049;border-radius:6px;margin-top:18px}#legend{display:flex;flex-wrap:wrap;gap:6px 20px}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap}
th,td{text-align:right;padding:8px;border-bottom:1px solid #2c393f}td:first-child,th:first-child{text-align:left}
strong{color:#fae4a8}#note{border-left:3px solid #fae4a8;padding-left:14px;margin:16px 0;color:#e5e9ea}
</style>
<header>
<div class="tag">QCYCLES　/　OPTIX　/　RTX 5070</div>
<h1>焦散终渲对照</h1>
<p>PT ＋ 单帧灯端投影与间接查询（FG）每轮 9,216 条灯路。生产光子每轮 4,096 条，开启微分椭圆和自适应重建。两者均用 3D 高斯引导，关闭通用降噪。</p>
</header>
<nav id="tabs"></nav>
<div class="controls" id="sets"></div>
<div class="controls" id="passes"></div>
<div class="controls" id="crops"></div>
<div id="grid"></div>
<p id="note"></p>
<section id="plot">
<h2 id="chartTitle"></h2><small id="axis"></small>
<canvas id="graph" width="1120" height="215"></canvas>
<div id="legend"></div>
</section>
<h2 id="title"></h2>
<div class="scroll"><table id="metrics"></table></div>
<p id="method"></p>
<details>
<summary>发射预算与生产光子存储量</summary>
<div class="scroll"><table id="counts"></table></div>
<p>更新间隔为 1，每个相机样本对应一轮发射。存储量取各轮日志之和。独立 CUPTI 复测记录了猴头 128 次、双层板 256 次自适应重建，FG 为 0 次。</p>
</details>
<footer>每张卡片可打开原始 EXR。预览统一用线性 RGB 乘 10（Beauty 乘 3）后做 x/(1+x) 和 1/2.2 次幂映射，以最近邻放大。表格与曲线取未降噪线性数据。时间为热缓存下从调用渲染至 EXR 写完的墙钟，含准备与重建，不含 Blender 启动。<br>
<a href="results.json">完整测量数据</a>　·　<a href="references/f20.exr">16 片线性参考</a>　·　<a href="multi_split/marked_AB.exr">分灯 LPE</a></footer>
<script>
const [r,imgs]=__DATA__;
const $=id=>document.getElementById(id), pct=x=>(100*x).toFixed(2)+'%', secs=x=>x.toFixed(3);
const colors=['#68d7c3','#ffb87a','#c0bbff','#8ec6f1','#f2d669','#fafafa'];
const views=['运动色散猴头','快门与连续帧','双层接收面','移动挡板','混合灯光'];
const passes={Caustics:'全部焦散',LPE_Transmission:'纯透射前缀',LPE_Mirror:'一次镜反',LPE_Direct:'直视',LPE_Indirect:'间接',Combined:'Beauty'};
const plate={Matched:'前后层目标',Rear:'后层',Front:'前层',Caustics:'全部焦散',Combined:'Beauty'};
const multi={Caustics:'全部焦散',LPE_A:'聚光 A',LPE_B:'点光 B',Combined:'Beauty'};
const crops=[[[0,0,128,72],[63,22,62,40],[12,0,73,64],[36,49,89,23]],[[0,0,96,96],[54,31,41,33],[62,16,17,64]]];
const budgets=['近同墙钟','128 spp','256 spp','512 spp'];
let tab=0,set=0,field=0,crop=0;
const presets={layers:[2,2,0,1],glass:[0,0,1,1],motion:[3,0,0,1],lights:[4,3,0,0]};
const preset=typeof location==='undefined'?'':location.hash.slice(1);
if(Object.hasOwn(presets,preset)) [tab,set,field,crop]=presets[preset];
function bar(id,labels,cur,cb){
  const el=$(id);el.replaceChildren();
  labels.forEach((label,i)=>{
    const b=document.createElement('button');b.textContent=label;b.setAttribute('aria-pressed',i===cur);
    b.onclick=()=>{cb(i);draw()};el.append(b);
  })
}
function table(id,titles,rows){
  $(id).innerHTML=[titles,...rows].map((row,i)=>'<tr>'+row.map(x=>i?'<td>'+x+'</td>':'<th>'+x+'</th>').join('')+'</tr>').join('');
}
function card(title,key,k,box,j){
  const v=imgs[key],el=document.createElement('article'),[x,y,w,h]=box;
  const link=key==='truth'?'':'<a href="'+key+'.exr">EXR ↗</a>';
  el.innerHTML=link+'<b style="color:'+colors[j]+'">'+title+'</b>';
  const raw=atob(v.images[k]),cv=document.createElement('canvas');cv.width=w;cv.height=h;
  const ctx=cv.getContext('2d'),im=ctx.createImageData(w,h);
  for(let i=0;i<w*h;i++){
    const idx=3*((y+Math.floor(i/w))*v.w+x+i%w);
    for(let q=0;q<3;q++)im.data[4*i+q]=raw.charCodeAt(idx+q);
    im.data[4*i+3]=255;
  }
  ctx.putImageData(im,0,0);el.append(cv);
  const info=document.createElement('small');
  info.textContent=v.spp?v.spp+' spp　·　'+secs(v.wall)+' s　·　'+k:key==='truth'?'几何投影，忽略近单位折射差':'独立关闭快门切片均值';
  el.append(info);$('grid').append(el);
}
function plot(series,board){
  $('plot').hidden=!series.length;if(!series.length)return;
  $('chartTitle').textContent=board?'阴影边缘剖面':'仅透射前缀 · 线性亮度剖面';
  $('axis').textContent=board?'横轴为第 60 至 89 列，纵轴为第 34 至 61 行目标的 RGB 均值。底色标出后层阴影第 67 至 71 列。':'横轴为图像列，纵轴为每列亮度之和。此图始终显示透射分量。';
  const g=$('graph').getContext('2d'),n=series[0][1].length,top=Math.max(...series.flatMap(s=>s[1]))*1.04;
  const X=i=>60+1030*i/(n-1),Y=v=>180-160*v/top;
  g.clearRect(0,0,1120,215);g.font='14px system-ui';g.fillStyle='#b0bec7';
  for(let i=0;i<=4;i++){const v=top*i/4;g.fillText(v.toFixed(3),7,Y(v)+4);g.fillStyle='#243038';g.fillRect(60,Y(v),1030,1);g.fillStyle='#b0bec7'}
  for(let i=0;i<n;i+=board?2:8)g.fillText(i+(board?60:0),X(i)-6,202);
  if(board){g.fillStyle='#f1ba5521';g.fillRect(X(6.5),20,X(11.5)-X(6.5),160)}
  $('legend').replaceChildren();
  series.forEach(([label,points],j)=>{
    g.strokeStyle=colors[j];g.lineWidth=2;g.beginPath();
    points.forEach((v,i)=>g.lineTo(X(i),Y(v)));g.stroke();
    const span=document.createElement('small');span.style.color=colors[j];span.textContent='━ '+label;$('legend').append(span);
  })
}
function draw(){
  const board=tab===2||tab===3,split=tab===4&&set===3;
  bar('tabs',views,tab,i=>{tab=i;set=field=0;crop=i===2||i===3?1:0});
  const options=[budgets,['第 19 帧','第 20 帧','第 21 帧','非均匀快门','相机移动'],budgets,['透射','直视'],['128 spp','256 spp','512 spp','逐灯分区']][tab];
  bar('sets',options,set,i=>{set=i;if(tab===4)field=0});
  const modes=board?plate:tab===4?multi:passes,k=Object.keys(modes)[field];
  bar('passes',split?[]:Object.values(modes),field,i=>field=i);
  bar('crops',board?['整幅','前后层与挡板','后层阴影']:['整幅','玻璃局部','曲面镜局部','地面细线'],crop,i=>crop=i);
  const n=[512,128,256,512][set];let cards=[],series=[],head,rows,note,method,title;
  if(tab<2){
    if(!tab){
      cards=[['FG · 半径 0.02','motion/mb_20_'+n],['光子 · 自适应','pglass/mb_20_'+(set?n:128)],['第 20 帧 · 16 × 192','references/f20']];
    }else{
      const frame=19+set;
      cards=set<3?[['FG · 匀速运动','motion/mb_'+frame+'_256'],['第 '+frame+' 帧 · '+(frame===20?'16 × 192':'8 × 128'),'references/f'+frame]]:
        set===3?[['FG · 斜坡快门','motion/ramp_20'],['加权 16 × 192','references/ramp']]:[['FG · 移动相机','camera/mb_20_256'],['8 × 256','references/camera']];
      if(set===1)cards.push(['第 20 帧 · 关闭快门','motion/closed']);
    }
    series=cards.map(([a,b])=>[a,imgs[b].profile]);
    title='FG 相对独立时间切片 · '+modes[k];head=['帧 / 条件','spp','秒','亮度 L2','能量偏差','4×4 块 L2','横向重心差 px','暗窗 / 亮窗'];
    rows=Object.entries(r.time).filter(([id])=>tab?id.includes('256')||id.includes('ramp'):id.startsWith('motion_mb_20')).map(([id,v])=>{
      const m=v[k],parts=id.split('_');
      return [id.includes('camera')?'相机':id.includes('ramp')?'斜坡':parts[2],id.includes('ramp')?256:+parts[3],secs(v.wall),pct(m.l2),pct(m.energy),pct(m.block),m.dx.toFixed(3),m.windows?m.dark+' / '+m.windows:'—'];
    });if(!tab)rows.sort((a,b)=>a[1]-b[1]);
    note='总焦散能量接近参考，但玻璃透射仍有色斑与闪烁风险。光子还包含额外漫反射，不能用这组切片给两种解法排同画质速度。';
    method='128 × 72，中心快门 0.8 帧。透射和镜反都是间接焦散的子集。亮窗为参考中有能量的 4×4 滑窗里最亮的 30%，暗窗指实测不足对应参考一半。相邻窗口重叠。';
  }else if(tab===2){
    cards=set?[['FG · 0.02','plates/layers_'+n],['FG · 0.01','plates_radius/r10_'+n],['FG · 0.005','plates_radius/r5_'+n],['光子 · 自适应','plates_photon/layers_'+n],['直视 · 去除透射片','plates/direct_'+n]]:
              [['FG · 0.01','plates_check/separate512'],['光子 · 自适应','plates_photon/layers_256']];
    if(!field)cards.push(['解析投影','truth']);
    series=cards.map(([a,b])=>[a,b==='truth'?r.truth.profile:r.layers[b].profile]);
    title='双层板 · 限定同一接收路径';head=['条件','秒','边宽 px','阴影峰值','细线第 75 列','前层能量偏差','平滑区 CV','目标 L2','跨物体峰值'];
    rows=cards.map(([a,b])=>{const v=r.layers[b];return b==='truth'?[a,'—',secs(r.truth.width),'—',r.truth.profile[15].toFixed(4),'—','—','—','—']:[a,secs(v.wall),secs(v.width),v.leak.toFixed(5),v.profile[15].toFixed(4),pct(v.front),pct(v.flat),pct(v.l2),v.wrong]});
    note='前后层没有测到跨物体错投。同一接收面内仍有阴影变宽。缩小半径改善边缘，同时提高平滑区噪声。表格与剖面始终只统计前后层目标。';
    method='96 × 96，近相机透射片 IOR 1.0001。边宽为第 16 至 79 行均值的 10% 至 90% 距离。跨物体峰值排除交界左右各一列。光子全部焦散另含多次漫反射。';
  }else if(tab===3){
    cards=set?[['FG · 直视','plates_motion/moving_direct'],['移动 · 8 × 128','references/flag_direct']]:
      [['FG · 0.02','plates_motion/moving'],['FG · 0.01','plates_check/moving'],['光子 · 自适应','plates_photon/moving'],['移动 · 8 × 128','references/flag']];
    title='移动挡板 · FG 相对各自切片';head=['条件','总焦散 L2','能量偏差','挡板剖面 L2'];rows=['moving','moving_direct'].map((a,i)=>{const v=r.time[a];return [i?'直视':'透射 · 0.02',pct(v.Caustics.l2),pct(v.Caustics.energy),pct(v.shadow_profile)]});
    note='只移动挡板。透射片与直视各用自己的时间切片。光子图仅作制作参考。';method='挡板速度 0.035 场景单位 / 帧，快门 0.8。剖面取第 35 至 60 行、第 70 至 90 列。';
  }else{
    const m=[128,256,512][set];
    cards=split?['A 直视','A 间接','B 直视','B 间接','面光照明','面光焦散'].map((label,i)=>[label,'multi_split/marked_AB','LPE_'+['Direct','Indirect','BDirect','BIndirect','FullFill','Fill'][i]]):
       [['A 300 W · B 300 W','multi/both_'+m],['A 300 W · B 30 W','multi/dim_'+m]];
    title='分灯验证 · 50 W 普通面光持续照明';
    head=['点光 B','spp','秒','Beauty L2','焦散 L2','聚光 A L2','点光 B L2','B 弱 / 强'];
    rows=Object.entries(r.multi).map(([name,v])=>[name.startsWith('dim')?'30 W':'300 W',name.split('_')[1],secs(v.wall),...[v.Combined,v.Caustics,v.LPE_A,v.LPE_B].map(m=>pct(m.l2)),v.ratio.toFixed(6)]);
    note='分灯焦散相加与全部焦散的最大相对差为 '+r.multi_checks.split.toExponential(2)+'。普通面光的焦散为零，普通照明有贡献。';
    method='误差对各自灯强的独立种子 2048 spp 参考。逐灯分区为 256 spp 同一张图，A 与 B 均启用投射。B 弱 / 强为焦散 RGB 总和之比。';
  }
  $('grid').replaceChildren();cards.forEach(([a,b,c],j)=>card(a,b,c||k,crops[+board][crop],j));
  plot(series,board);$('title').textContent=title;$('note').textContent=note;$('method').textContent=method;table('metrics',head,rows);
}
table('counts',['场景','相机 spp / 轮次','FG 发射','光子发射','光子存储','高斯拟合','FG 秒','光子秒'],Object.entries(r.production).map(([key,v])=>[key.startsWith('mb')?'运动猴头':'双层板 · FG 0.02',v.rounds,v.fg_attempts,v.photon_attempts,v.stored??'—',v.fits??'—',secs(v.fg_wall),secs(v.photon_wall)]));
draw();
</script></html>
"""
    payload = json.dumps([report,images],allow_nan=False,separators=(',',':'))
    (root/'compare.html').write_text(html.replace('__DATA__',payload),encoding='utf-8')


check_multi()
check_motion()
check_layers()
check_production()
(root/'results.json').write_text(json.dumps(report,indent=2,allow_nan=False))
make_page()
preview_launchers()
