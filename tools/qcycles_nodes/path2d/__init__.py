# SPDX-License-Identifier: GPL-2.0-or-later
import bpy


def register():
    api = getattr(bpy, "qcycles_nodes", None)
    required = {"node_trust_v1", "socket_schema_v1", "color_device_v1", "curve_2d_v1",
                "node_description_v1", "label_translations_v1", "resource_policy_v1", "worker_warning_v1"}
    if getattr(api, "PROTOCOL", None) != 1 or not required.issubset(getattr(api, "FEATURES", ())):
        raise RuntimeError("UNSUPPORTED_HOST")
    if not api.is_trusted():
        raise RuntimeError("NODE_EXTENSIONS_DISABLED")
    api.register_node_module(__name__, __file__)


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__name__)
