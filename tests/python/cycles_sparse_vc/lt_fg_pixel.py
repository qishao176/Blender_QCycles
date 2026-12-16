# SPDX-License-Identifier: Apache-2.0
"""Compare camera-side FG pixels against the same glass splitter with no camera prefix."""
from pathlib import Path
import sys
import os
import json
import bpy
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, render

root = BASE/'fg_plus'
tag = sys.argv[sys.argv.index('--') + 1]
out = root/'pixel'/tag
out.mkdir(parents=True,exist_ok=True)
rows = {}
for key, folder in [('direct','events'),('mirror','events_mirror'),('glass','events_fg'),('photon','events_photon')]:
    bpy.ops.wm.open_mainfile(filepath=str(root/'compat'/folder/'RT.blend'),load_ui=False)
    s = bpy.context.scene
    render.set_device(s, 'CUDA' if '--cuda' in sys.argv else 'OPTIX')
    c = s.cycles
    if key == 'photon':
        c.use_photon_cache = True
        c.photon_caustics_separate_sampling = True
        c.photon_caustics_samples = c.samples
    for rad in ([.018] if key=='photon' else [.001,.018,0.]):
        name = key+'_'+str(rad)
        c.light_tracing_radius = rad or .018
        c.light_tracing_reflections = bool(rad)
        path = out/(name+'.exr')
        s.render.filepath = str(path)
        pre = out/(name+'.rgba')
        prefix = 'CYCLES_PHOTON' if key == 'photon' else 'CYCLES_LT'
        os.environ[prefix + '_TEST_PREVIEW_FILE'] = str(pre)
        os.environ[prefix + '_TEST_PREVIEW_PASS'] = 'Caustics'
        if rad == .001 or key=='photon':
            bpy.ops.wm.save_as_mainfile(filepath=str(out/(key+'.blend')),copy=True,relative_remap=False)
        assert 'FINISHED' in bpy.ops.render.render(write_still=True)
        a = {k.removeprefix('LPE_'):v for k,v in render.read_passes(path).items()}
        im = a['Caustics']
        assert np.isfinite(im).all()
        assert np.allclose(im, a['T']+a['R'], rtol=1e-4,atol=1e-6)
        aligned = im[:,::-1] if key=='mirror' else im
        roi = aligned[25:71,60:85].mean(axis=2)
        row = rows[name] = dict(rgb=float(im.sum()), peak=float(im.max()), holes=float((roi==0).mean()),
                                cv=float(roi.std()/max(roi.mean(),1e-9)), active=int((im[:,:,0]>0).sum()))
        if pre.exists():
            capture = np.fromfile(pre,np.float32).reshape(96,96,-1)[::-1,:,:3]
            row['preview_error'] = float(np.abs(capture-im).sum()/max(im.sum(),1e-8))
        print('PIXEL',name,row,flush=True)
        (out/'stats.json').write_text(json.dumps(rows,indent=2))
