# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure clean Blender renders, including the QCycles worker round trip."""
from pathlib import Path
import argparse
import os
import sys
import subprocess
import tempfile
import json
import time
import statistics
import re
import zipfile

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--mode", choices=["stock", "cpu", "gpu", "missing"], default="stock")
    parser.add_argument("--size", default="1920x1080")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--compositor", choices=['CPU', 'GPU'], default="CPU")
    parser.add_argument("--exr", action="store_true")
    parser.add_argument("--cases", default="path,path_fx,radial_fill,vector_curve,repeater,combine")
    args = parser.parse_args()
    assert args.repeat > 0 and re.fullmatch(r'[a-zA-Z0-9.,_-]+',args.cases)
    out = args.out.resolve()
    out.mkdir(exist_ok=False, parents=True)
    with tempfile.TemporaryDirectory(prefix='motion_gpu_') as tmp:
        work = Path(tmp)
        env = dict(os.environ,TEMP=tmp,TMP=tmp,TMPDIR=tmp,BLENDER_USER_RESOURCES=tmp,
                   PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1')
        for key in ('CONFIG','EXTENSIONS','SCRIPTS','DATAFILES'):
            env['BLENDER_USER_'+key]=str(work/key.lower())
        for key in ('QCYCLES_NODE_DEPS','BLENDER_USER_EXTENSIONS_REPOS'):
            env.pop(key,None)
        if args.mode == 'missing':
            env['CUDA_VISIBLE_DEVICES']='-1'
        pkg = args.package.resolve(strict=True)
        if args.mode in {'cpu','gpu'}:
            # Only the temporary manifest differs. Both runs use the same worker binary.
            copy=work/'qx_motion_shapes.zip'
            with zipfile.ZipFile(pkg) as src, zipfile.ZipFile(copy,'x') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='nodes.json':
                        obj=json.loads(data)
                        for node in obj['nodes']:
                            node['compute']=args.mode
                        data=json.dumps(obj, ensure_ascii=False).encode()
                    dst.writestr(name,data)
            pkg=copy
        cfg=dict(vars(args),package=str(pkg),out=str(out),blender=str(args.blender))
        (work/'config.json').write_text(json.dumps(cfg),encoding='utf8')
        subprocess.run([args.blender.resolve(strict=True),'-b','--factory-startup','--disable-autoexec',
                        '--offline-mode','-t','6','--python-exit-code','2','-P',Path(__file__).resolve(),
                        '--','benchmark'],env=env,cwd=work,check=True,timeout=900)
    sys.exit(0)

import bpy
import numpy as np
cfg=json.loads(Path('config.json').read_text('utf8'))
out=Path(cfg['out'])
ctx=bpy.context
prefs=ctx.preferences
repo=next(r for r in prefs.extensions.repos if r.module=='user_default')
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
prefs.extensions.use_node_extensions=True
assert bpy.ops.extensions.package_install_files(filepath=cfg['package'],repo=repo.module,enable_on_install=True)=={'FINISHED'}
ui=sys.modules['bl_ext.user_default.qx_motion_shapes']
api=bpy.qcycles_nodes
sc=ctx.scene
r=sc.render
w,h=map(int,cfg['size'].split('x'))
r.resolution_x,r.resolution_y,r.resolution_percentage=w,h,100
r.use_compositing=True
r.compositor_device=cfg['compositor']
r.compositor_precision='FULL'
r.engine='CYCLES'
sc.cycles.device='CPU'
sc.cycles.samples=1
sc.cycles.use_denoising=False
r.film_transparent=True
r.image_settings.file_format='OPEN_EXR'
r.image_settings.color_mode='RGBA'
r.image_settings.color_depth='32'
r.image_settings.exr_codec='NONE'
for o in list(sc.objects):
    if o.type!='CAMERA':bpy.data.objects.remove(o,do_unlink=True)
t=bpy.data.node_groups.new("Benchmark","CompositorNodeTree")
t.interface.new_socket(name='Image',in_out='OUTPUT',socket_type='NodeSocketColor')
sc.compositor_effects.new("Motion").node_group=t
dest=t.nodes.new("NodeGroupOutput")
path=ui.create(t,sc,'ellipse',w=w*.62,h=h*.75,x=-.02*w,preview=False)
path.inputs[1].default_value=(1.8,.21,.015,.81)
path.inputs[2].default_value=(.05,.53,2.5,.73)
path.inputs[3].default_value=18.25
path.curve.splines[0].bezier_points[0].radius=1.8
fx=ui.motion.add_effect(t,'path_fx')
for i,v in [(5,.91),(7,.155),(8,21),(9,7),(10,7.1),(11,.15),(12,.22),(13,.6),(14,69),(18,11.5),(19,12),(20,3.0)]:
    fx.inputs[i].default_value=v
vec=ui.create(t,sc,'path',vector=True,reference=path.curve,preview=False)
for idx,v in [(3,37.1),(4,33.1),(5,7.25),(6,133)]:
    vec.inputs[idx].default_value=v
inputs=path.inputs[0].links[0].from_socket
def image(color):
    im=t.nodes.new('CompositorNodeBlankImage')
    im.inputs["Size"].default_value=inputs.node.inputs["Size"].default_value
    im.inputs["Color"].default_value=color
    return im.outputs[0]
base=image((.08,.035,1.27,.63))
mask=image((.825,.825,.825,1))
target={}
for kind in ('path','path_fx','vector_curve'):
    n={'path':path,'path_fx':fx,'vector_curve':vec}[kind]
    for i in range(3):
        target[kind+('' if not i else str(i))]=n.outputs[i]
for name in ('fill','stroke','gradient_fill','gradient_stroke','radial_fill','radial_stroke'):
    n=api.new(t,ui.KEY,name)
    t.links.new(mask,n.inputs[0])
    if name.endswith('stroke'):t.links.new(base,n.inputs[1])
    n.inputs[2].default_value=(3.3,.34,.04,.6)
    if len(n.inputs)>4:
        n.inputs[4].default_value=(.32,1.3,.74,.4)
        n.inputs[6].default_value=w*.75
    target[name]=n.outputs[0]
n=api.new(t,ui.KEY,'combine')
t.links.new(mask,n.inputs[0])
t.links.new(base,n.inputs[1])
for i in range(4):target['combine'+('' if not i else str(i))]=n.outputs[i]
n=api.new(t,ui.KEY,'repeater')
t.links.new(base,n.inputs[0])
for i,v in enumerate((18.7,-.6,4.25,-3.25,.283,.967,-19,7,.15,.36),1):n.inputs[i].default_value=v
target['repeater']=n.outputs[0]
def status():return api.status(ui.KEY)
def run(tag,save):
    r.filepath=str(out/(tag+'.exr'))
    pre=status()
    tic=time.perf_counter()
    assert bpy.ops.render.render(write_still=save)=={'FINISHED'}
    ms=(time.perf_counter()-tic)*1e3
    s=status()
    assert s['gpu_staging']==(cfg['compositor']=='GPU'),s
    assert s['requests']>pre['requests'] and (s['width'],s['height'])==(w,h),s
    if cfg['mode'] in ('gpu','cpu'):
        assert s['backend']==cfg['mode'].upper() and not s['fallback'],s
    if cfg['mode']=='gpu':assert s['compilations']==1,s
    if cfg['mode']=='missing':assert s['backend']=='CPU' and s['fallback']=='UNSUPPORTED',s
    if save:
        im=bpy.data.images.load(r.filepath,check_existing=False)
        assert tuple(im.size)==(w,h),im.size[:]
        pixels=np.empty(w*h*4,'f')
        im.pixels.foreach_get(pixels)
        bpy.data.images.remove(im)
        assert np.isfinite(pixels).all(),tag
        np.save(out/(tag+'.npy'),pixels.reshape(h,w,4))
    result={k[:-2]+'ms':(s[k]-pre[k])/1e6 for k in ('exchange_ns','validation_ns','packing_ns','allocation_ns')}
    result['render_ms']=ms
    result['calls']=s['requests']-pre['requests']
    return result,s
with (out/'results.jsonl').open('w',encoding='utf8') as log:
    for effect in cfg['cases'].split(','):
        if effect.startswith("rel_"):
            _,part,depth,angle,bevel,over=effect.split("_")
            for idx,v in ((3,depth),(4,angle),(5,bevel)):
                vec.inputs[idx].default_value=float(v)
            for idx in (0,1):
                for link in list(vec.inputs[idx].links):
                    t.links.remove(link)
            if over!="native":
                t.links.new(fx.outputs[2],vec.inputs[0])
                t.links.new(fx.outputs[0],vec.inputs[1])
            target[effect]=vec.outputs[int(part)]
        t.links.new(target[effect],dest.inputs[0])
        cold,first=run(effect,cfg['exr'])
        trials=[]
        for _ in range(cfg['repeat']):
            row,s=run(effect,False)
            trials.append(row)
        median={k:statistics.median(a[k] for a in trials) for k in trials[0]}
        print('MEASURE',effect,s['backend'],s['fallback'],median,flush=True)
        log.write(json.dumps(dict(effect=effect,cold=cold,trials=trials,median=median,status=s))+'\n')
        log.flush()
