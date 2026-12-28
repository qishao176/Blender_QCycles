# SPDX-License-Identifier: GPL-2.0-or-later
import bpy


def register():
    api = getattr(bpy, "qcycles_nodes", None)
    if "gizmo_interaction_v1" not in getattr(api, "FEATURES", ()):
        raise RuntimeError("UNSUPPORTED_HOST")
    api.register_node_module(__name__, __file__)


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__name__)
