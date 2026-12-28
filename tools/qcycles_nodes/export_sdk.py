# SPDX-License-Identifier: GPL-2.0-or-later
"""Check or export the committed node SDK for an unmodified Blender 5.3.1.

    python tools/qcycles_nodes/export_sdk.py --checkout . HEAD
    python tools/qcycles_nodes/export_sdk.py --checkout . HEAD --output nodes.patch

Requires the SDK and both base commits locally. No fetch, checkout, branch
or remote configuration is required. Only --output creates a persistent file.
Review the patch before distribution. The path and content checks cannot
detect every unrelated change or secret within an approved source file.
"""

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile


# The reviewed port is specific to this pair of Blender and fork trees.
BLENDER = "6dba84d904e6d8ed72ba6c96396bd0417bf821b5"
BASE = "427c8b50e1ff0f84c8065b4b518d40b1ee53abc0"
SDK_117 = "966c0b8a6328112cba0415c9c0d26e7c39c470cc"
EXPORTER = "tools/qcycles_nodes/export_sdk.py"
SDK_FILES = set("""
doc/qcycles_external_node_sdk_contract.md
doc/qcycles_external_node_sdk_design.md
doc/qcycles_external_node_sdk_showcase.md
locale/po/zh_HANS.po
scripts/addons_core/bl_pkg/bl_extension_ops.py
scripts/modules/addon_utils.py
scripts/modules/bpy/__init__.py
scripts/modules/bpy/qcycles_nodes.py
scripts/modules/bpy/qx_gizmos.py
scripts/startup/bl_operators/node.py
scripts/startup/bl_ui/node_add_menu_compositor.py
scripts/startup/bl_ui/space_node.py
scripts/startup/bl_ui/space_userpref.py
source/blender/blenkernel/BKE_callbacks.hh
source/blender/blenkernel/intern/node_tree_update.cc
source/blender/blenkernel/intern/text.cc
source/blender/blenlib/BLI_memory_cache.hh
source/blender/blenlib/intern/memory_cache.cc
source/blender/compositor/COM_context.hh
source/blender/compositor/COM_render_context.hh
source/blender/compositor/intern/context.cc
source/blender/compositor/intern/render_context.cc
source/blender/depsgraph/intern/builder/deg_builder_nodes.cc
source/blender/depsgraph/intern/builder/deg_builder_relations.cc
source/blender/editors/geometry/node_group_operator.cc
source/blender/editors/object/object_bake_simulation.cc
source/blender/editors/object/object_modifier.cc
source/blender/editors/space_image/space_image.cc
source/blender/editors/space_node/node_draw.cc
source/blender/editors/space_node/node_intern.hh
source/blender/editors/space_node/node_select.cc
source/blender/editors/space_node/space_node.cc
source/blender/makesdna/DNA_userdef_types.h
source/blender/makesrna/intern/rna_nodetree.cc
source/blender/makesrna/intern/rna_text_api.cc
source/blender/makesrna/intern/rna_userdef.cc
source/blender/modifiers/intern/MOD_nodes.cc
source/blender/nodes/CMakeLists.txt
source/blender/nodes/NOD_compositor_curve.hh
source/blender/nodes/NOD_compositor_gizmos.hh
source/blender/nodes/NOD_qx.hh
source/blender/nodes/QX_wire.hh
source/blender/nodes/composite/CMakeLists.txt
source/blender/nodes/composite/nodes/node_composite_qx_curve_position.cc
source/blender/nodes/composite/nodes/node_composite_qx_external.cc
source/blender/nodes/geometry/CMakeLists.txt
source/blender/nodes/geometry/nodes/node_geo_qx_external.cc
source/blender/nodes/intern/compositor_gizmos.cc
source/blender/nodes/intern/geometry_nodes_lazy_function.cc
source/blender/nodes/intern/qx_worker.cc
source/blender/python/intern/bpy.cc
source/blender/python/intern/bpy_app_handlers.cc
source/blender/render/intern/compositor.cc
source/blender/render/intern/engine.cc
source/blender/render/intern/pipeline.cc
tools/qcycles_nodes/example_worker.hh
tools/qcycles_nodes/controls/__init__.py
tools/qcycles_nodes/controls/blender_manifest.toml
tools/qcycles_nodes/controls/build.py
tools/qcycles_nodes/controls/example.py
tools/qcycles_nodes/controls/launch.py
tools/qcycles_nodes/controls/nodes.json
tools/qcycles_nodes/controls/worker.cc
tools/qcycles_nodes/trajectory/__init__.py
tools/qcycles_nodes/trajectory/blender_manifest.toml
tools/qcycles_nodes/trajectory/nodes.json
tools/qcycles_nodes/trajectory/worker.cc
tools/qcycles_nodes/trajectory/build.py
tools/qcycles_nodes/trajectory/example.py
tools/qcycles_nodes/path2d/__init__.py
tools/qcycles_nodes/path2d/blender_manifest.toml
tools/qcycles_nodes/path2d/nodes.json
tools/qcycles_nodes/path2d/worker.cc
tools/qcycles_nodes/path2d/build.py
tools/qcycles_nodes/path2d/example.py
tests/qcycles_nodes/build_packages.py
tests/qcycles_nodes/gpu_gain.hh
tests/qcycles_nodes/helper.cc
tests/qcycles_nodes/cuda_heap_probe.cu
tests/qcycles_nodes/test_gpu_memory.py
tests/qcycles_nodes/reject.py
tests/qcycles_nodes/run_windows.ps1
tests/qcycles_nodes/test_chains.py
tests/qcycles_nodes/test_private.py
tests/qcycles_nodes/test_compositor_policy.py
tests/qcycles_nodes/test_curve.py
tests/qcycles_nodes/test_path2d.py
tests/qcycles_nodes/test_sample_curve.py
tests/qcycles_nodes/test_drop.py
tests/qcycles_nodes/test_dynamic_gizmos.py
tests/qcycles_nodes/test_cycles.py
tests/qcycles_nodes/test_schema.py
tests/qcycles_nodes/test_simulation.py
tests/qcycles_nodes/test_layers.py
tests/qcycles_nodes/test_layers_hd.py
tests/qcycles_nodes/test_uhd.py
tests/qcycles_nodes/test_windows.py
tests/qcycles_nodes/test_wrangle.py
tests/qcycles_nodes/worker.cc
tools/qcycles_nodes/wrangle.hh
""".split())

# Fail if these fork-only edits change: they would otherwise be dropped silently.
FORK_ONLY = {
    "source/blender/editors/space_node/node_compositor_job.cc": "933943adf902095f914711e174c1e6d30c6f0714",
    "source/blender/nodes/composite/nodes/node_composite_file_output.cc": "32c131b442c85a004ec0b2e20480ddd3f9952ee0",
}
ADAPT = {
    "source/blender/compositor/COM_context.hh",
    "source/blender/compositor/COM_render_context.hh",
    "source/blender/render/intern/compositor.cc",
    "source/blender/render/intern/pipeline.cc",
    "scripts/startup/bl_ui/space_node.py",
    "source/blender/nodes/composite/nodes/node_composite_qx_external.cc",
    "tests/qcycles_nodes/test_windows.py",
}
DIFF = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--full-index", "--no-color")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def export_base(git, tip):
    """Exclude renderer history already present when the reviewed SDK was integrated."""
    merges = git("rev-list", "--parents", "--merges", "--ancestry-path", BASE + ".." + tip)
    parents = [row[1] for row in (line.split() for line in merges.decode().splitlines())
               if len(row) == 3 and row[2] == SDK_117]
    if not parents:
        return BASE
    require(len(parents) == 1, "Ambiguous SDK integration")
    # The entire SDK must start with the original reviewed context. Still check
    # the full integration diff below so unrelated additions cannot slip through.
    scope = SDK_FILES | set(FORK_ONLY) | {EXPORTER}
    require(not git(*DIFF, "--name-only", BASE, parents[0], "--", *sorted(scope)),
            "Review SDK files in the integration base")
    return parents[0]


def replace_once(text, before, after):
    require(before and text.count(before) == 1, "Missing or ambiguous anchor: " + before[:80])
    return text.replace(before, after)


def adapt(git, tip, path):
    """Map only reviewed changes, using exact, unique upstream context."""
    if path.endswith("/COM_render_context.hh"):
        # Stock Blender lacks the report pointer provided by the fork's Deep EXR path.
        require(git("rev-parse", tip + ":" + path).strip() == b"73d5e32891403723403e0c80cd7282555fe73c06",
                "Review new RenderContext changes")
        text = git("show", BLENDER + ":" + path).decode()
        text = replace_once(text, "struct RenderResult;", "struct RenderResult;\nstruct ReportList;")
        anchor = "  bool is_animation_render = false;"
        return replace_once(text, anchor, anchor + "\n  bool evaluation_failed = false;\n"
                            "  ReportList *reports = nullptr;")

    if path.endswith(("/node_composite_qx_external.cc", "/test_windows.py")):
        text = git("show", tip + ":" + path).decode()
    else:
        text = git("show", BLENDER + ":" + path).decode()
        context = "1" if path.endswith(("/space_node.py", "/pipeline.cc")) else "3"
        diff = git(*DIFF, "--unified=" + context, BASE, tip, "--", path).decode()
        hunks = re.split(r"(?m)^@@ [^\n]+\n", diff)[1:]
        require(hunks, "Missing text changes in " + path)
        for hunk in hunks:
            lines = hunk.splitlines(keepends=True)
            before = "".join(s[1:] for s in lines if s.startswith((" ", "-")))
            after = "".join(s[1:] for s in lines if s.startswith((" ", "+")))
            if path.endswith("/render/intern/compositor.cc") and "scene_has_live_group_output" in before:
                # Blender already realizes the final output to the scene canvas.
                require("needs_canvas" in after and len([s for s in lines if s.startswith("+")]) == 5,
                        "Review fork overscan changes")
                continue
            text = replace_once(text, before, after)

    if path.endswith("/pipeline.cc"):
        anchor = "        compositor::RenderContext compositor_render_context;"
        return replace_once(text, anchor, anchor + "\n        compositor_render_context.reports = re->reports;")
    if path.endswith("/COM_context.hh"):
        return replace_once(text, "  /* The final render writer needs a canvas-sized buffer for external images. */\n"
                            "  bool has_external_image = false;\n\n", "")
    if path.endswith("/node_composite_qx_external.cc"):
        return replace_once(text, "    context().has_external_image = true;\n", "")
    if path.endswith("/test_windows.py"):
        text = replace_once(text, '        files.format.media_type = "DEEP_EXR"\n'
                            '        files.directory = str(profile.parent / "deep")\n'
                            '        render("deep_guard", "Direct Deep EXR output")\n'
                            '        assert not list((profile.parent / "deep").glob("*"))\n', "")
        return replace_once(text, 'render("after_deep")', 'render("after_file_output")')
    return text


def check_patch(patch):
    require(b"GIT binary patch" not in patch and b"Binary files " not in patch, "Binary change")
    private = re.compile(r"(?i)(?<!\w)[a-z]:[\\/]|/(?:home|Users)/|-----BEGIN .*PRIVATE KEY"
                         r"|https?://[^/\s]+:[^/\s]+@|(?:github_pat_|gh[pousr]_)[\w]{20,}")
    fork = re.compile(r"is_scene_render|DEEP_EXR|scene_has_live_group_output|has_external_image"
                      r"|NODE_MT_lpe_|deep_output_sources|LPENodeTree|deep_guard")
    for chunk in re.split(r"(?m)^diff --git ", patch.decode())[1:]:
        path = chunk.split(" ", 1)[0][2:]
        require(path in SDK_FILES, "Unexpected output path")
        for line in chunk.splitlines():
            if line.startswith("+"):
                require(not private.search(line), "Check for local paths or credentials in " + path)
                # The three SDK documents also describe the fork-specific tests.
                if not path.startswith("doc/"):
                    require(not fork.search(line), "Check for fork dependencies in " + path)


def export(checkout, commit, scratch):
    # Ignore inherited git indexes, worktrees, rewrite rules and object stores.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="",
               GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(*args, cwd=scratch, data=None):
        return subprocess.run(["git", *args], cwd=cwd, env=env, input=data,
                              stdout=subprocess.PIPE, check=True).stdout

    tip = git("rev-parse", "--verify", "--end-of-options", commit + "^{commit}", cwd=checkout).decode().strip()
    objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects", cwd=checkout).decode().strip()
    require(os.pathsep not in objects, "Git object path contains a path list separator")
    # The source is only an alternate object store. All writes, including Git
    # objects and both test indexes, stay inside the temporary bare repository.
    git("init", "--quiet", "--bare", "--template=")
    env.update(GIT_ALTERNATE_OBJECT_DIRECTORIES=objects, GIT_INDEX_FILE=str(scratch / "export.idx"))
    git("merge-base", "--is-ancestor", BLENDER, BASE)
    git("merge-base", "--is-ancestor", BASE, tip)
    base = export_base(git, tip)
    paths = set()
    raw = git(*DIFF, "--raw", "-z", base, tip).split(b"\0")[:-1]
    require(len(raw) % 2 == 0, "Expected one path per diff record")
    for record, path in zip(raw[::2], raw[1::2]):
        require(record.startswith((b":000000 100644 ", b":100644 100644 ")) and
                record.endswith((b" A", b" M")), "Only added or modified regular files are supported")
        # After integration the renderer evolves independently. Exclude edits
        # to existing Cycles sources and tests, never additions or SDK files.
        if (base != BASE and record.endswith(b" M") and
                path.startswith((b"intern/cycles/", b"tests/python/cycles_"))):
            continue
        paths.add(path.decode())
    paths.discard(EXPORTER)
    for path, oid in FORK_ONLY.items():
        require(path in paths and git("rev-parse", tip + ":" + path).decode().strip() == oid,
                "Review fork-only changes in " + path)
        paths.remove(path)
    require(paths <= SDK_FILES, "Review paths outside SDK allowlist: " + ", ".join(sorted(paths - SDK_FILES)))
    require(ADAPT <= paths and paths - ADAPT, "Incomplete SDK commit range")
    git("read-tree", BLENDER)
    plain = git(*DIFF, BASE, tip, "--", *sorted(paths - ADAPT))
    git("apply", "--cached", "--whitespace=error", "-", data=plain)
    for path in sorted(ADAPT):
        content = adapt(git, tip, path).encode()
        oid = git("hash-object", "-w", "--stdin", data=content).decode().strip()
        git("update-index", "--add", "--cacheinfo", "100644," + oid + "," + path)

    git(*DIFF, "--cached", "--check", BLENDER)
    require(set(git(*DIFF, "--cached", "--name-only", BLENDER).decode().splitlines()) == paths,
            "Unexpected change set after adapting fork context")
    patch = git(*DIFF, "--cached", BLENDER)
    check_patch(patch)
    env["GIT_INDEX_FILE"] = str(scratch / "check.idx")
    git("read-tree", BLENDER)
    git("apply", "--cached", "--check", "--whitespace=error", "-", data=patch)
    git("apply", "--cached", "--whitespace=error", "-", data=patch)
    require(git(*DIFF, "--cached", BLENDER) == patch, "Validation round trip mismatch")
    for path in sorted(paths):
        if path.endswith(".py"):
            compile(git("show", ":" + path), path, "exec")
    print("SDK", tip, "Blender", BLENDER)
    print(git(*DIFF, "--cached", "--shortstat", BLENDER).decode().strip())
    print("PASS isolated git apply --cached --check, exact reapply and Python syntax")
    print("No compilation or runtime validation performed.")
    print("SHA256", hashlib.sha256(patch).hexdigest())
    return patch


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("commit", nargs="?", default="HEAD", help="committed SDK revision (default: HEAD)")
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parents[2],
                        help="local repository containing all three commits")
    parser.add_argument("--output", type=Path, help="write a new .patch file after verification")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="blender-sdk-") as temp:
            patch = export(args.checkout, args.commit, Path(temp).resolve())
        if args.output:
            require(args.output.suffix == ".patch", "Use a new .patch file")
            with args.output.open("xb") as stream:
                stream.write(patch)
            print("Wrote", args.output)
    except (ValueError, OSError, SyntaxError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Export failed: {error}\n")


if __name__ == "__main__":
    main()
