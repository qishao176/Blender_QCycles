# SPDX-License-Identifier: Apache-2.0
"""F12 perspective LT lens check using an independent quadrature of shifted pinholes."""
import json
import math
import sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, render

root = BASE/'fg_plus'/'pixel'/'tiles'/'suzanne'
out = BASE/'fg_plus'/'dof'/'frames'
out.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.open_mainfile(filepath=str(root/'Suzanne.blend'), load_ui=False)
s = bpy.context.scene
render.set_device(s,'OPTIX')
c, obj = s.cycles, s.camera
cam = obj.data
cam.dof.focus_object = None
cam.dof.aperture_ratio = 1
cam.dof.aperture_blades = 0
cam.dof.aperture_fstop = .45
focus = max(.1, .5*(obj.location-s.objects['Cube'].location).length)
cam.dof.focus_distance = focus
origin, sx, sy = obj.location.copy(), cam.shift_x, cam.shift_y
assert cam.sensor_fit != 'VERTICAL'
print('LENS',obj.name,cam.lens,focus,cam.sensor_width,c.light_tracing_paths,flush=True)
keys = ['Caustics','LPE_Direct','LPE_Mirror','LPE_TransmitOnly']


def frame(name):
    s.render.filepath = str(out/(name+'.exr'))
    bpy.context.view_layer.update()
    assert 'FINISHED' in bpy.ops.render.render(write_still=True)
    a = render.read_passes(s.render.filepath)
    np.testing.assert_allclose(a['Caustics'],a['LPE_Direct']+a['LPE_Indirect'],rtol=5e-5,atol=2e-5)
    print('LENS_SUM',name,[round(float(a[k].sum()),4) for k in keys],flush=True)
    return a


cam.dof.use_dof = False
pin = frame('pin')
old = render.read_passes(root/'Suzanne_tiles.exr')
for k in ['Combined']+keys:
    np.testing.assert_allclose(pin[k],old[k],atol=3e-5,rtol=2e-4)
print('PINHOLE_REGRESSION_OK',flush=True)
cam.dof.use_dof = True
s.render.filepath = str(out/'preview.exr')
bpy.ops.wm.save_as_mainfile(filepath=str(out/'Suzanne_DOF.blend'), copy=True, relative_remap=False)
lens = frame('lens')
c.use_auto_tile = False
full = frame('full')
for k in ['Combined']+keys:
    np.testing.assert_allclose(lens[k],full[k],atol=3e-5,rtol=2e-4)
print('DOF_TILES_OK',flush=True)

# Average independent pinhole cameras on the real aperture. Compensate shift
# at the focus plane. Each view gets a disjoint light walk seed.
cam.dof.use_dof = False
n = 16
c.samples, c.photon_caustics_samples = 2, 16
s.render.use_persistent_data = True
ref = {k:np.zeros_like(lens[k],dtype=np.float64) for k in keys}
for i in range(n):
    angle = 2 * math.pi * (i * .61803398875)
    radius = cam.lens * .001 / (2 * cam.dof.aperture_fstop) * math.sqrt((i+.5)/n)
    x, y = radius * math.cos(angle), radius * math.sin(angle)
    obj.location = origin + obj.rotation_euler.to_matrix() @ Vector((x,y,0))
    shift = cam.lens / cam.sensor_width / focus
    cam.shift_x, cam.shift_y = sx - x*shift, sy - y*shift
    c.seed = 101+i
    a = frame('view_%02d'%i)
    for k in keys:
        ref[k] += a[k] / n

def blocks(rgb):
    h,w = rgb.shape[:2]
    return rgb.reshape(h//8,8,w//8,8,3).mean(axis=(1,3,4))

stats = {}
for k in keys:
    target = blocks(ref[k])
    def err(a):
        return float(np.linalg.norm(blocks(a[k])-target)/np.linalg.norm(target))
    stats[k] = dict(energy=float(lens[k].sum()/ref[k].sum()),pin_error=err(pin),dof_error=err(lens))
    print('LENS_COMPARE',k,stats[k],flush=True)
(out/'check.json').write_text(json.dumps(stats,indent=2))
assert stats['Caustics']['dof_error'] < stats['Caustics']['pin_error']
print('LENS_OK',flush=True)
