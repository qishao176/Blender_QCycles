# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run shader input menu callbacks without a window, including output search."""

import unittest
from types import SimpleNamespace

import bpy


class RecordingLayout:
    def __init__(self):
        self.operators = []

    def operator(self, operator_id, **_kwargs):
        props = SimpleNamespace()
        if operator_id == 'node.add_node':
            props.use_transform = False
        self.operators.append((operator_id, props))
        return props

    def separator(self):
        pass

    def menu(self, _menu_id):
        pass

    def template_node_asset_menu_items(self, **_kwargs):
        pass


class MenuContext:
    """Keep the real menu helpers; only replace the RNA-owned drawing layout."""

    def __init__(self, menu_type):
        self.menu_type = menu_type
        self.layout = RecordingLayout()

    def __getattr__(self, name):
        return getattr(self.menu_type, name)


class ShaderInputMenuTest(unittest.TestCase):
    def test_photon_capture_surface_menu(self):
        for menu_id in ('NODE_MT_category_shader_shader', 'NODE_MT_shader_node_shader_swap'):
            menu_type = getattr(bpy.types, menu_id)
            for engine, shader_type, owner, expected in (
                    ('CYCLES', 'OBJECT', 'MESH', 1), ('CYCLES', 'OBJECT', 'LIGHT', 0),
                    ('CYCLES', 'WORLD', None, 0), ('BLENDER_EEVEE', 'OBJECT', 'MESH', 0)):
                context = SimpleNamespace(
                    engine=engine, is_menu_search=False,
                    space_data=SimpleNamespace(tree_type='ShaderNodeTree', shader_type=shader_type,
                                               id_from=SimpleNamespace(type=owner) if owner else None))
                menu = MenuContext(menu_type)
                menu_type.draw(menu, context)
                entries = [p for _, p in menu.layout.operators if getattr(p, 'type', '') == 'ShaderNodePhotonCapture']
                self.assertEqual(len(entries), expected, (menu_id, engine, owner))

    def test_add_swap_and_output_search(self):
        tree = bpy.data.node_groups.new('Input menu regression', 'ShaderNodeTree')
        try:
            paths = {name: tree.nodes.new(name) for name in (
                'ShaderNodeLightPath', 'ShaderNodePhotonPath')}
            self.assertEqual(paths['ShaderNodePhotonPath'].outputs[-1].identifier, 'Is Photon Receiver Evaluation')
            self.assertEqual(len(paths['ShaderNodePhotonPath'].outputs), 22)
            for menu_id in ('NODE_MT_category_shader_input', 'NODE_MT_shader_node_input_swap'):
                menu_type = getattr(bpy.types, menu_id)
                for engine in ('CYCLES', 'BLENDER_EEVEE'):
                    for shader_type, owner_type in (
                            ('OBJECT', 'MESH'), ('OBJECT', 'LIGHT'), ('WORLD', None), ('LINESTYLE', None)):
                        for search in (False, True):
                            with self.subTest(menu=menu_id, engine=engine, owner=owner_type,
                                              shader_type=shader_type, search=search):
                                context = SimpleNamespace(
                                    engine=engine, is_menu_search=search,
                                    space_data=SimpleNamespace(
                                        tree_type='ShaderNodeTree', shader_type=shader_type,
                                        id_from=SimpleNamespace(type=owner_type) if owner_type else None))
                                menu = MenuContext(menu_type)
                                menu_type.draw(menu, context)
                                for node_id, node in paths.items():
                                    entries = [props for _, props in menu.layout.operators if props.type == node_id]
                                    self.assertEqual(sum(not hasattr(p, 'visible_output') for p in entries), 1)
                                    outputs = [p.visible_output for p in entries if hasattr(p, 'visible_output')]
                                    self.assertEqual(outputs, [s.name for s in node.outputs] if search else [])
        finally:
            bpy.data.node_groups.remove(tree)


if __name__ == '__main__':
    unittest.main(argv=[__file__])
