# SPDX-License-Identifier: GPL-2.0-or-later
"""Separate compositor transport and device allocator failures. Never induce system pressure."""


def run(tree, layers, out, gain, key, peer, install, render, directory):
    import bpy
    import sys
    api = bpy.qcycles_nodes

    def connect(node):
        tree.links.new(layers.outputs["Image"], node.inputs["Image"])
        tree.links.new(node.outputs["Image"], out.inputs[0])

    def snapshot(path):
        return {file.relative_to(path): (file.stat().st_mtime_ns, file.read_bytes())
                for file in path.rglob("*") if file.is_file()}

    control = api.new(tree, peer, "image_identity")
    connect(control)
    original = render("source")
    peer_pid = api.status(peer)["pid"]
    assert peer_pid and original[-4:] == (511 / 1024, 0.25, 0.125, 0.5)
    connect(gain)
    files = tree.nodes.new("CompositorNodeOutputFile")
    archive = directory / "committed"
    pending = directory / "pending"
    files.directory = str(archive)
    item = files.file_output_items.new("RGBA", "side")
    tree.links.new(layers.outputs["Image"], files.inputs[item.name])
    expected = render("committed")
    committed = snapshot(archive)
    assert committed and expected[-4:] == (511 / 512, 0.5, 0.25, 0.5)
    pid = api.status(key)["pid"]
    assert pid and pid != peer_pid and api.status(key)["gpu_staging"]

    def verify(label):
        assert snapshot(archive) == committed and not snapshot(pending)
        assert api.status(peer)["pid"] == peer_pid and api.status(key)["pid"] == pid
        files.directory = str(directory / ("recovery_" + label))
        connect(control)
        assert render("peer_" + label) == original and api.status(peer)["pid"] == peer_pid
        connect(gain)
        assert render("retry_" + label) == expected and api.status(key)["pid"] == pid
        assert snapshot(directory / ("recovery_" + label))

    if "--host-faults" in sys.argv:
        saved = bpy.app.debug_value
        cases = {2701: "HOST_GPU_READBACK_CPU_OOM", 2702: "HOST_GPU_READBACK_INVALID",
                 2703: "HOST_GPU_OUTPUT_ALLOCATION_FAILED", 2704: "HOST_GPU_UPLOAD_VERIFY_FAILED",
                 2705: "HOST_GPU_UPLOAD_VERIFY_FAILED"}
        for stage, reason in cases.items():
            files.directory = str(pending)
            requests = api.status(key)["requests"]
            try:
                bpy.app.debug_value = stage
                render("committed" if stage == 2703 else "abort_" + str(stage), reason)
            finally:
                bpy.app.debug_value = saved
            status = api.status(key)
            assert reason in status["message"] and not status["fallback"], status
            assert status["requests"] == requests + int(stage >= 2703), status
            verify(str(stage))
        print("QX host GPU injection PASS", list(cases), flush=True)

    if "--cuda-heap" in sys.argv:
        install("qx_cuda")
        cuda = "qx_cuda@0.1.0"
        small = api.new(tree, cuda, "heap_recover")
        probe = api.new(tree, cuda, "heap_oom")
        files.directory = str(directory / "probe_healthy")
        connect(small)
        assert render("before_heap") == original
        before = api.status(cuda)
        assert before["pid"] not in {0, pid, peer_pid}
        files.directory = str(pending)
        connect(probe)
        render("committed", "GPU_OOM")
        after = api.status(cuda)
        assert after["backend"] == "GPU" and "GPU_OOM" in after["message"], after
        assert not after["pid"] and not after["fallback"]
        assert after["requests"] == before["requests"] + 1
        verify("heap")
        connect(small)
        assert render("after_heap") == original
        assert api.status(cuda)["generation"] > before["generation"] and api.status(cuda)["pid"]
        print("QX CUDA device malloc PASS 4 KiB OK, 16 MiB NULL in 8 MiB heap, 4 KiB OK", flush=True)
