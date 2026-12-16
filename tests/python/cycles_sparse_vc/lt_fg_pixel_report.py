# SPDX-License-Identifier: Apache-2.0
"""Read the saved linear EXRs in Blender Python. Do not rerender the baseline."""
import base64
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, render

root = BASE/'fg_plus'/'pixel'
ref = render.read_passes(root.parent/'compat/events_flux/full_137.exr')['LPE_T']
# Use only the interior of the bright transmitted patch. The plate is seen
# through a nearly index-matched pane or a horizontally flipped plane mirror.
mask = np.zeros(ref.shape[:2], bool)
mask[27:69,61:81] = True
mask &= ref.mean(axis=2) > .15
assert mask.sum() > 600
rows = {}
html = ['''<!doctype html><meta charset="utf-8"><title>LT + FG · 像素覆盖</title>
<style>body{margin:3rem auto;max-width:1080px;background:#15181e;color:#e7effa;font:16px system-ui}
section{display:flex;gap:16px}figure{margin:0}canvas{width:100%;image-rendering:pixelated}
a{color:#88d5c6}h2{margin-top:2rem}figcaption{line-height:1.8}</style>
<h1>LT + FG　镜中焦散的像素覆盖</h1>
<p>RTX 5070 · OptiX　96 × 96　64 spp × 16,384 条灯路　种子 41　未降噪</p>
<p>同尺度显示 Caustics，点击标题查看线性 EXR。空洞只统计透射亮区内部，镜中按左右翻转匹配。
大半径仅作边缘对照。弱反射在另一侧。</p>''']
for key, title in [('direct','直视'), ('mirror','镜中'), ('glass','透过折射片')]:
    html.append(f'<h2>{title}</h2><section>')
    for tag, radius, caption in [('before','.001','修复前'), ('after','.001','修复后'),
                                 ('after','.018','大半径对照')]:
        name = f'{tag}/{key}_0{radius}.exr'
        a = render.read_passes(root/name)
        im = a['Caustics']
        view = im[:,::-1] if key == 'mirror' else im
        roi = view.mean(axis=2)[mask]
        lpe = float(np.abs(im - (a['LPE_T'] + a['LPE_R'])).sum()/im.sum())
        # Empty region between the two illuminated patches, excluding boundaries.
        gap = float(view[:,45:51].sum()/im.sum())
        data = dict(holes=float((roi == 0).mean()), cv=float(roi.std()/roi.mean()),
                    rgb=float(im.sum()), peak=float(im.max()), lpe=lpe, gap=gap,
                    active=int((im[:,:,0]>0).sum()), mask_pixels=int(mask.sum()))
        rows[name] = data
        print(name, data, flush=True)
        b64 = base64.b64encode(np.uint8(255*np.clip(im,0,1)**(1/2.2)).tobytes()).decode()
        html.append(f'''<figure><canvas width="96" height="96" data-p="{b64}"></canvas>
            <figcaption><a href="{name}">{caption} · 0{radius}</a><br>
            空洞 {data['holes']:.2%}　峰值 {im.max():.3f}<br>RGB 总和 {im.sum():.2f}</figcaption></figure>''')
        assert lpe < 1e-5
        if tag == 'after':
            old = render.read_passes(root/('before/'+name.split('/')[1]))
            if key == 'direct' or radius == '.018':
                data['relative_change'] = float(np.linalg.norm(im-old['Caustics'])/np.linalg.norm(im))
            off = render.read_passes(root/f'after/{key}_0.0.exr')
            data['beauty_delta_residual'] = float(np.linalg.norm(
                (a['Combined']-off['Combined'])[:,:,:3] - (im-off['Caustics']))/np.linalg.norm(im))
    html.append('</section>')
html.append('''<script>for(const c of document.querySelectorAll('canvas')){
const ctx=c.getContext('2d'),p=atob(c.dataset.p),im=ctx.createImageData(96,96);
for(let i=0;i<96*96;i++){for(let k=0;k<3;k++)im.data[i*4+k]=p.charCodeAt(i*3+k);im.data[i*4+3]=255}
ctx.putImageData(im,0,0)}</script>''')
(root/'compare.html').write_text(''.join(html), encoding='utf8')
(root/'comparison.json').write_text(json.dumps(rows,indent=2))
