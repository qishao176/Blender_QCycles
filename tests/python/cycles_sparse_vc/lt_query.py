# SPDX-License-Identifier: Apache-2.0
"""Run with workspace Blender -b -P lt_query.py -- CUDA (or OPTIX)."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from cycles import lpe_query, lpe_query_worker as worker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.schedule import BASE, render

backend = sys.argv[sys.argv.index('--') + 1]
root = BASE / 'fg_plus' / 'pixel' / 'cuda'
out = BASE / 'lt_query' / backend
out.mkdir(parents=True, exist_ok=True)
publish = worker.QueryFilm.publish


def collect(screen, done=False):
    if done:
        observed.append(screen)
    publish(screen, done)


worker.QueryFilm.publish = collect
for name in ('direct', 'mirror', 'glass'):
    bpy.ops.wm.open_mainfile(filepath=str(root / (name + '.blend')), load_ui=False)
    scene, layer = bpy.context.scene, bpy.context.view_layer
    render.set_device(scene, backend)
    c = scene.cycles
    assert c.caustics_method == 'LIGHT_TRACING'
    c.use_photon_guiding = False
    c.light_tracing_paths = 16384
    c.samples = 8
    c.use_denoising = c.use_adaptive_sampling = False
    scene.render.use_border = False
    scene.render.filepath = str(out / (name + '.exr'))
    bpy.ops.render.render(write_still=True)
    image = render.read_passes(scene.render.filepath)
    np.testing.assert_allclose(image['Caustics'], image['LPE_T'] + image['LPE_R'],
                               rtol=1e-4, atol=1e-6)
    h, w = image['Caustics'].shape[:2]
    y, x = np.unravel_index(image['Caustics'][::-1].sum(axis=2).argmax(), (h, w))
    x, y = min(w - 19, max(0, int(x) - 9)), min(h - 17, max(0, int(y) - 8))
    observed = []
    job = dict(scene=scene.name, layer=layer.name, frame_size=(w, h), rect=(x, y, 19, 17),
               samples=c.samples, limit=10, threads=4, output=str(out / (name + '.npz')))
    if name == 'mirror':
        probe = lpe_query.Query()
        probe.launch(bpy.context, dict(job, device='GPU', visibility='RENDER'))
        assert probe.backend == backend
        status = probe.process.wait()
        assert status == 0, (Path(probe.folder.name) / 'worker.log').read_text(errors='replace')[-1000:]
        with np.load(probe.request['output']) as packet:
            meta = json.loads(str(packet['meta']))
            assert meta['done'] and any(v[3] & 256 for row in meta['rows'] for v in row['path'])
            print('LT_PRIVATE_WORKER_OK', probe.backend, meta['samples'], flush=True)
        probe.folder.cleanup()
    worker.run(job)
    screen = observed[-1]
    assert np.all(screen.counts[0] == job['samples']) and not screen.counts[1].any()
    combined = np.zeros_like(screen.beauty[0])
    casters = 0
    for (chain, photon), values in screen.routes.items():
        assert not photon
        for index, value in values.items():
            combined[index] += value
        if any(v[3] & 256 for v in chain):
            casters += 1
            print('LT_CHAIN', name, chain, flush=True)
            assert chain[0][0] == 'LIGHT' and chain[1][3] & 256
            assert not chain[-1][3] & 256
            assert len(chain) >= (3 if name == 'direct' else 4)
    error = np.abs(combined - screen.beauty[0]).sum() / max(1e-20, np.abs(combined).sum())
    print('LT_QUERY', name, 'casters', casters, 'relative L1', error, flush=True)
    assert casters and error < 1e-4
    rows = screen.packet(True)[0]['rows']
    row = next(r for r in rows if any(v[3] & 256 for v in r['path']))
    for material in (False, True):
        lpe_query.write_route(layer, row, material)
    job.update(total_light=True, output=str(out / (name + '_total.npz')))
    worker.run(job)
    total = observed[-1]
    assert all(not v[3] for chain, _ in total.routes for v in chain)
    np.testing.assert_allclose(total.beauty, screen.beauty, rtol=1e-4, atol=1e-5)
    scene.render.use_border = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.render.filepath = str(out / (name + '_written.exr'))
    bpy.ops.render.render(write_still=True)
    written = render.read_passes(scene.render.filepath)
    extra = [k for k in written if k.startswith('LPE_') and k not in image]
    print('WRITTEN', name, [(k, float(written[k].sum())) for k in extra], flush=True)
    assert len(extra) == 2 and written[extra[0]].sum() > 0
    np.testing.assert_allclose(written[extra[0]], written[extra[1]], atol=2e-6, rtol=1e-4)
    np.testing.assert_allclose(written[extra[0]], written['LPE_T'], atol=2e-6, rtol=1e-4)
    print('LT_WRITEBACK', name, json.dumps(row), flush=True)
print('LT_QUERY_OK', backend, flush=True)
