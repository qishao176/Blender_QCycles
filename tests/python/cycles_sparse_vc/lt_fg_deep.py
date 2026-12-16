# SPDX-License-Identifier: Apache-2.0
"""Check flattened Simple Deep Color against a matched flat EXR, without changing the fixture."""
import sys
from pathlib import Path

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0,str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture, render

out = BASE/'fg_plus'/'simple_deep'
out.mkdir(exist_ok=True)
s = fixture('pt','still',out)
c = s.cycles
c.caustics_method = 'LIGHT_TRACING'
c.light_tracing_reflections = c.use_photon_guiding = True
c.use_auto_tile = c.use_gpu_guiding = False
c.samples,c.seed,c.light_tracing_paths = 32,41,9216
c.photon_cache_order = 'BEFORE'
c.photon_caustics_radius = .02
c.time_limit = 0
c.deep_simple_mode = True
s.objects['Plane'].cycles.is_caustics_receiver = False
lamp = s.objects['Light'].data.cycles
fmt = s.render.image_settings


def flatten(path):
    image = oiio.ImageInput.open(str(path))
    try:
        spec = image.spec()
        print('DEEP_SPEC',spec.deep,spec.channelnames,flush=True)
        assert spec.deep and (spec.width,spec.height)==(128,72)
        rgba = [spec.channelindex(k) for k in 'RGBA']
        assert min(rgba)>=0
        deep = image.read_native_deep_image()
        rgb = np.zeros((spec.height*spec.width,3))
        for p in range(len(rgb)):
            t = 1
            for j in range(deep.samples(p)):
                values = [deep.deep_value(p,k,j) for k in rgba]
                rgb[p] += t*np.array(values[:3])
                t *= 1-values[3]
        return rgb.reshape(spec.height,spec.width,3)
    finally:
        image.close()


for marked in (True,False):
    lamp.is_caustics_light = marked
    bpy.context.view_layer.update()
    fmt.media_type = 'DEEP_EXR'
    fmt.file_format = 'DEEP_EXR'
    fmt.color_depth = '32'
    s.render.filepath = str(out/('on.exr' if marked else 'off.exr'))
    bpy.ops.render.render(write_still=True)
    deep = flatten(s.render.filepath)
    if marked:
        on = deep
    else:
        delta = on-deep
lamp.is_caustics_light = True
bpy.context.view_layer.cycles.use_pass_caustics = True
fmt.media_type = 'MULTI_LAYER_IMAGE'
fmt.file_format = 'OPEN_EXR_MULTILAYER'
fmt.color_depth = '32'
s.render.filepath = str(out/'flat.exr')
bpy.ops.render.render(write_still=True)
flat = render.read_passes(s.render.filepath)
ca = flat['Caustics']
error = np.linalg.norm(delta-ca)/np.linalg.norm(ca)
print('SIMPLE_DEEP',on.sum(),delta.sum(),ca.sum(),error,flush=True)
assert ca.sum()>0 and error < 1e-4
