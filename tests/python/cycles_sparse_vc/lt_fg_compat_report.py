# SPDX-License-Identifier: Apache-2.0
"""Offline summary. All image comparisons are derived from the linear multilayer EXRs."""
import base64
import html
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from glass_render import BASE,render

root = BASE/'fg_plus'/'compat'
rows = []
reports = {}
for path in root.glob('*/results.json'):
    reports[path.parent.name] = json.loads(path.read_text(encoding='utf8'))
assert reports


def section(title, cases, shots, key='Caustics'):
    data = []
    for case in cases:
        for name in shots:
            path = root/case/(name+'.exr')
            if not path.exists():
                continue
            rgb = render.read_passes(path)[key]
            data.append((case,name,rgb))
    if not data:
        return
    scale = max(np.percentile(v[v>0], 98) if (v>0).any() else 0 for _,_,v in data)
    assert scale>0
    rows.append(f'<h2>{title}</h2><p>{key} · 同组共用显示尺度 {scale:.4g}</p><section>')
    for case, name, rgb in data:
        preview = np.uint8(np.clip(rgb/scale,0,1)**(1/2.2)*255)
        encoded = base64.b64encode(preview.tobytes()).decode()
        h,w = rgb.shape[:2]
        rgb_sum = float(rgb.sum(dtype=np.float64))
        rows.append(f'<figure><canvas width="{w}" height="{h}" data-rgb="{encoded}"></canvas>'
                    f'<figcaption><a href="{case}/{name}.exr">{name}</a>　{rgb_sum:.5g}<br>{case}</figcaption></figure>')
    rows.append('</section>')


section('灯光关联 · A 灯', ['links','links_fg'], ['open','include_left','exclude_left','only_receiver'],'LPE_A')
section('阴影关联 · A 灯', ['links','links_fg'], ['open','blocked','include_blocker','exclude_blocker'],'LPE_A')
section('光子增益', ['gain','gain_fg'], ['half','unit','double','muted'])
section('平滑细分与法向贴图', ['controls'], ['smooth','map','ignore_map','flat'])
section('粗糙玻璃', ['controls'], ['smooth','rough','forced','restore_rough'])
section('只看灯端直视 · 法向与粗糙度', ['controls'], ['smooth','map','ignore_map','forced'],'LPE_Direct')
section('面光照粗糙反射面 · 主图', ['finite_rough'], ['ideal','native','forced','rejected'],'Combined')
section('玻璃投射事件 · 左反射，右透射', ['events','events_fg','events_photon','events_photon_fg'],
        ['RT','R','T','off'])
section('镜中玻璃投射事件 · 左右翻转', ['events_mirror','events_photon_mirror'], ['RT','R','T','off'])
section('弱反射 LPE · 512 spp', ['events_flux','events_photon_flux'], ['full_41','full_137'],'LPE_R')
section('面光 · 矩形与椭圆', ['area'], ['rectangle180','rectangle35','ellipse180','ellipse35'])
section('面光 · 零发散', ['area'], ['rectangle0','ellipse0'])
section('原色散猴头', ['regression'], ['both_128'])
rows.append('<h2>逐项结果</h2>')
for name, d in sorted(reports.items()):
    failed = [k for k,v in d['checks'].items() if not v['passed']]
    rows.append(f'<details><summary>{name}　{len(d["checks"])-len(failed)} / {len(d["checks"])}　'
                f'<a href="{name}/results.json">JSON</a></summary>')
    rows.append('<table><tr><th>项目</th><th>实测</th><th>预期</th><th>容差</th></tr>')
    for key, v in d['checks'].items():
        color = '#a8f0cc' if v['passed'] else '#ff938e'
        rows.append(f'<tr style="color:{color}"><td>{html.escape(key)}</td>'
                    f'<td>{v["value"]:.6g}</td><td>{v["expected"]:.6g}</td><td>{v["tolerance"]:.3g}</td></tr>')
    rows.append('</table></details>')
(root/'results.json').write_text(json.dumps(reports,indent=2),encoding='utf8')
(root/'compare.html').write_text("""<!doctype html><meta charset="utf-8"><title>QCycles · LT + FG</title>
<style>body{background:#131a22;color:#e6eaf2;font:16px/1.6 system-ui;max-width:1120px;margin:auto;padding:3vw}
a{color:#8dd5ff}h2{margin:2em 0 0}section{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}
figure{margin:0}canvas{width:100%;image-rendering:pixelated}figcaption,p{color:#b9c8d8}
td,th{text-align:left;padding:4px 16px}summary{cursor:pointer;padding:5px}</style>
<h1>QCycles　灯端投影与间接焦散</h1><p>RTX 5070 · OptiX　种子 41，弱反射另测 137　F12 线性未降噪 EXR。
图下数字是原始 RGB 总和。预览使用 1/2.2 幂次，点击图名打开 EXR。_fg 在相机前加入透射片。
_mirror 使用理想反射镜。光子与投影使用不同估计器，四档检查在各自组内进行。</p>
<p>链接和增益 32 spp，玻璃四档 64 spp，每轮 16,384 条灯路。面光积分 16 spp，4,096 条灯路。
猴头回归沿用 128 spp 和每轮 9,216 条灯路。图中挡板仍遮挡反射回程，法向和粗糙度只覆盖灯端。
详细参数及每帧墙钟在页面末尾的 JSON 中。渲染期间后台仍在预热其他几何配置，耗时仅供核查。</p>"""+''.join(rows)+"""
<script>for(const c of document.querySelectorAll('canvas')){const x=c.getContext('2d'),p=x.createImageData(c.width,c.height),
b=atob(c.dataset.rgb);for(let i=0,j=0;i<b.length;){for(let k=0;k<3;k++)p.data[j++]=b.charCodeAt(i++);p.data[j++]=255}
x.putImageData(p,0,0)}</script>""",encoding='utf8')
print('COMPAT_REPORT', root, len(reports), flush=True)
for name, scene in [('Mirror','events_mirror/RT'), ('Transmission','events_fg/RT'),
                    ('Links','links_fg/exclude_blocker'), ('Glass','controls/map')]:
    assert (root/(scene+'.blend')).is_file()
    (root/('Open_'+name+'.cmd')).write_text(
        '@echo off\nsetlocal\n'
        'set "OPTIX_CACHE_PATH=%~dp0..\\..\\cache\\optix"\n'
        'set "CYCLES_CACHE_PATH=%~dp0..\\..\\cache\\cycles"\n'
        'set "CUDA_CACHE_PATH=%~dp0..\\..\\cache\\cuda"\n'
        'set "QCYCLES_LT_FG=gather"\n'
        'start "" "%~dp0..\\..\\..\\..\\bin\\Release\\blender.exe" --disable-autoexec "%~dp0'+
        scene.replace('/', '\\')+'.blend"\n',encoding='ascii')
