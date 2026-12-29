# SPDX-License-Identifier: GPL-3.0-or-later
import bpy


def register():
    if 'variable_mesh_v1' not in bpy.qcycles_nodes.FEATURES:
        raise RuntimeError("This host needs variable_mesh_v1")
    bpy.qcycles_nodes.register_node_module(__package__, __file__)


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__package__)
