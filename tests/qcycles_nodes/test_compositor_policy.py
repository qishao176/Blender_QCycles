# SPDX-License-Identifier: GPL-2.0-or-later
"""Backend dispatch, error isolation and native socket checks on the real compositor."""


def run(tree, device, key, fault, layers, out, gain, render):
    import bpy
    api = bpy.qcycles_nodes

    def connect(package, name):
        node = api.new(tree, package, name)
        tree.links.new(layers.outputs["Image"], node.inputs["Image"])
        tree.links.new(node.outputs["Image"], out.inputs[0])
        return node

    clean = render("policy_gain")
    hardware = connect(key, "gpu_gain")
    hardware.inputs["Factor"].default_value = 2
    assert render("hardware") == clean
    info = api.status(key)
    print("QX DirectCompute", device, info, flush=True)
    assert ((info["backend"] == "GPU" and not info["fallback"]) or
            (info["backend"] == "CPU" and info["fallback"] in {"GPU_OOM", "UNSUPPORTED"})), info
    tree.nodes.remove(hardware)
    healthy = api.status(key)["pid"]
    reference = tuple((i / 1024, 0.25, 0.125, 0.5)[c] for i in range(512) for c in range(4))
    marker = connect(key, "marker")
    marker.name = "Marker"
    assert not marker.bl_rna.properties["qx_translate"].is_animatable
    assert marker.qx_translate and all(marker.inputs[s].enabled for s in ("X", "Y"))
    marker.inputs["X"].default_value = 3
    marker.inputs["Y"].default_value = -2
    expected = list(reference)
    expected[4 * (6 * 32 + 19)] += 1
    assert render("translated_marker") == tuple(expected)
    # An altered socket shape may neither use the old descriptor nor launch a worker.
    requests = api.status(key)["requests"]
    marker.qx_translate = False
    render("wrong_shape", "Missing or incompatible extension")
    assert api.status(key)["requests"] == requests
    marker.qx_translate = True
    assert render("restored_marker") == tuple(expected)

    reject = connect(fault, "reject_device")
    before = api.status(fault)["requests"]
    if device == "GPU":
        render("reject_gpu", "GPU_COMPOSITOR_UNSUPPORTED")
        assert api.status(fault)["requests"] == before
    else:
        assert render("reject_cpu") == reference
    tree.nodes.remove(reject)

    for name, reason in (("fallback_oom", "GPU_OOM"), ("fallback_unsupported", "UNSUPPORTED")):
        node = connect(fault, name)
        before = api.status(fault)
        assert render(name) == reference
        after = api.status(fault)
        assert after["requests"] == before["requests"] + 2 and after["pid"], after
        assert after["generation"] > before["generation"] and after["pid"] != healthy, after
        assert after["backend"] == "CPU" and after["fallback"] == reason, after
        tree.nodes.remove(node)
    cases = {"strict_oom": "GPU_OOM", "bad_gpu_layout": "BAD_GPU_ERROR_LAYOUT",
             "gpu_crash": "WORKER_EXIT", "gpu_late": "BAD_HEADER_OR_GENERATION",
             "gpu_overrun": "OUTPUT_OVERRUN", "gpu_timeout": "TIMEOUT"}
    for name, reason in cases.items():
        node = connect(fault, name)
        before = api.status(fault)
        render(name, reason)
        after = api.status(fault)
        assert after["requests"] == before["requests"] + 1 and not after["pid"], after
        assert after["backend"] == "GPU" and not after["fallback"] and reason in after["message"], after
        assert api.status(key)["pid"] == healthy
        tree.nodes.remove(node)
    # Only an exact package-wide signal with a successful CPU retry sticks.
    for name in ("fallback_partial", "fallback_failed", "fallback_no_device"):
        node = connect(fault, name)
        before = api.status(fault)
        if name == "fallback_failed":
            render(name, "COMPUTATION_FAILED")
        else:
            assert render(name) == reference
        after = api.status(fault)
        assert after["requests"] == before["requests"] + 2, after
        expected_reason = "UNSUPPORTED" if name == "fallback_partial" else "GPU_UNAVAILABLE"
        assert after["fallback"] == expected_reason, after
        tree.nodes.remove(node)
    for name in ("fallback_no_device", "fallback_oom"):
        node = connect(fault, name)
        before = api.status(fault)
        assert render("cached_" + name) == reference
        after = api.status(fault)
        assert after["requests"] == before["requests"] + 1 and after["pid"] == before["pid"], after
        assert after["generation"] == before["generation"] and after["backend"] == "CPU", after
        assert after["fallback"] == "GPU_UNAVAILABLE", after
        tree.nodes.remove(node)
    strict = connect(fault, "strict_oom")
    render("strict_after_unavailable", "GPU_OOM")
    assert api.status(fault)["backend"] == "GPU" and not api.status(fault)["fallback"]
    tree.nodes.remove(strict)
    tree.links.new(gain.outputs[0], out.inputs[0])
    assert render("after_device_failures") == clean
    assert api.status(key)["pid"] == healthy
    print("QX", device, "device policies, marker and isolation PASS", flush=True)
