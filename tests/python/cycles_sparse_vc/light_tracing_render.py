# SPDX-License-Identifier: Apache-2.0
"""Run on the original Untitled.blend with the local Release Blender."""
from pathlib import Path
import sys
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture, render

out = BASE / 'light_tracing'
out.mkdir(exist_ok=True)
s = fixture('pt', 'still', out)
c = s.cycles
c.samples, c.seed = 128, 41
c.light_tracing_paths = 128 * 72
bpy.context.view_layer.cycles.use_pass_caustics = True
lamp = s.objects['Light'].data.cycles


def run(name, method, marked):
    c.caustics_method = method
    lamp.is_caustics_light = marked
    bpy.context.view_layer.update()
    path = out / (name + '.exr')
    s.render.filepath = str(path)
    print('START', name, c.integrator_method, c.caustics_method, c.light_tracing_paths, flush=True)
    bpy.ops.render.render(write_still=True)
    passes = render.read_passes(path)
    print('TOTAL', name, float(passes['Combined'].sum()), float(passes['Caustics'].sum()), flush=True)
    return passes


on = run('projection', 'LIGHT_TRACING', True)
off = run('unmarked', 'LIGHT_TRACING', False)
pt = run('pt', 'MNEE', False)
lt = on['Caustics']
assert lt.max() > 0 and not off['Caustics'].any() and not pt['Caustics'].any()
np.testing.assert_allclose(off['Combined'], pt['Combined'], rtol=1e-5, atol=1e-5)
np.testing.assert_allclose(on['Combined'], off['Combined'] + lt, rtol=1e-5, atol=1e-5)
ref = np.load(BASE / 'glass_lt/linear.npz')['color_128_41_LT']
print('CHECK', np.linalg.norm(lt - ref) / np.linalg.norm(ref),
      lt.sum() / ref.sum(), np.max(abs(on['Combined'] - off['Combined'] - lt)), flush=True)

lamp.is_caustics_light = True
c.caustics_method = 'LIGHT_TRACING'
c.light_tracing_paths = 131072
s.render.resolution_x, s.render.resolution_y = 512, 288
s.render.filepath = '//projection_preview.exr'
bpy.context.view_layer.update()
bpy.ops.wm.save_as_mainfile(filepath=str(out / 'LightTracing_Suzanne.blend'), copy=True)
