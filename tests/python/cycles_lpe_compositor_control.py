# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Manual compositing consumes a cached frame and executes File Output nodes."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup, render, close


def read_rgb(filepath):
    image = oiio.ImageInput.open(str(filepath))
    assert image, oiio.geterror()
    try:
        pixels = np.asarray(image.read_image(format=oiio.FLOAT))[:, :, :3]
        assert np.isfinite(pixels).all(), filepath
        return pixels
    finally:
        image.close()


parser = argparse.ArgumentParser()
parser.add_argument('--compositor-device', choices=('CPU', 'GPU'), default='CPU')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])

with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    scene, *_ = setup('CPU')
    scene.render.use_compositing = True
    scene.render.use_auto_compositing = False
    scene.render.compositor_device = 'CPU'
    scene.render.compositor_precision = 'FULL'
    tree = scene.compositing_node_group
    source = tree.nodes.get('Render Layers')
    exposure = tree.nodes.new('CompositorNodeExposure')
    exposure.inputs['Exposure'].default_value = 1
    tree.links.new(source.outputs['Image'], exposure.inputs['Image'])
    output = tree.nodes.new('CompositorNodeOutputFile')
    output.directory = str(directory / 'manual_cpu')
    output.file_name = 'Edited'
    output.format.media_type = 'IMAGE'
    output.format.file_format = 'OPEN_EXR'
    output.format.color_depth = '32'
    tree.links.new(exposure.outputs[0], output.inputs[-1], handle_dynamic_sockets=True)
    rendered, composited = [], []

    def render_done(*args):
        rendered.append(True)

    def composite_done(*args):
        composited.append(True)

    bpy.app.handlers.render_post.append(render_done)
    bpy.app.handlers.composite_post.append(composite_done)
    try:
        original = render(directory, 'original')
        assert len(rendered) == 1
        assert not composited, 'Auto Run off must defer final compositing'
        assert not list((directory / 'manual_cpu').glob('*.exr'))
        assert original['Combined'].max() > 0.01
        devices = ('CPU', 'GPU') if args.compositor_device == 'GPU' else ('CPU',)
        manual = {}
        for index, device in enumerate(devices, start=1):
            scene.render.compositor_device = device
            output.directory = str(directory / f'manual_{device.lower()}')
            assert bpy.ops.node.compositor_run() == {'FINISHED'}
            assert len(rendered) == 1, 'Run must not path trace again'
            assert len(composited) == index
            files = list(Path(output.directory).glob('*.exr'))
            assert len(files) == 1, files
            manual[device] = read_rgb(files[0])
            close(manual[device], original['Combined'] * 2, f'{device} manual exposure')

        if args.compositor_device == 'GPU':
            import gpu
            backend = gpu.platform.backend_type_get()
            assert backend in {'OPENGL', 'VULKAN', 'METAL'}, backend
            close(manual['GPU'], manual['CPU'], 'CPU/GPU flat EXR from the same cached frame')
            error = float(np.max(np.abs(manual['GPU'] - manual['CPU'])))
            print(f'{backend} flat compositor CPU/GPU max absolute error: {error}', flush=True)

        scene.render.use_auto_compositing = True
        exposure.inputs['Exposure'].default_value = 2
        render(directory, 'automatic')
        assert len(rendered) == 2
        close(read_rgb(files[0]), original['Combined'] * 4, 'Auto Run restores final compositing')
        print(f'Manual/automatic compositor control passed on {args.compositor_device}', flush=True)
    finally:
        bpy.app.handlers.render_post.remove(render_done)
        bpy.app.handlers.composite_post.remove(composite_done)
