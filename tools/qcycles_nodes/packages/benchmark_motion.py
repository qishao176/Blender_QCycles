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
    parser.add_argument("--cases", default="path,path_fx,vector_stack,stroke_style,radial_fill,vector_curve,repeater,combine")
    args = parser.parse_args()
    if args.repeat < 1 or not re.fullmatch(r'[1-9][0-9]*x[1-9][0-9]*', args.size):
        parser.error('positive --repeat and --size WIDTHxHEIGHT required')
    if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9._-]*(,[a-zA-Z][a-zA-Z0-9._-]*)*', args.cases):
        parser.error('expected a comma-separated list of case names')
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
ui.shapes.select(t,path)
stack=ui.stack.new_stack(t,sc)
for kind,values in [('TRANSFORM',dict(scale_x=.45,scale_y=.58,x=w*.145)),
                    ('REPEAT',dict(count=9,turn=.6981317,x=0,offset=-.32)),
                    ('TWIST',dict(turn=.37))]:
    layer=ui.stack.edit(stack,'ADD',kind=kind)
    for name,v in values.items():
        ui.stack.socket(stack,layer,name).default_value=v
ui.shapes.select(t,path)
styled=ui.stroke.add(t)
for i,v in enumerate((2,1,3.1,28.5,14.1,3,11,2.5,9,-13.25),7):
    styled.inputs[i].default_value=v
target={}
for kind,n in [('path',path),('path_fx',fx),('vector_curve',vec),
               ('vector_stack',stack),('stroke_style',styled)]:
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
# Test nonuniform image bounds, different combinations of single-value inputs,
# multiple masks from the same stage and the shading of a processed outline.
for tag,source in [('sparse',styled.outputs[0]), ('empty',image((0,0,0,0)))]:
    n=api.new(t,ui.KEY,'repeater')
    t.links.new(source,n.inputs[0])
    for i,v in enumerate((5.5,.8,-9.5,12.8,.72,.75,-11,25,.65,.8),1):
        n.inputs[i].default_value=v
    target[tag]=n.outputs[0]
for i in (0,1):
    n=api.new(t,ui.KEY,'combine')
    n.inputs[i].default_value=.41
    t.links.new(styled.outputs[2],n.inputs[1-i])
    target['constant_mask'+str(i)]=n.outputs[3]
n=api.new(t,ui.KEY,'radial_fill')
n.inputs[0].default_value=.34
t.links.new(base,n.inputs[1])
n.inputs[2].default_value=(2.2,.67,1.6,.87)
target['broadcast']=n.outputs[0]
n=api.new(t,ui.KEY,'combine')
t.links.new(stack.outputs[1],n.inputs[0])
t.links.new(stack.outputs[2],n.inputs[1])
target['multi_mask']=n.outputs[1]
relief=ui.create(t,sc,'path',vector=True,reference=path.curve,preview=False)
t.links.new(styled.outputs[2],relief.inputs[0])
t.links.new(styled.outputs[0],relief.inputs[1])
target['style_light']=relief.outputs[2]
target['style_relief']=relief.outputs[0]
if 'dense' in cfg['cases'].split(','):
    # Exceed only the per-row CUDA sorting budget without a huge frame.
    # The next ordinary input must still use the same package's GPU path.
    origin = ui.create(t, sc, 'path', preview=False)
    origin.curve.splines.clear()
    spline = origin.curve.splines.new('BEZIER')
    spline.bezier_points.add(64)
    for i, point in enumerate(spline.bezier_points):
        point.co = (i-32, 2 if i % 2 else -2, 0)
        point.handle_left_type = point.handle_right_type = 'VECTOR'
        point.radius = 1
    origin.inputs[3].default_value = 1
    layer = ui.stack.new_stack(t, sc)
    slot = ui.stack.edit(layer, 'ADD', kind='REPEAT', step=0)
    ui.stack.socket(layer, slot, 'count').default_value = 129
    target['dense'] = layer.outputs[2]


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
    if cfg['mode']=='missing':
        assert s['backend']=='CPU' and s['fallback']=='GPU_UNAVAILABLE',s
        assert s['pid'] and s['compilations']==0,s
        if pre['requests']:
            assert s['generation']==pre['generation'] and s['pid']==pre['pid'],s
    if save:
        im=bpy.data.images.load(r.filepath,check_existing=False)
        assert tuple(im.size)==(w,h),im.size[:]
        pixels=np.empty(w*h*4,'f')
        im.pixels.foreach_get(pixels)
        bpy.data.images.remove(im)
        assert np.isfinite(pixels).all(),tag
        pixels=pixels.reshape(h,w,4)
        if tag.endswith('_again'):
            ref=np.load(out/(tag[:-6]+'.npy'))
            assert np.array_equal(pixels,ref),(tag,float(np.abs(pixels-ref).max()))
        else:
            np.save(out/(tag+'.npy'),pixels)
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
        fresh = status()['requests'] == 0
        cold,first=run(effect,cfg['exr'])
        trials=[]
        for _ in range(cfg['repeat']):
            row,s=run(effect,False)
            trials.append(row)
        if cfg['exr']:
            run(effect+'_again',True)
        if cfg['mode']=='missing' and effect in ('path','vector_curve','repeater','stroke_style','vector_stack'):
            assert all(row['calls']==1 for row in trials), trials
            assert cold['calls']==(2 if fresh else 1), cold
        median={k:statistics.median(a[k] for a in trials) for k in trials[0]}
        print('MEASURE',effect,s['backend'],s['fallback'],median,flush=True)
        log.write(json.dumps(dict(effect=effect, mode=cfg['mode'], compositor=cfg['compositor'],
                                  cold=cold, first_request=fresh, trials=trials, median=median, status=s))+'\n')
        log.flush()

if cfg['mode'] == 'missing':
    # A new registration must not inherit the previous device result. The
    # synthetic process-wide device mask remains in effect for both attempts.
    owner = ui.__name__
    generation = status()['generation']
    assert bpy.ops.preferences.addon_disable(module=owner) == {'FINISHED'}
    assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
    assert status()['requests'] == 0
    t.links.new(path.outputs[0], dest.inputs[0])
    probe, reenabled = run('enable', False)
    repeat, final = run('reuse', False)
    assert probe['calls'] == 2 and repeat['calls'] == 1
    assert generation != reenabled['generation'] == final['generation']
    print('PASS one device probe per registration', flush=True)
