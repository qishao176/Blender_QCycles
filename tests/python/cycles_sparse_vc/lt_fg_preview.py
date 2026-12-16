# SPDX-License-Identifier: Apache-2.0
"""Save an opt-in preview beside the measurements. Never write to the source file."""
from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture
from cycles_lpe_path_segment import select, whole_event, segment
from cycles_lpe_state_limits import connect

out = BASE / 'fg_plus'
out.mkdir(exist_ok=True)
target = out / 'LightTracing_FG_Suzanne.blend'
assert not target.exists(), 'Leave any existing preview and user edits intact'
s = fixture('pt', 'still', out)
c = s.cycles
c.caustics_method = 'LIGHT_TRACING'
c.samples, c.seed, c.light_tracing_paths = 128, 41, 131072
c.time_limit = 0
c.light_tracing_reflections = c.use_photon_guiding = True
c.use_gpu_guiding = c.use_auto_tile = False
c.photon_caustics_radius = .02
c.photon_cache_order = 'BEFORE'
s.render.resolution_x, s.render.resolution_y = 512, 288
s.render.filepath = str(out / 'FG_preview.exr')
lamp, ground = s.objects['Light'],s.objects['Plane']
lamp.data.cycles.is_caustics_light = True
ground.cycles.is_caustics_receiver = False
mirror = next(obj for obj in s.objects if obj.name.startswith('Bézier'))
layer = bpy.context.view_layer
layer.cycles.use_pass_caustics = True
tree = bpy.data.node_groups.new('Glass and mirror caustics','LPENodeTree')
layer.lpe_node_tree = tree
output = tree.nodes.new('LPENodeOutput')
output.path_items.clear()
recv = select(tree,ground,'Total Light',select(tree,lamp,'Total Light',match='DEFAULT'))
for label,route in [('Direct',recv),('Indirect',segment(tree,recv,'ANY','ONE_OR_MORE')),
                    ('Mirror',select(tree,mirror,'Glossy',recv)),
                    ('TransmitOnly',segment(tree,recv,'TRANSMISSION','ONE_OR_MORE'))]:
    connect(tree, output, label, whole_event(tree,route,'CAUSTICS'))
layer.update()
assert not tree.state_error, tree.state_error
bpy.ops.wm.save_as_mainfile(filepath=str(target),copy=True)
for label,mode in [('FG','gather'),('RIS','ris')]:
    launcher = out/f'Open_LT_{label}.cmd'
    with launcher.open('x',encoding='ascii',newline='\r\n') as f:
        f.write('@echo off\nsetlocal\n')
        for name in ('optix','cycles','cuda'):
            f.write(f'set "{name.upper()}_CACHE_PATH=%~dp0..\\cache\\{name}"\n')
        f.write(f'set "QCYCLES_LT_FG={mode}"\n')
        f.write('start "" "%~dp0..\\..\\..\\bin\\Release\\blender.exe" '
                f'--disable-autoexec "%~dp0{target.name}"\n')
print('PREVIEW_READY',target,flush=True)
