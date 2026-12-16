# SPDX-License-Identifier: Apache-2.0
"""Camera visibility must affect direct LT only, including LPE and occlusion."""
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.schedule import BASE, render

backend, folder = sys.argv[sys.argv.index('--') + 1:]
out = Path(folder)
out.mkdir(parents=True, exist_ok=True)
results = {}
for case in ('direct', 'mirror'):
    bpy.ops.wm.open_mainfile(filepath=str(BASE / 'fg_plus' / 'pixel' / 'cuda' / (case + '.blend')),
                             load_ui=False)
    scene = bpy.context.scene
    render.set_device(scene, backend)
    c = scene.cycles
    c.samples, c.seed, c.light_tracing_paths = 4, 41, 16384
    c.use_photon_guiding = c.use_adaptive_sampling = c.use_denoising = False
    c.photon_cache_order = 'BEFORE'
    c.photon_caustics_separate_sampling = False
    receiver = scene.objects['C Receiver']

    def measure(tag):
        path = out / (case + '_' + tag + '.exr')
        scene.render.filepath = str(path.resolve())
        assert 'FINISHED' in bpy.ops.render.render(write_still=True)
        passes = render.read_passes(path)
        value = passes['Caustics']
        np.testing.assert_allclose(value, passes['LPE_All'], atol=2e-6, rtol=1e-4)
        print('VISIBILITY', case, tag, float(value.sum()), flush=True)
        results[case, tag] = value

    measure('open')
    receiver.visible_camera = False
    measure('hidden')
    if case == 'direct':
        receiver.visible_camera = True
        camera = scene.camera
        bpy.ops.mesh.primitive_plane_add(size=5)
        blocker = bpy.context.object
        blocker.matrix_world = camera.matrix_world.copy()
        blocker.location += camera.matrix_world.to_3x3().col[2] * -0.2
        for ray in ('diffuse', 'glossy', 'transmission', 'volume_scatter', 'shadow'):
            setattr(blocker, 'visible_' + ray, False)
        measure('camera_blocker')
        blocker.visible_camera, blocker.visible_shadow = False, True
        measure('shadow_only')

for case in ('direct', 'mirror'):
    assert results[case, 'open'].sum() > 0
for tag in ('hidden', 'camera_blocker'):
    assert not results['direct', tag].any(), tag
for case, tag in [('direct', 'shadow_only'), ('mirror', 'hidden')]:
    np.testing.assert_allclose(results[case, 'open'], results[case, tag], rtol=1e-4, atol=2e-6)
