# SPDX-License-Identifier: Apache-2.0
"""Extract only the constant-half camera splat from the private glass module."""
import argparse
import sys
from pathlib import Path
import _cycles
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from point_probe import fixture, render, final_render, PLATE, WIDTH, SIZE
from cycles_sparse_vc.schedule import BASE

out = Path(sys.argv[sys.argv.index('--')+1]).resolve()
args = argparse.Namespace(case='mirror', mode='vcm', radius=0, output=out,
                          samples=[128,256,512], seeds=[41,73,107])
s = fixture(args)
layer = bpy.context.view_layer
layer.use_pass_emit = layer.use_pass_environment = True
s.render.use_persistent_data = False
# Front starts at camera column 72, but shadows the back from column 66.71.
step = WIDTH/SIZE
render.mesh('Front', [render.quad(24*step*.7, 2, -2, 2, .24)],
            s.objects['C Receiver'].active_material)
# Black strip at z=.4 subtends columns 82:85. Its light shadow falls on
# the front at x=74..77 and the rear inside the existing shadow.
render.mesh('Flag', [render.quad(34*step*.5,37*step*.5,-.07,.07,.4)],
            render.material('black',(0,0,0),raytrace=False))
layer.update()
from cycles.engine import use_vcm
assert use_vcm(s,layer) and s.cycles.vcm_paths_per_round==9216
out.mkdir(exist_ok=False,parents=True)
_cycles.init(str(BASE/'vcm_glass'),str(out),True)
final_render.run(args,s)
args.samples, args.seeds = [4096], [211]
# Separate reference directory for the independent seed.
args.output = out/'ref'
final_render.run(args,s)
