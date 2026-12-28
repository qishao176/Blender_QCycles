# SPDX-License-Identifier: GPL-3.0-or-later
"""Open the editable Motion Shapes examples twice and compare their final EXRs.

Run with Python and an actual QCycles executable on an NVIDIA system.
Only a temporary copy of nodes.json is changed for the CPU reference.
--movies exports H.264 previews with no audio into a new folder.
"""
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile

root = Path(__file__).resolve().parent
examples = ('qx_motion_shapes', 'Motion-Orbit', 'Motion-Phase', 'Motion-Pulse', 'Motion-Kinetic')

if '--' not in sys.argv:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender", type=Path)
    parser.add_argument("--directory", type=Path, default=root / "win64")
    parser.add_argument("--package", type=Path, default=root / "win64/qx_motion_shapes.zip")
    parser.add_argument("--compositor", choices=["CPU", "GPU"], default="CPU")
    parser.add_argument("--movies", type=Path)
    args = parser.parse_args()
    apps = args.directory.resolve(strict=True)
    files = [str((apps / (name+'.blend')).resolve(strict=True)) for name in examples]
    package = args.package.resolve(strict=True)
    if args.movies:
        args.movies = args.movies.resolve()
        args.movies.mkdir(exist_ok=False, parents=True)

    with tempfile.TemporaryDirectory(prefix='qx_examples_') as tmp:
        parent = Path(tmp)
        reference = parent / 'qx_motion_shapes.zip'
        with zipfile.ZipFile(package) as src, zipfile.ZipFile(reference, 'x') as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == 'nodes.json':
                    spec = json.loads(data)
                    for n in spec["nodes"]:
                        assert n["compute"] == "prefer_gpu"
                        n["compute"] = "cpu"
                    data = json.dumps(spec, ensure_ascii=False).encode()
                dst.writestr(name, data)
        for backend, source in [('CPU', reference), ('GPU', package)]:
            wd = parent / backend
            wd.mkdir()
            env = dict(os.environ, BLENDER_USER_RESOURCES=str(wd), TMP=str(wd), TEMP=str(wd), TMPDIR=str(wd),
                       PYTHONDONTWRITEBYTECODE='1', OPENBLAS_NUM_THREADS='1')
            for key in ('CONFIG', 'EXTENSIONS', 'SCRIPTS', 'DATAFILES'):
                env['BLENDER_USER_'+key] = str(wd/key.lower())
            for key in ('QCYCLES_NODE_DEPS', 'BLENDER_USER_EXTENSIONS_REPOS'):
                env.pop(key, None)
            config = dict(backend=backend, package=str(source), files=files, compositor=args.compositor,
                          movies=str(args.movies) if backend == 'GPU' and args.movies else '')
            (wd/'args.json').write_text(json.dumps(config), encoding="utf8")
            subprocess.run([args.blender.resolve(strict=True), '-b', '--factory-startup', '--offline-mode',
                            '--disable-autoexec', '-t', '6', '--python-exit-code', '2', '-P', Path(__file__).resolve(),
                            '--', 'examples'], cwd=wd, env=env, check=True, timeout=1200)
            assert (wd/'complete').is_file()
    sys.exit(0)

import bpy
import numpy as np

wd = Path.cwd()
cfg = json.loads((wd/'args.json').read_text('utf8'))
ctx = bpy.context
prefs = ctx.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert not bpy.data.filepath and Path(repo.directory).resolve().is_relative_to(wd)
prefs.extensions.use_node_extensions = True
assert bpy.ops.extensions.package_install_files(filepath=cfg['package'], repo=repo.module,
                                                enable_on_install=True) == {'FINISHED'}
ui = sys.modules['bl_ext.user_default.qx_motion_shapes']
api = bpy.qcycles_nodes


def status():
    return api.status(ui.KEY)


def check(s, last):
    assert s['requests'] > last and s['backend'] == cfg['backend'] and not s['fallback'], s
    assert s['gpu_staging'] == (cfg['compositor'] == 'GPU'), s
    assert s['compilations'] == int(cfg['backend'] == 'GPU'), s


def render_sample(scene, frame, title):
    scene.frame_set(frame)
    r = scene.render
    r.filepath = str(wd/'sample.exr')
    last = status()['requests']
    start = time.perf_counter()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    elapsed = (time.perf_counter() - start)*1000
    s = status()
    check(s, last)
    im = bpy.data.images.load(r.filepath, check_existing=False)
    w, h = im.size[:]
    assert (w, h) == (r.resolution_x, r.resolution_y)
    a = np.empty(w*h*4, 'f')
    im.pixels.foreach_get(a)
    bpy.data.images.remove(im)
    a = a.reshape(h, w, 4)
    assert np.isfinite(a).all() and a[:, :, 3].max() > 0 and np.ptp(a[:, :, :3]) > .01
    reference = wd.parent / (title+'_'+str(frame)+'.npy')
    delta = alpha = 0.0
    if cfg['backend'] == 'CPU':
        np.save(reference, a)
    else:
        ref = np.load(reference, allow_pickle=False)
        diff = np.abs(a-ref)
        delta = float(diff.max())
        alpha = float(diff[:, :, 3].max())
        assert np.allclose(a, ref, rtol=2e-6, atol=2e-6), (title, frame, delta, alpha)
    print('SAMPLE', json.dumps(dict(title=title, frame=frame, w=w, h=h, backend=s['backend'],
                                     calls=s['requests']-last, render_ms=elapsed,
                                     max_error=delta, alpha_error=alpha)), flush=True)
    return a


def movie(scene, title):
    out = Path(cfg['movies'])
    name = title.removeprefix("Motion-")
    r = scene.render
    r.image_settings.media_type = 'IMAGE'
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_mode = 'RGBA'
    r.image_settings.color_depth = '8'
    r.filepath = str(out/(name+'.png'))
    last = status()['requests']
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    check(status(), last)
    if title == 'qx_motion_shapes':
        return
    r.image_settings.media_type = 'VIDEO'
    r.image_settings.file_format = 'FFMPEG'
    r.ffmpeg.format = 'MPEG4'
    r.ffmpeg.codec = 'H264'
    r.ffmpeg.constant_rate_factor = 'HIGH'
    r.ffmpeg.audio_codec = 'NONE'
    r.filepath = str(out/(name+'.mp4'))
    frames = []

    def record(sc, *_):
        s = status()
        frames.append((sc.frame_current, s['requests'], s['backend'], s['fallback'], s['generation']))

    last = status()['requests']
    bpy.app.handlers.render_write.append(record)
    try:
        assert bpy.ops.render.render(animation=True) == {'FINISHED'}
    finally:
        bpy.app.handlers.render_write.remove(record)
    sequence = list(range(scene.frame_start, scene.frame_end+1))
    assert [f[0] for f in frames] == sequence, frames
    for frame, count, backend, fallback, generation in frames:
        assert count > last and backend == 'GPU' and not fallback, (frame, backend, fallback)
        assert generation == frames[0][-1]
        last = count
    clip = bpy.data.movieclips.load(r.filepath)
    assert clip.frame_duration == len(frames) and clip.fps == 24
    assert clip.size[:] == (r.resolution_x, r.resolution_y)
    print('PASS movie', name, len(frames), clip.size[:], clip.fps, 'fps', flush=True)
    bpy.data.movieclips.remove(clip)


for filename in cfg['files']:
    path = Path(filename)
    assert bpy.ops.wm.open_mainfile(filepath=filename, use_scripts=False, load_ui=True) == {'FINISHED'}
    assert not bpy.data.libraries and not bpy.data.texts and not bpy.utils.blend_paths(absolute=False)
    assert any(a.type == 'NODE_EDITOR' and a.ui_type == 'CompositorNodeTree' for a in ctx.screen.areas)
    assert all(n.bl_idname != 'CompositorNodeOutputFile' for t in bpy.data.node_groups for n in t.nodes)
    assert any(n.get('qx_package') == ui.KEY for t in bpy.data.node_groups for n in t.nodes)
    scene = ctx.scene
    r = scene.render
    assert scene.camera and r.use_compositing and r.resolution_percentage == 100
    assert r.fps == 24 and r.fps_base == 1 and scene.frame_step == 1
    start, mid, end = scene.frame_start, scene.frame_current, scene.frame_end
    assert start < mid < end
    r.compositor_device = cfg['compositor']
    r.compositor_precision = 'FULL'
    r.image_settings.file_format = 'OPEN_EXR'
    r.image_settings.color_mode = 'RGBA'
    r.image_settings.color_depth = '32'
    r.image_settings.exr_codec = 'NONE'
    first = render_sample(scene, start, path.stem)
    for frame in ((start+mid)//2, mid, (mid+end+1)//2, end):
        sample = render_sample(scene, frame, path.stem)
        if frame == mid:
            center = sample
    assert np.max(np.abs(center-first)) > .01
    assert np.array_equal(center, render_sample(scene, mid, path.stem)), path
    print('PASS scene', path.name, cfg['backend'], 'rewind exact', flush=True)
    if cfg['movies']:
        movie(scene, path.stem)
(wd/'complete').touch()
