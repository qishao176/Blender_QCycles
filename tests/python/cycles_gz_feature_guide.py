# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later

"""Check the bundled guide against real scene settings, material slots and nested instancers."""

from copy import copy
import gettext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import addon_utils
import bpy


class Layout:
    """Open every foldout and check the data and RNA property used by each control."""
    def __init__(self, expand=True):
        self.controls = []
        self.labels = []
        self.help_ids = []
        self.context_pointers = []
        self.operators = []
        self.menus = []
        self.collection_trees = []
        self.activity = {}
        self.expand = expand
        self.active = True

    def prop(self, data, prop, **kwargs):
        assert prop in data.bl_rna.properties, (data, prop)
        self.controls.append((data, prop))
        self.activity[data, prop] = self.active

    def label(self, *, text, **kwargs):
        self.labels.append(text)

    label_multiline = label

    def panel(self, identifier, *, default_closed):
        self.help_ids.append(identifier)
        return self, self if self.expand else None

    def template_list(self, list_name, list_id, owner, items, active_owner, active, **kwargs):
        assert items in owner.bl_rna.properties and active in active_owner.bl_rna.properties
        self.controls.append((owner, active))

    def template_ID(self, data, prop):
        self.prop(data, prop)

    def column(self, **kwargs):
        return copy(self)

    row = column
    split = column
    box = column

    def context_pointer_set(self, key, data):
        assert key and data is not None
        self.context_pointers.append((key, data))

    def operator(self, identifier, **kwargs):
        module, name = identifier.split('.')
        getattr(getattr(bpy.ops, module), name).get_rna_type()
        props = SimpleNamespace()
        self.operators.append((identifier, kwargs, props))
        return props

    def menu(self, identifier, **kwargs):
        assert issubclass(getattr(bpy.types, identifier), bpy.types.Menu)
        self.menus.append((identifier, kwargs))

    def separator(self, **kwargs):
        pass

    def template_view_layer_collection_tree(self, view_layer):
        self.collection_trees.append(view_layer)


def draw_panel(panel, context, *, expand=True):
    layout = Layout(expand=expand)
    panel.draw(SimpleNamespace(layout=layout, topics=getattr(panel, "topics", ()),
                               bl_category=getattr(panel, "bl_category", ""),
                               notes=getattr(panel, "notes", ()),
                               draw_settings=getattr(panel, "draw_settings", None)), context)
    return layout


assert any(mod.__name__ == "Qcycles_guide" for mod in addon_utils.modules())
guide = addon_utils.enable("Qcycles_guide")
assert guide is not None
ctx = bpy.context
scene = ctx.scene
scene.render.engine = 'CYCLES'
try:
    panels = [cls for cls in guide._registered if issubclass(cls, bpy.types.Panel)]
    assert {cls for cls in panels if not getattr(cls, "bl_parent_id", "")} == {
        guide.GZGUIDE_PT_photons, guide.GZGUIDE_PT_lpe, guide.GZGUIDE_PT_materials,
        guide.GZGUIDE_PT_deep, guide.GZGUIDE_PT_motion, guide.GZGUIDE_PT_gpu_surface_guiding,
        guide.GZGUIDE_PT_overscan, guide.QCYCLES_PT_view_layers, guide.QCYCLES_PT_dlss_render,
    }
    scene.gz_guide_use_photons = True
    assert scene.cycles.caustics_method == 'PHOTON'
    scene.cycles.caustics_method = 'MNEE'
    assert not scene.gz_guide_use_photons
    scene.gz_guide_use_photons = True
    scene.gz_guide_use_photons = False
    assert scene.cycles.caustics_method == 'MNEE'
    mesh = ctx.active_object
    mesh.data.materials.clear()
    first = bpy.data.materials.new('Mat A')
    second = bpy.data.materials.new('Mat B')
    mesh.data.materials.append(first)
    mesh.data.materials.append(second)
    mesh.active_material_index = 1
    mesh.active_material.cycles.use_disney_glossy_terminator = True
    assert second.cycles.use_disney_glossy_terminator and not first.cycles.use_disney_glossy_terminator
    scene.gz_guide_use_photons = True
    scene.cycles.use_photon_adaptive_radius = True
    scene.cycles.use_photon_guiding = True
    seen = {}
    original_layer = ctx.view_layer
    second_layer = scene.view_layers.new('Guide layer')
    area = next(area for area in ctx.screen.areas if area.type == 'VIEW_3D')
    with ctx.temp_override(area=area):
        for cls in panels:
            if cls.poll(ctx):
                seen[cls.__name__] = draw_panel(cls, ctx)
        default_layer = seen['QCYCLES_PT_view_layers']
        assert default_layer.menus[0][1]['text'] == original_layer.name
        assert (original_layer, 'material_override') in default_layer.controls
        assert (second_layer, 'material_override') not in default_layer.controls
        assert default_layer.collection_trees == [original_layer]
        assert bpy.ops.qcycles.guide_select_view_layer(layer_name=second_layer.name) == {'FINISHED'}
        selected_layer = draw_panel(guide.QCYCLES_PT_view_layers, ctx)
        menu = draw_panel(guide.QCYCLES_MT_guide_view_layers, ctx)
        assert [(args['icon'], props.layer_name) for _, args, props in menu.operators] == [
            ('RENDERLAYERS', original_layer.name), ('CHECKMARK', second_layer.name)]
    assert ctx.view_layer == original_layer
    assert ctx.window.view_layer == original_layer
    assert selected_layer.menus[0][1]['text'] == second_layer.name
    for prop in ('material_override', 'active_aov_index', 'lpe_node_tree', 'use'):
        assert (second_layer, prop) in selected_layer.controls
        assert (original_layer, prop) not in selected_layer.controls
    assert set(layer for key, layer in selected_layer.context_pointers if key == 'view_layer') == {second_layer}
    assert selected_layer.collection_trees == [second_layer]
    template = bpy.types.UILayout.bl_rna.functions['template_view_layer_collection_tree']
    assert template.parameters['view_layer'].fixed_type.identifier == 'ViewLayer'
    scene.view_layers.remove(second_layer)
    assert guide._guide_view_layer(ctx) == original_layer
    methods = scene.cycles.bl_rna.properties['caustics_method'].enum_items
    from cycles import ui, translations
    gaussian = 'GAUSSIAN_SURFACE_DENSITY'
    menu = scene.cycles.bl_rna.properties['photon_caustics_footprint']
    assert gaussian not in methods
    assert [v.identifier for v in menu.enum_items] == ['FIXED', 'DIFFERENTIAL', gaussian]
    assert translations.translations_dict["zh_HANS"][menu.translation_context, menu.enum_items[gaussian].name] == '表面光子估计'
    for item in menu.enum_items:
        scene.cycles.photon_caustics_footprint = item.identifier
        assert scene.cycles.caustics_method == 'PHOTON'
        native = draw_panel(ui.CYCLES_RENDER_PT_photon_footprint, ctx).controls
        sidebar = draw_panel(bpy.types.GZGUIDE_PT_photon_footprint, ctx).controls
        assert native == sidebar
        props = [prop for _, prop in sidebar]
        assert props.count('photon_caustics_footprint') == 1
        for prop in ('gaussian_surface_support', 'gaussian_surface_neighbors', 'use_pass_gaussian_surface'):
            assert props.count(prop) == int(item.identifier == gaussian), prop
        for prop in ('photon_caustics_radius', 'photon_caustics_gather_max', 'photon_caustics_scatter'):
            assert props.count(prop) == int(item.identifier != gaussian), prop
        for adaptive in (ui.CYCLES_RENDER_PT_photon_adaptive_reconstruction,
                         bpy.types.GZGUIDE_PT_photon_adaptive_reconstruction, guide.GZGUIDE_PT_reconstruction_help):
            assert adaptive.poll(ctx) == (item.identifier != gaussian), adaptive
        if item.identifier == gaussian:
            assert draw_panel(guide.GZGUIDE_PT_footprint_help, ctx).help_ids == props
    scene.cycles.property_unset('photon_caustics_footprint')
    for key in ('MNEE', 'PHOTON', 'LIGHT_TRACING'):
        scene.cycles.caustics_method = key
        precision = scene.cycles.bl_rna.properties['use_far_origin_precision']
        assert not precision.default and not scene.cycles.use_far_origin_precision
        assert translations.translations_dict['zh_HANS'][precision.translation_context, precision.name] == '远坐标精度修复'
        paths = draw_panel(ui.CYCLES_RENDER_PT_light_paths, ctx).controls
        assert paths.count((scene.cycles, 'use_far_origin_precision')) == 1
        header = draw_panel(guide.GZGUIDE_PT_photons, ctx, expand=False)
        assert len(header.menus) == 1 and header.menus[0][0] == "CYCLES_MT_caustics_method"
        assert header.menus[0][1]['text'] == methods[key].name
        assert [prop for _, prop in header.controls] == (
            [] if key == 'MNEE' else ['caustics_reflective', 'caustics_refractive'])
    projection = draw_panel(guide.GZGUIDE_PT_photons, ctx)
    folded = draw_panel(guide.GZGUIDE_PT_photons, ctx, expand=False)
    assert folded.help_ids == ['method_help', 'lt_participation']
    assert not any(prop.startswith('light_tracing_') for _, prop in projection.controls)
    children = [p for p in panels if getattr(p, 'bl_parent_id', '') == 'GZGUIDE_PT_photons' and p.poll(ctx)]
    assert set(children) == {guide.GZGUIDE_PT_projection_sampling, guide.GZGUIDE_PT_projection_footprint,
                             guide.GZGUIDE_PT_projection_guiding, guide.GZGUIDE_PT_projection_schedule,
                             guide.GZGUIDE_PT_photon_sources}
    controls = [ctrl for panel in children for ctrl in draw_panel(panel, ctx, expand=False).controls]
    for key in ('PHOTON', 'LIGHT_TRACING'):
        assert methods[key].description in projection.labels
        assert methods[key].description not in folded.labels
        assert methods[key].description in seen["GZGUIDE_PT_photons"].labels
    for prop in ('light_tracing_paths', 'use_photon_guiding', 'photon_cache_order', 'caustics_volume_spread',
                   'photon_caustics_separate_sampling', 'photon_caustics_sampling_budget',
                   'light_tracing_reflections', 'light_tracing_radius', 'light_tracing_preview_interval'):
        assert controls.count((scene.cycles, prop)) == 1, prop
    assert (scene.cycles, 'photon_caustics_radius') not in controls
    assert scene.cycles.caustics_volume_spread == 5.0
    assert scene.cycles.light_tracing_preview_interval == 1
    for value in (-2.0, 0.0, 500.0):
        scene.cycles.caustics_volume_spread = value
        assert scene.cycles.caustics_volume_spread == value
    scene.cycles.property_unset("caustics_volume_spread")
    original_radius = scene.cycles.photon_caustics_radius
    assert abs(scene.cycles.light_tracing_radius - .0001) < 1e-9
    scene.cycles.light_tracing_radius = original_radius * .5
    assert scene.cycles.photon_caustics_radius == original_radius
    scene.cycles.property_unset("light_tracing_radius")
    assert abs(scene.cycles.light_tracing_radius - .0001) < 1e-9
    lt_controls = draw_panel(guide.GZGUIDE_PT_materials, ctx).controls
    assert (mesh.cycles, 'is_caustics_receiver') not in lt_controls
    for prop in ('photon_caustics_geometry_normal', 'photon_caustics_zero_roughness'):
        assert (mesh.cycles, prop) in lt_controls
    assert (scene.cycles, 'deep_simple_mode') in draw_panel(guide.GZGUIDE_PT_deep, ctx).controls
    scene.cycles.caustics_method = 'MNEE'
    assert (mesh.cycles, 'is_caustics_receiver') in draw_panel(guide.GZGUIDE_PT_materials, ctx).controls
    scene.cycles.caustics_method = 'PHOTON'
    mat_controls = seen["GZGUIDE_PT_materials"].controls
    assert (mesh, "active_material_index") in mat_controls
    assert (second.cycles, "use_disney_glossy_terminator") in mat_controls
    assert (first.cycles, "use_disney_glossy_terminator") not in mat_controls
    assert (scene.cycles, "use_photon_guiding") in seen["GZGUIDE_PT_photon_guiding"].controls
    assert (scene.cycles, "use_photon_adaptive_radius") in seen["GZGUIDE_PT_photon_adaptive_reconstruction"].controls
    # Both surfaces expose the same controls immediately below the photon sampling settings.
    settings = scene.cycles
    native_schedule = ui.CYCLES_RENDER_PT_photon_schedule
    sidebar_schedule = guide.GZGUIDE_PT_photon_schedule
    for classes, schedule in ((ui.classes, native_schedule), (panels, sidebar_schedule)):
        index = classes.index(schedule)
        assert classes[index - 1].__name__.endswith('_PT_photon_sampling')
        assert classes[index + 1].__name__.endswith('_PT_photon_footprint')
        assert schedule.poll(ctx)
    memory = ui.CYCLES_RENDER_PT_performance_memory
    assert not settings.use_photon_denoising and not settings.use_photon_pass_denoising
    assert settings.photon_denoising_strength == 5
    independent = settings.bl_rna.properties["use_photon_denoising"]
    assert independent.name == "Independent Photon Denoising"
    saved = settings.use_auto_tile, settings.photon_caustics_separate_sampling
    settings.use_auto_tile = False
    settings.photon_caustics_separate_sampling = True
    settings.photon_cache_order = 'SIMULTANEOUS'
    expected = ['photon_cache_order', 'use_photon_cache', 'use_photon_denoising',
                'photon_denoising_method', 'photon_denoising_strength', 'use_photon_pass_denoising']
    for schedule in (native_schedule, sidebar_schedule):
        assert [name for _, name in draw_panel(schedule, ctx).controls] == expected
    assert not any(name in expected for _, name in draw_panel(memory, ctx).controls)
    for flag in ('use_auto_tile', 'use_photon_denoising'):
        setattr(settings, flag, True)
        assert settings.photon_cache_order == 'BEFORE'
        assert draw_panel(native_schedule, ctx).controls == draw_panel(sidebar_schedule, ctx).controls
        assert (settings, 'ui_tiled_separate') in draw_panel(native_schedule, ctx).controls
        setattr(settings, flag, False)
        assert settings.photon_cache_order == 'SIMULTANEOUS'
    assert settings.photon_denoising_method == 'OPTIX'
    for method in ('OPTIX', 'RGB', 'OPENIMAGEDENOISE', 'PRESERVE_HUE'):
        settings.photon_denoising_method = method
        for schedule in (native_schedule, sidebar_schedule):
            visible = (settings, 'photon_denoising_strength') in draw_panel(schedule, ctx).controls
            assert visible == (method in {'OPTIX', 'RGB'})
    settings.property_unset('photon_denoising_method')
    settings.property_unset('photon_cache_order')
    settings.use_auto_tile, settings.photon_caustics_separate_sampling = saved
    settings.caustics_method = 'LIGHT_TRACING'
    assert not native_schedule.poll(ctx)
    assert [name for _, name in draw_panel(memory, ctx).controls if name in expected] == ['photon_cache_order']
    settings.caustics_method = 'PHOTON'
    assert "disney_terminator" in seen["GZGUIDE_PT_materials"].help_ids

    # The ellipse method with path/normal filtering exposes every conditional reconstruction control.
    scene.cycles.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
    scene.cycles.photon_reconstruction_filter = 'PATH_NORMAL'
    scene.cycles.use_photon_neighbor_selection = True
    scene.cycles.photon_caustics_footprint = 'DIFFERENTIAL'
    scene.cycles.photon_caustics_separate_sampling = True
    scene.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    for cls in (guide.GZGUIDE_PT_sampling_help, guide.GZGUIDE_PT_reconstruction_help, guide.GZGUIDE_PT_footprint_help,
                guide.GZGUIDE_PT_guiding_help):
        controls = draw_panel(getattr(bpy.types, cls.bl_parent_id), ctx)
        opened = seen[cls.__name__]
        assert sorted(opened.help_ids) == sorted(prop for owner, prop in controls.controls if owner == scene.cycles)
        closed = draw_panel(cls, ctx, expand=False)
        assert closed.labels == [scene.cycles.bl_rna.properties[prop].name for prop in opened.help_ids]
        assert all(line in opened.labels for prop, *lines in cls.topics for line in lines)
    # The catalog used by the installed release must cover every explanatory paragraph.
    messages = Path(bpy.utils.system_resource('DATAFILES')) / 'locale/zh_HANS/LC_MESSAGES/blender.mo'
    with messages.open('rb') as catalog:
        locale = gettext.GNUTranslations(catalog)
        translate = locale.gettext
    assert translate(guide.bl_info['name']) == 'QCycles制作指南'
    assert translate(guide.GZGUIDE_PT_materials.bl_label) == '物体、灯光与材质'
    assert translate('Filter Events on a Light Path') == '筛选光路事件'
    assert 'DLSS 渲染' in translate(guide.bl_info['description'])
    from cycles.properties import enum_dlss_denoiser
    device_prefs = ctx.preferences.addons["cycles"].preferences
    old_backend = device_prefs.compute_device_type
    original = scene.cycles.device, scene.cycles.photon_caustics_count
    try:
        scene.cycles.device = 'GPU'
        for backend in ('CUDA', 'OPTIX'):
            if backend not in {e[0] for e in device_prefs.get_device_types(ctx)}:
                continue
            device_prefs.compute_device_type = backend
            vram = ui._photon_vram(ctx)
            if vram is None:
                continue
            assert vram > 0
            slot, _, maximum = ui._photon_memory_advice(scene, vram)
            print("PHOTON_VRAM", backend, vram, slot, maximum)
            settings = scene.cycles
            settings.photon_caustics_count = maximum
            panel = ui.CYCLES_RENDER_PT_photon_sampling
            warning = "Photon count may exhaust GPU memory"
            native = draw_panel(panel, ctx)
            assert warning not in native.labels and "Photon Settings Advice" not in native.labels
            info = draw_panel(bpy.types.GZGUIDE_PT_photon_sampling, ctx)
            assert "Photon Settings Advice" in info.labels and warning not in info.labels
            assert any(f"{maximum:,}" in text for text in info.labels)
            if maximum < 0x1fffffff:
                settings.photon_caustics_count = maximum + 1
                for target in (panel, bpy.types.GZGUIDE_PT_photon_sampling):
                    assert warning in draw_panel(target, ctx).labels
                assert settings.photon_caustics_count == maximum + 1
    finally:
        scene.cycles.device, scene.cycles.photon_caustics_count = original
        device_prefs.compute_device_type = old_backend
    if enum_dlss_denoiser(scene.cycles, ctx):
        settings = scene.cycles
        saved = (settings.use_denoising, settings.denoiser, settings.device, settings.dlss_render_density,
                 settings.use_auto_tile, settings.photon_caustics_separate_sampling)
        try:
            device_prefs.compute_device_type = 'CUDA'
            settings.device = 'GPU'
            settings.use_denoising = True
            settings.denoiser = 'DLSS'
            settings.use_auto_tile = True
            for density in (65, 100):
                settings.dlss_render_density = density
                assert guide.QCYCLES_PT_dlss_render.poll(ctx)
                header = draw_panel(guide.QCYCLES_PT_dlss_render, ctx)
                caustics = draw_panel(guide.GZGUIDE_PT_photons, ctx)
                if not ui.has_dlss_gpu_devices(ctx):
                    assert 'DLSS requires a supported NVIDIA GPU and path tracing' in header.labels
                    continue
                assert "DLSS disables separate caustic sampling during rendering" in header.labels
                assert "DLSS renders the full frame. Tiling is temporarily disabled" in header.labels
                native = draw_panel(ui.CYCLES_RENDER_PT_sampling_render_denoise, ctx)
                assert "DLSS disables separate caustic sampling during rendering" in native.labels
                assert "DLSS renders the full frame. Tiling is temporarily disabled" in native.labels
                assert not any("Camera changes" in label for label in native.labels)
                for key in ('dlss_render_density', 'dlss_denoise_passes'):
                    assert (settings, key) in header.controls, key
                    assert (settings, key) not in caustics.controls, key
                sampling = draw_panel(ui.CYCLES_RENDER_PT_sampling_render, ctx)
                assert (settings, 'samples') not in sampling.controls
                for key in ('dlss_animation_first_samples', 'dlss_animation_next_samples'):
                    assert (settings, key) in header.controls and (settings, key) in sampling.controls, key
                settings.use_photon_denoising = True
                try:
                    separate = draw_panel(ui.CYCLES_RENDER_PT_sampling_render_denoise, ctx)
                    assert "DLSS disables separate caustic sampling during rendering" not in separate.labels
                    assert any("DLSS reconstructs only the camera image" in text for text in separate.labels)
                    assert (settings, 'photon_cache_order') in draw_panel(native_schedule, ctx).controls
                    assert (settings, 'ui_tiled_separate') in draw_panel(panel, ctx).controls
                finally:
                    settings.use_photon_denoising = False
            settings.use_auto_tile = settings.photon_caustics_separate_sampling = False
            if ui.has_dlss_gpu_devices(ctx):
                native = draw_panel(ui.CYCLES_RENDER_PT_sampling_render_denoise, ctx)
                guide_panel = draw_panel(guide.QCYCLES_PT_dlss_render, ctx)
                for text in ("DLSS renders the full frame. Tiling is temporarily disabled",
                             "DLSS shares the camera budget and caustics are sampled with the scene"):
                    assert text in guide_panel.labels and text not in native.labels
                assert "DLSS disables separate caustic sampling during rendering" not in native.labels
            settings.use_denoising = False
            assert not guide.QCYCLES_PT_dlss_render.poll(ctx)
        finally:
            (settings.use_denoising, settings.denoiser, settings.device, settings.dlss_render_density,
             settings.use_auto_tile, settings.photon_caustics_separate_sampling) = saved
            device_prefs.compute_device_type = old_backend
    assert locale.pgettext('Operator', 'Select View Layer') == '选择视图层'
    from cycles import viewport
    tree = bpy.data.node_groups.new('Translated Event', 'LPENodeTree')
    tree.nodes.new('LPENodeEvent')
    event = tree.nodes.new('LPENodeEvent')
    viewer = tree.nodes.new('LPENodeViewer')
    link = tree.links.new(event.outputs[0], viewer.inputs[0])
    prefs = ctx.preferences.view
    language = prefs.language
    interface_translation = prefs.use_translate_interface
    tooltip_translation = prefs.use_translate_tooltips
    try:
        prefs.use_translate_interface = True
        prefs.use_translate_tooltips = True
        for language_id, segment_name, presence_name, presence_tip in (
            ('zh_HANS', '到相机的连续散射', '至少一次', '选定光路中至少出现一次指定事件，允许夹杂其他事件'),
            ('zh_HANT', '到相機的連續散射', '至少一次', '選定光路中至少出現一次指定事件，允許夾雜其他事件'),
        ):
            prefs.language = language_id
            tr = bpy.app.translations.pgettext_iface
            tip = bpy.app.translations.pgettext_tip
            if language_id == 'zh_HANS':
                assert tr(guide.QCYCLES_PT_dlss_render.bl_label, '*') == 'DLSS 渲染'
                assert tr("Photon count may exhaust GPU memory", "CyclesPhotonCaustics") == "每轮光子数过高，显存可能不足"
                for schedule in (native_schedule, sidebar_schedule):
                    assert tr(schedule.bl_label, schedule.bl_translation_context) == "光子渲染与降噪"
                assert tr("Photon Render Order", "CyclesPhotonCaustics") == "光子渲染方式"
                assert tr(independent.name, independent.translation_context) == "光子独立降噪"
                from cycles import properties as cycles_props
                assert [tr(v[1], "CyclesPhotonCaustics") for v in cycles_props._PHOTON_RENDER_ORDERS] == [
                    "场景采样前", "场景采样后", "同时"]
                assert all(tr(line) != line for _, *notes in guide.GZGUIDE_PT_schedule_help.topics for line in notes)
                for cls in vars(cycles_props).values():
                    if not isinstance(cls, type) or not cls.__name__.startswith('Cycles') or not hasattr(cls, 'bl_rna'):
                        continue
                    for prop in cls.bl_rna.properties:
                        ctxt = prop.translation_context
                        if ctxt != 'CyclesPhotonCaustics' and not any(
                                part in prop.identifier for part in ('caustic', 'photon', 'light_tracing')):
                            continue
                        for entry in [prop] + (list(prop.enum_items) if prop.type == 'ENUM' else []):
                            if entry.name and entry.name not in {'OptiX', 'OpenImageDenoise'}:
                                assert tr(entry.name, ctxt) != entry.name, entry.name
                            if entry.description:
                                assert tip(entry.description) != entry.description, entry.description
                                assert tip(entry.description, ctxt) != entry.description, entry.description
                for _, name, description, _ in cycles_props._PHOTON_RENDER_ORDERS:
                    assert tr(name, 'CyclesPhotonCaustics') != name, name
                    assert tip(description) != description, description
                for key in ('PHOTON', 'LIGHT_TRACING'):
                    summary = methods[key].description
                    assert tr(summary, 'CyclesPhotonCaustics') == tip(summary) != summary, summary
                for child in children:
                    if issubclass(child, guide.ProjectionPanel):
                        assert tr(child.bl_label, 'CyclesPhotonCaustics') != child.bl_label
                        for _, *notes in getattr(child, 'notes', ()):
                            for note in notes:
                                assert tr(note, 'CyclesPhotonCaustics') != note, note
            mode = event.bl_rna.properties['mode']
            assert tr(mode.enum_items['PATH_SEGMENT'].name, mode.translation_context) == segment_name
            count_mode = event.bl_rna.properties['count_mode']
            presence = count_mode.enum_items['AT_LEAST_ONCE']
            assert tr(presence.name, count_mode.translation_context) == presence_name
            assert tip(presence.description, count_mode.translation_context) == 'QCycles: ' + presence_tip
            event.mode = 'PATH_COUNT'
            event.count_mode = 'AT_LEAST_ONCE'
            assert viewport.link_label(link) == '事件.001 · 光路'
            with ctx.temp_override(area=area), patch('_cycles.lpe_viewport_select') as publish:
                shading = ctx.space_data.shading.cycles
                previous_overlay = shading.lpe_overlay_output
                try:
                    shading.lpe_overlay_output = 'LPE Viewer'
                    viewport.publish_display(shading, ctx, link)
                    assert publish.call_args.args[-1].endswith('(事件.001 · 光路)')
                finally:
                    shading.lpe_overlay_output = previous_overlay
        event.label = 'Custom Event'
        assert viewport.link_label(link) == 'Custom Event · 光路'
        event.label = ''
        event.name = 'Camera path'
        assert viewport.link_label(link) == 'Camera path · 光路'
    finally:
        prefs.language = language
        prefs.use_translate_interface = interface_translation
        prefs.use_translate_tooltips = tooltip_translation
    for panel in guide._registered:
        for identifier, *lines in getattr(panel, 'topics', ()):
            if identifier in {'caustics_volume_spread', 'photon_cache_order', 'use_photon_cache',
                              'use_photon_denoising', 'photon_denoising_method', 'photon_denoising_strength',
                              'use_photon_pass_denoising'}:
                from cycles.translations import translations_dict
                assert all(translations_dict['zh_HANS']['*', line] != line for line in lines)
                continue
            assert all(translate(line) != line for line in lines), panel
    for _, *lines in guide._WORLD_TOPICS:
        assert all(translate(line) != line for line in lines)
    gpu_panel = guide.GZGUIDE_PT_gpu_surface_guiding
    assert tuple(prop for _, prop in seen[gpu_panel.__name__].controls) == (
        'use_gpu_guiding', 'gpu_guiding_training_samples', 'gpu_guiding_probability')
    with patch('cycles.ui.use_optix', return_value=True):
        scene.cycles.use_gpu_guiding = False
        assert not draw_panel(gpu_panel, ctx).activity[scene.cycles, 'gpu_guiding_probability']
        scene.cycles.use_gpu_guiding = True
        assert draw_panel(gpu_panel, ctx).activity[scene.cycles, 'gpu_guiding_training_samples']
    with patch('cycles.ui.use_cuda', return_value=False), patch('cycles.ui.use_optix', return_value=False):
        assert any('CUDA or OptiX' in line for line in draw_panel(gpu_panel, ctx).labels)

    overscan_panel = guide.GZGUIDE_PT_overscan
    for mode, fields in (('PERCENTAGE', ['overscan_size']),
                         ('PIXELS', ['overscan_left', 'overscan_right', 'overscan_bottom', 'overscan_top'])):
        scene.cycles.overscan_mode = mode
        panel = draw_panel(overscan_panel, ctx)
        assert [prop for _, prop in panel.controls] == ['overscan_mode', *fields]
        setattr(scene.cycles, fields[0], 5)
        assert scene.cycles.use_overscan
        setattr(scene.cycles, fields[0], 0)
        assert not scene.cycles.use_overscan
    scene.render.use_border = True
    assert not draw_panel(overscan_panel, ctx).activity[scene.cycles, 'overscan_left']
    scene.render.use_border = False
    mesh.select_set(False)
    assert guide._active_object(ctx) is None
    light = bpy.data.objects['Light']
    light.select_set(True)
    ctx.view_layer.objects.active = light
    for panel in (guide.GZGUIDE_PT_photon_sources, guide.GZGUIDE_PT_materials):
        layout = draw_panel(panel, ctx)
        for prop in ("is_caustics_light", "photon_radius_scale", "photon_strength"):
            assert (light.data.cycles, prop) in layout.controls
        assert (light.cycles, "visible_photon") in layout.controls
        assert "light_factors" in layout.help_ids
    light.data.cycles.is_caustics_light = True
    light.cycles.visible_photon = True
    scene.cycles.caustics_method = 'LIGHT_TRACING'
    for enabled in (False, True):
        light.cycles.visible_photon = enabled
        layout = draw_panel(guide.GZGUIDE_PT_materials, ctx)
        assert layout.activity[light.data.cycles, "photon_strength"] == enabled
        assert (light.data.cycles, "photon_radius_scale") not in layout.controls
        assert (light.cycles, "visible_photon") in layout.controls
    scene.cycles.caustics_method = 'PHOTON'
    for enabled in (False, True):
        scene.gz_guide_use_photons = enabled
        layout = draw_panel(guide.GZGUIDE_PT_materials, ctx)
        assert layout.activity[light.data.cycles, "photon_radius_scale"] == enabled
        assert layout.activity[light.data.cycles, "photon_strength"] == enabled
        assert ((light.cycles, "visible_photon") in layout.controls) == enabled
    parts = bpy.data.collections.new('Parts')
    parts.objects.link(mesh)
    inner = bpy.data.objects.new('Inner', None)
    inner.instance_type = 'COLLECTION'
    inner.instance_collection = parts
    outer_parts = bpy.data.collections.new('Nested')
    outer_parts.objects.link(inner)
    root = bpy.data.objects.new('Root', None)
    root.instance_type = 'COLLECTION'
    root.instance_collection = outer_parts
    scene.collection.objects.link(root)
    for ob in (root, inner, mesh):
        ob.cycles.is_caustics_caster = True
        ob.cycles.use_nested_dielectric = True
    for mat in (first, second):
        mat.cycles.nested_dielectric_priority = 2
        mat.cycles.caustics_reflective = True
        mat.cycles.caustics_refractive = True
    assert list(guide.instance_issues(root, ctx)) == []
    inner.cycles.is_caustics_caster = False
    second.cycles.nested_dielectric_priority = 0
    assert set(guide.instance_issues(root, ctx)) == {
        (inner.name, "Cast Shadow Caustics is disabled"), (mesh.name + " / Mat B", "Medium priority is zero")}
    second.cycles.caustics_refractive = False
    assert (mesh.name + " / Mat B", "Reflection only, refractive caustics disabled") in set(guide.instance_issues(root, ctx))
    ctx.view_layer.material_override = first
    assert list(guide.instance_issues(root, ctx)) == [(inner.name, "Cast Shadow Caustics is disabled")]
finally:
    addon_utils.disable("Qcycles_guide")
assert not hasattr(bpy.types.Scene, "gz_guide_use_photons")
assert addon_utils.enable("Qcycles_guide")
print("GZ_FEATURE_GUIDE_PASSED")
