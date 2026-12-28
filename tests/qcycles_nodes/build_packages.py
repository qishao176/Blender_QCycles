# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in a VS x64 developer shell. The ZIPs are build products, never source assets."""
from pathlib import Path
import argparse
import json
import subprocess
import zipfile

here = Path(__file__).resolve().parent
root = here.parents[1]
out = root / "build" / "qx"
out.mkdir(parents=True, exist_ok=True)
version = "0.1.0"
entry = '''# SPDX-License-Identifier: GPL-2.0-or-later
def register():
    import bpy
    api = getattr(bpy, "qcycles_nodes", None)
    if getattr(api, "PROTOCOL", None) != 1 or not hasattr(api, "register_node_module"):
        raise RuntimeError("UNSUPPORTED_HOST: QCycles Node protocol 1 required")
    if "node_trust_v1" in api.FEATURES and not api.is_trusted():
        raise RuntimeError("NODE_EXTENSIONS_DISABLED")
    if NEEDS_SIMULATION and "simulation_zone_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: simulation context unavailable")
    if NEEDS_PREVIEW and "mesh_preview_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: mesh preview unavailable")
    if NEEDS_PRIVATE and "private_bundle_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: private bundle resources unavailable")
    if NEEDS_SCHEMA and "socket_schema_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: socket schema unavailable")
    if NEEDS_UI and "socket_ui_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: socket UI unavailable")
    if NEEDS_POLICY and "resource_policy_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: staging policy unavailable")
    if NEEDS_HELPERS and "worker_children_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: worker children unavailable")
    if NEEDS_MEMORY and "worker_memory_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: worker memory limits unavailable")
    if NEEDS_TIMEOUT and "optional_timeout_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: optional timeouts unavailable")
    required = REQUIRED_TEMPLATES
    if not required.issubset(getattr(api, "TEMPLATES", ())):
        raise RuntimeError("UNSUPPORTED_HOST: QCycles node template unavailable")
    if "color" in required and not {"color_device_v1", "translate_v1"}.issubset(getattr(api, "FEATURES", ())):
        raise RuntimeError("UNSUPPORTED_HOST: missing color capabilities")
    if NEEDS_DESCRIPTION and "node_description_v1" not in api.FEATURES:
        raise RuntimeError("UNSUPPORTED_HOST: per-node tooltips unavailable")
    if HAS_TRANSLATIONS and "label_translations_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST: node label translations unavailable")
    api.register_node_module(__name__, __file__)


def unregister():
    import bpy
    bpy.qcycles_nodes.unregister_node_module(__name__)
'''


# Only the ZIP owns its display strings. The host restricts their translation contexts.
labels_zh = {
    "qx_wrangle": {
        "QCycles Wrangle": "QCycles 属性运算（Wrangle）",
        "Mesh Point Wrangle": "网格点属性运算",
        "Face Wrangle": "面属性运算",
        "Corner Wrangle": "面角属性运算",
        "Detail Wrangle": "整体运算",
    },
    "qx_image": {
        "QCycles Color": "QCycles 颜色",
        "Gain": "增益", "Invert RGB": "反转 RGB", "Pixel Marker": "像素标记",
        "GPU Gain": "GPU 增益", "Channels": "通道", "RGB": "RGB",
    },
    "qx_private": {"Private Samples": "私有数据示例", "Make Samples": "生成采样", "Read Samples": "读取采样"},
    "qx_schema": {"Socket Examples": "插槽示例", "Blend Points": "混合网格点", "Blend Planes": "混合图层",
                  "Combine Planes": "合并图层", "Offset": "偏移", "Double": "数值翻倍"},
    "qx_layers": {"QCycles Layers": "QCycles 图层", "Depth Mix": "深度混合"},
    "qx_demo": {
        "QCycles qx_demo": "QCycles 示例", "Point Offset": "点偏移",
        "Second Offset": "第二次偏移", "Attribute Filter": "属性过滤", "Attributes": "属性",
    },
}


def schema_nodes(private=False, faults=False):
    def port(ident, kind="Float", shape="SINGLE", **kw):
        return dict(id=ident, name=ident.replace("_", " ").title(), type="NodeSocket" + kind,
                    structure=shape, **kw)

    def spec(name, inputs, outputs, comp=False, **kw):
        if comp:
            kw.update(compute="cpu", gpu_compositor="stage")
        return dict(id=name, label=name.replace("_", " ").title(), **kw,
                    schema=dict(version=1, tree="CompositorNodeTree" if comp else "GeometryNodeTree",
                                inputs=inputs, outputs=outputs))

    if private:
        def resource(ident, kind="samples", revision=1):
            return port(ident, "Bundle", private_type=kind, version=revision)

        nodes = [spec("make_samples", [port("value", default=3)], [resource("samples")]),
                 spec("read_samples", [resource("source")], [port("value")])]
        if faults:
            nodes.extend([spec("wrong_version", [port("value")], [resource("samples", revision=2)]),
                          spec("wrong_type", [port("value")], [resource("samples", kind="other")])])
            nodes.extend(spec(name, [port("value", default=3)], [resource("samples")])
                         for name in ("bad_ticket", "oversized_ticket"))
            nodes.extend(spec(name, [resource("source")], [port("value")])
                         for name in ("crash_read", "hang_read"))
        return nodes

    geometry = spec("blend_points",
                    [port("strength", default=0.5, subtype="FACTOR"), port("base", "Geometry"), port("target", "Geometry"),
                     port("weight", shape="FIELD", default=1, soft_min=0, soft_max=1, subtype="FACTOR"),
                     port("delta", "Vector", default=[0, 0, 1], soft_min=-2, soft_max=2, subtype="XYZ")],
                    [port("amount"), port("moved", "Geometry", mute="base", **{"from": "base"})])
    image = spec("blend_planes",
                 [port("strength", default=0.5, subtype="FACTOR"), port("foreground", "Color", "DYNAMIC"),
                  port("mask", shape="DYNAMIC", default=1, subtype="FACTOR"),
                  port("background", "Color", "DYNAMIC"),
                  port("motion", "Vector", "DYNAMIC", subtype="PIXEL", soft_min=-64, soft_max=64),
                  port("horizontal", soft_min=-100, soft_max=100), port("vertical")],
                 [port("weight", shape="DYNAMIC"), port("mix", "Color", "DYNAMIC", mute="foreground"),
                  port("flow", "Vector", "DYNAMIC")], True,
                 gizmo=dict(type="translate", image="foreground", x="horizontal", y="vertical"))
    combine = spec("combine_planes", [port("rgba", "Color", "DYNAMIC"),
                                      port("amount", shape="DYNAMIC"), port("flow", "Vector", "DYNAMIC")],
                   [port("combined", "Color", "DYNAMIC", mute="rgba")], True)
    scalar = spec("double", [port("number")], [port("result", mute="number")])
    offset = spec("offset", [port("mesh", "Geometry"), port("offset", "Vector", subtype="TRANSLATION", soft_min=-10, soft_max=10)],
                  [port("moved", "Geometry", mute="mesh", **{"from": "mesh"})])
    # One package can mix ordinary operations, target-frame replay and delta steps.
    def solver(mode):
        return spec("sim_" + mode, [port("state", "Geometry"), port("rate"),
                                    port("delta_time", subtype="TIME"), port("fault")],
                    [port("result", "Geometry", mute="state", **{"from": "state"})],
                    simulation=mode)

    return [geometry, image, combine, offset, scalar, solver("full"), solver("step")]


def build(ident, names, flags, *, extra=()):
    tagline = {
        "qx_wrangle": "Run text programs on mesh points, faces, corners and detail attributes",
        "qx_image": "Adjust gain, invert RGB and mark pixels in the compositor",
        "qx_layers": "Composite two images using depth, motion and a mask",
        "qx_schema": "Combine mesh attributes and image planes using native sockets",
        "qx_private": "Share transient sample data between nodes in one package",
    }.get(ident, "Isolated native nodes for QCycles")
    manifest = f'''schema_version = "1.0.0"
id = "{ident}"
version = "{version}"
name = "QCycles {ident}"
tagline = "{tagline}"
maintainer = "QCycles"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-2.0-or-later"]
platforms = ["windows-x64"]
'''
    spec = dict(id=ident, version=version, protocol=1, platform="windows-x64",
                worker="worker.exe", dependencies={},
                budget_mb=1 if ident == "qx_fault" else 256,
                nodes=[dict(id=name, label=name.replace("_", " ").title(), template="mesh_point")
                       for name in names])
    if ident.startswith("qx_private"):
        spec.update(menu_label="Private Samples", nodes=schema_nodes(True, ident.endswith("_fault")))
    if ident == "qx_preview":
        preview = dict(schema_nodes()[3], id="preview_offset", preview="triangles")
        reference = dict(schema_nodes()[3], id="preview_reference", preview="triangles",
                         label="Preview Reference")
        reference["schema"]["inputs"][1]["hide"] = True
        reference["schema"]["inputs"].append(dict(id="ref", name="Reference",
                                                  type="NodeSocketGeometry", structure="SINGLE"))
        surface = dict(schema_nodes()[3], id="preview_surface", preview="surface",
                       label="Preview Surface")
        surface["schema"]["inputs"][1:] = [
            dict(id="amount", name="Amount", type="NodeSocketFloat", structure="EDGE_FIELD",
                 default=0.25, soft_min=0, soft_max=1),
            dict(id="select", name="Select", type="NodeSocketBool", structure="EDGE_FIELD",
                 default=False)]
        spec.update(nodes=[preview, reference, surface])
    if ident == "qx_schema":
        spec.update(menu_label="Socket Examples", nodes=schema_nodes(), budget_mb=2048)
    if ident == "qx_schema_fault":
        spec.update(nodes=[dict(schema_nodes()[1], id="planes_" + effect) for effect in names],
                    translations={"zh_HANS": {"diagnostic:Constant input": "输入是常量"}})
    if ident == "qx_image":
        spec.update(menu_label="QCycles Color", budget_mb=512)
        for node in spec["nodes"]:
            node.update(template="color", compute="cpu", gpu_compositor="stage")
        spec["nodes"][2].update(gizmo="translate", label="Pixel Marker")
        spec["nodes"][3].update(compute="prefer_gpu", label="GPU Gain")
        spec["nodes"][1]["label"] = "Invert RGB"
        spec["nodes"][1]["submenu"] = ["Channels", "RGB"]
    if ident in {"qx_layers", "qx_layers_fault"}:
        if ident == "qx_layers":
            spec.update(menu_label="QCycles Layers", budget_mb=2048)
        else:
            spec.update(menu_label="QCycles Layers Faults", budget_mb=1)
        for node in spec["nodes"]:
            compute = {"layers_strict": "gpu", "layers_prefer": "prefer_gpu"}.get(node["id"], "cpu")
            node.update(template="layers", compute=compute, gpu_compositor="stage")
    if ident == "qx_wrangle":
        spec["menu_label"] = "QCycles Wrangle"
        for domain, effect, label in (("point", "mesh_wrangle", "Mesh Point Wrangle"),
                                      ("face", "face_wrangle", "Face Wrangle"),
                                      ("corner", "corner_wrangle", "Corner Wrangle"),
                                      ("detail", "detail_wrangle", "Detail Wrangle")):
            spec["nodes"].append(dict(id=effect, template=f"mesh_{domain}_text", label=label))
    if ident == "qx_demo":
        spec["nodes"][2]["submenu"] = ["Attributes"]
    if ident == "qx_cuda":
        spec.update(timeout_ms=5000, budget_mb=2)
        for node in spec["nodes"]:
            node.update(template="color", gpu_compositor="stage",
                        compute="gpu" if node["id"] == "heap_oom" else "cpu")
    if ident == "qx_helpers":
        spec.update(max_children=1, worker_memory_mb=96)
    if ident == "qx_memory":
        spec.update(worker_memory_mb=8192, budget_mb=1)
    if ident == "qx_fault":
        for effect in ("recover", "domain", "stride", "offset", "access", "size", "count", "format",
                       "overflow", "overrun", "nan", "readonly", "cpu_oom", "late", "crash"):
            spec["nodes"].append(dict(id="mesh_" + effect, label="Mesh " + effect, template="mesh_point_text"))
        for effect in ("fallback_oom", "fallback_unsupported", "strict_oom", "reject_device",
                       "bad_gpu_layout", "gpu_crash", "gpu_late", "gpu_overrun", "gpu_timeout",
                       "fallback_no_device", "fallback_partial", "fallback_failed"):
            compute = {"strict_oom": "gpu", "reject_device": "cpu"}.get(effect, "prefer_gpu")
            spec["nodes"].append(dict(id=effect, label=effect, template="color", compute=compute,
                                      gpu_compositor="reject" if effect == "reject_device" else "stage"))
        spec["nodes"].extend(dict(id="image_" + name, label="Image " + name, template="color",
                                  compute="cpu", gpu_compositor="stage")
                             for name in ("identity", "gpu_oom", "cpu_oom", "stride", "overflow", "crash",
                                          "format", "count", "nan", "overrun", "shape", "width"))
    if ident in {"qx_fault", "qx_layers_fault", "qx_helpers"}:
        spec.update(timeout_ms=1200)
    if ident == "qx_demo":
        spec.update(timeout_ms=0)
    if ident in labels_zh:
        description = {
            "qx_demo": "网格点偏移和属性过滤示例",
            "qx_wrangle": "在点、面、面角和整体域上运行属性程序",
            "qx_image": "调整增益、反转颜色和标记像素",
            "qx_layers": "用深度、运动和遮罩合成两张图像",
            "qx_schema": "用原生插槽组合网格属性与图像通道",
            "qx_private": "在同包节点间共享临时采样数据",
        }[ident]
        spec["translations"] = {"zh_HANS": {**labels_zh[ident], tagline: description}}
    tips = {
        "gain": ("Scale linear RGB while preserving alpha", "调整线性 RGB 增益，保留透明度"),
        "invert_rgb": ("Invert RGB without changing alpha", "反转 RGB，保留透明度"),
        "marker": ("Place a marker at the X and Y pixel offsets", "在指定的 X、Y 像素偏移位置标记一点"),
        "gpu_gain": ("Scale RGB on the GPU with equivalent CPU fallback", "在 GPU 上调整 RGB 增益，允许等价 CPU 回退"),
        "mesh_wrangle": ("Run a Text program per selected mesh point", "对选中的网格点逐点执行文本程序，可写位置和绑定属性"),
        "face_wrangle": ("Run a Text program per selected face", "对选中的面逐面执行文本程序，写入绑定的面属性"),
        "corner_wrangle": ("Run a Text program per selected face corner", "对选中的面角逐个执行文本程序，写入绑定的面角属性"),
        "detail_wrangle": ("Run a Text program once and return a value and vector", "对整个网格执行一次文本程序，输出数值和向量"),
        "depth_mix": ("Mix images with depth, mask and vector inputs", "结合深度、遮罩和向量输入混合两张图像"),
        "make_samples": ("Create private samples for this package", "在本包进程中生成私有采样数据"),
        "read_samples": ("Read samples created by this package", "读取本包生成的私有采样数据"),
        "offset": ("Move mesh points by a vector", "按向量偏移网格点，保留其他属性"),
        "double": ("Double a scalar", "将输入的数值乘以二"),
        "blend_points": ("Mix matching vertices from two meshes", "按点序混合两份网格的顶点位置"),
        "blend_planes": ("Mix two images and output weight and flow", "混合两张图像，输出权重、颜色和位移向量"),
        "combine_planes": ("Combine color, amount and flow into an image", "将颜色、强度和位移向量合成为图像"),
    }
    if ident in labels_zh:
        for node in spec["nodes"]:
            if node["id"] in tips:
                node["description"], zh = tips[node["id"]]
                spec["translations"]["zh_HANS"]["description:" + node["id"]] = zh
    exe = out / (ident + ".exe")
    subprocess.run(["cl", "/nologo", "/std:c++17", "/EHsc", "/O2", "/MT", "/W4",
                    "/I" + str(root / "source/blender/nodes"), *flags,
                    '/DQX_PACKAGE="' + ident + '@' + version + '"',
                    str(here / "worker.cc"), *extra, "/Fe:" + str(exe), "/Fo:" + str(out / (ident + ".obj"))],
                   cwd=out, check=True)
    with zipfile.ZipFile(out / (ident + ".zip"), "w", zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr("blender_manifest.toml", manifest)
        required = sorted({node["template"] for node in spec["nodes"] if "template" in node})
        init = entry.replace("REQUIRED_TEMPLATES", "set(" + repr(required) + ")")
        init = init.replace("NEEDS_DESCRIPTION", str(any("description" in n for n in spec["nodes"])))
        init = init.replace("NEEDS_POLICY", str(spec["budget_mb"] > 512))
        init = init.replace("NEEDS_SCHEMA", str(ident.startswith(("qx_schema", "qx_private", "qx_preview"))))
        init = init.replace("NEEDS_UI", str(ident.startswith(("qx_schema", "qx_preview"))))
        init = init.replace("NEEDS_SIMULATION", str(ident == "qx_schema"))
        init = init.replace("NEEDS_PREVIEW", str(ident == "qx_preview"))
        init = init.replace("NEEDS_PRIVATE", str(ident.startswith("qx_private")))
        init = init.replace("NEEDS_TIMEOUT", str(not spec.get("timeout_ms")))
        init = init.replace("NEEDS_MEMORY", str("worker_memory_mb" in spec))
        init = init.replace("NEEDS_HELPERS", str("max_children" in spec))
        zip_file.writestr("__init__.py", init.replace("HAS_TRANSLATIONS", str("translations" in spec)))
        zip_file.writestr("nodes.json", json.dumps(spec, indent=2))
        if ident == "qx_wrangle":
            zip_file.writestr("examples/Wrangle_Ripples.vfl",
                              "float r = length(set(@P.x, @P.y, 0));\n"
                              "@P.z += 0.25 * sin(5 * r + @offset.x);")
        zip_file.write(exe, "worker.exe")
        if ident in {"qx_helpers", "qx_fault"}:
            helper = out / "helper.exe"
            subprocess.run(["cl", "/nologo", "/MT", str(here / "helper.cc"), "/Fe:" + str(helper)],
                           cwd=out, check=True)
            zip_file.write(helper, "helper.exe")
    if ident in {"qx_wrangle", "qx_image", "qx_layers", "qx_schema", "qx_private"}:
        # Keep destructive fault fixtures and intermediate files out of the user-facing folder.
        import shutil
        (out / "install").mkdir(exist_ok=True)
        shutil.copyfile(out / (ident + ".zip"), out / "install" / (ident + ".zip"))


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--cuda-heap", type=Path, metavar="CUDA_TOOLKIT",
                    help="Also build the optional CUDA device heap OOM test ZIP (CUDA 12.9)")
args = parser.parse_args()
if args.cuda_heap:
    toolkit = args.cuda_heap.resolve(strict=True)
    probe = out / "cuda_heap_probe.obj"
    subprocess.run([str(toolkit / "bin/nvcc.exe"), "-std=c++17", "-arch=native",
                    "-Xcompiler=/MT", "-c", str(here / "cuda_heap_probe.cu"), "-o", str(probe)],
                   cwd=out, check=True)
    build("qx_cuda", ["heap_oom", "heap_recover"], ["/DQX_CUDA_PROBE"],
          extra=(str(probe), str(toolkit / "lib/x64/cudart_static.lib")))


build("qx_private", [], ["/DQX_SCHEMA", "/DQX_PRIVATE"])
build("qx_private_fault", [], ["/DQX_SCHEMA", "/DQX_PRIVATE", "/DQX_PRIVATE_FAULT"])
build("qx_preview", [], ["/DQX_SCHEMA", "/DQX_PREVIEW"])
build("qx_schema", [], ["/DQX_SCHEMA"])
build("qx_schema_fault", "recover warn readonly crash cpu_oom gpu_oom overrun nan late offset stride overflow "
      "size access count format".split(), ["/DQX_SCHEMA", "/DQX_FAULTS"])
build("qx_demo", ["point_offset", "second_offset", "attribute_filter"], [])
build("qx_memory", ["large_commit", "long_task"], ["/DQX_FAULTS"])
build("qx_helpers", ["helper", "helper_idle", "helper_crash", "hang", "crash", "child_memory", "group_oom"],
      ["/DQX_FAULTS"])
build("qx_fault", "hold_output no_child recover cpu_oom gpu_oom readonly bad_read bad_write hang crash late replay "
      "offset size count stride overflow access format malformed status nan wrong_version truncated oversize overrun map_fail".split(), ["/DQX_FAULTS"])

build("qx_image", ["gain", "invert_rgb", "marker", "gpu_gain"], ["/DQX_IMAGE"])
build("qx_layers", ["depth_mix"], ["/DQX_LAYERS"])
build("qx_layers_fault", ["layers_" + name for name in
                          ("shape", "stride", "overflow", "nan", "overrun", "crash", "recover", "strict", "prefer")],
      ["/DQX_LAYERS_FAULT"])
build("qx_wrangle", [], ["/DQX_WRANGLE"])
