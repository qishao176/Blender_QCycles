# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import sys
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from point_probe import render, WIDTH, SIZE, REFLECTANCE
from point_reference import integral

root = Path(sys.argv[sys.argv.index('--')+1]).resolve()
step = WIDTH/SIZE
# Virtual point at 2.35, projected through the two mirrors.
front = integral(2.11/.7,(24*step,.055*2.11/.35/.7,-.5,.5),REFLECTANCE)/.7**2
front[32:64,82:85] = 0
scale = 2.11/1.95/.7
front -= integral(2.11/.7, np.array([34*step*.5,37*step*.5,-.07,.07])*scale,
                  REFLECTANCE)/.7**2
rear = integral(2.35,(-.035*2.35/.35,24*step*.7*2.35/2.11,
                      -.05*2.35/.35,.05*2.35/.35),REFLECTANCE)
truth = (front+rear).mean(2)
def measure(v):
    p = v[8:88].mean(0)
    a = p[72:74].mean()
    def cross(level):
        i = 72 if p[72]>=level*a else 73
        return i-.5+(level*a-p[i-1])/(p[i]-p[i-1])
    roi = v[8:88,72:82]
    ratio = np.lib.stride_tricks.sliding_window_view(roi,(4,4)).sum((2,3))/np.lib.stride_tricks.sliding_window_view(truth[8:88,72:82],(4,4)).sum((2,3))
    return dict(front=v[:,72:].sum()/truth[:,72:].sum()-1,
                rear=v[:,:67].sum()/truth[:,:67].sum()-1,
                leak=v[16:80,67:72].max(), flag=v[32:64,82:85].max(),
                min4=ratio.min(),dark4=int((ratio<.5).sum()),width=cross(.9)-cross(.1),
                flag_inner=v[33:63,83].max(),flag_mean=v[32:64,82:85].mean()/a,
                l2=np.linalg.norm(v-truth)/np.linalg.norm(truth))
rows = {}
arrays = {'truth':truth}
for n in [128,256,512,4096]:
    group = []
    for seed in ([211] if n==4096 else [41,73,107]):
        name = f'image_{seed}_{n}'
        folder = root/'ref' if n==4096 else root
        img = render.read_passes(folder/(name+'.exr'))
        lt = 2*np.float64(img['Emission']).mean(2)
        arrays[name] = lt
        row = measure(lt)
        row['paired'] = measure(lt*.5+np.float64(img['Environment']).mean(2))
        meta = json.loads((folder/(name+'.json')).read_text())
        row.update(gpu=meta['gpu'],wall=meta['wall'])
        rows[name] = row
        group.append([x for k,x in row.items() if k!='paired'])
    print(n,list(row),np.round(np.mean(group,0),6),flush=True)
    print('max leak flag, dark',np.max(group,0)[[2,3,5]])
print('profile',np.round(arrays['image_211_4096'][34:62].mean(0)[65:87],4),truth[48,72])
(root/'results.json').write_text(json.dumps(rows,indent=2,allow_nan=False))
np.savez(root/'lt.npz',**arrays)
