/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edinterface
 */

#include "BKE_context.hh"
#include "BKE_layer.hh"

#include "BLI_array.hh"
#include "BLI_listbase.hh"
#include "BLI_string_ref.hh"

#include "BLT_translation.hh"

#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_scene_types.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "UI_interface_layout.hh"
#include "UI_tree_view.hh"
#include "interface_intern.hh"

#include <fmt/format.h>

namespace blender::ui {

static void handle_layer_buttons(bContext *C, void *arg1, void *arg2)
{
  Button *but = static_cast<Button *>(arg1);
  const int cur = POINTER_AS_INT(arg2);
  wmWindow *win = CTX_wm_window(C);
  const bool shift = win->runtime->eventstate->modifier & KM_SHIFT;

  if (!shift) {
    const int tot = RNA_property_array_length(&but->rnapoin, but->rnaprop);

    BLI_assert(cur < tot);
    Array<bool, RNA_STACK_ARRAY> value_array(tot);
    value_array.fill(false);
    value_array[cur] = true;

    /* Normally clicking only selects one layer */
    RNA_property_boolean_set_array(&but->rnapoin, but->rnaprop, value_array.data());
  }

  /* view3d layer change should update depsgraph (invisible object changed maybe) */
  /* see `view3d_header.cc` */
}

void template_layers(Layout *layout,
                     PointerRNA *ptr,
                     const StringRefNull propname,
                     PointerRNA *used_ptr,
                     const char *used_propname,
                     int active_layer)
{
  const int cols_per_group = 5;

  PropertyRNA *prop = RNA_struct_find_property(ptr, propname.c_str());
  if (!prop) {
    RNA_warning(
        "layers property not found: %s.%s", RNA_struct_identifier(ptr->type), propname.c_str());
    return;
  }

  /* the number of layers determines the way we group them
   * - we want 2 rows only (for now)
   * - The number of columns (cols) is the total number of buttons per row the 'remainder'
   *   is added to this, as it will be ok to have first row slightly wider if need be.
   * - For now, only split into groups if group will have at least 5 items.
   */
  const int layers = RNA_property_array_length(ptr, prop);
  const int cols = (layers / 2) + (layers % 2);
  const int groups = ((cols / 2) < cols_per_group) ? (1) : (cols / cols_per_group);

  PropertyRNA *used_prop = nullptr;
  if (used_ptr && used_propname) {
    used_prop = RNA_struct_find_property(used_ptr, used_propname);
    if (!used_prop) {
      RNA_warning("used layers property not found: %s.%s",
                  RNA_struct_identifier(ptr->type),
                  used_propname);
      return;
    }

    if (RNA_property_array_length(used_ptr, used_prop) < layers) {
      used_prop = nullptr;
    }
  }

  /* layers are laid out going across rows, with the columns being divided into groups */

  for (int group = 0; group < groups; group++) {
    Layout &uCol = layout->column(true);

    for (int row = 0; row < 2; row++) {
      Layout &uRow = uCol.row(true);
      Block *block = uRow.block();
      int layer = groups * cols_per_group * row + cols_per_group * group;

      /* add layers as toggle buts */
      for (int col = 0; (col < cols_per_group) && (layer < layers); col++, layer++) {
        int icon = 0;
        const int butlay = 1 << layer;

        if (active_layer & butlay) {
          icon = ICON_LAYER_ACTIVE;
        }
        else if (used_prop && RNA_property_boolean_get_index(used_ptr, used_prop, layer)) {
          icon = ICON_LAYER_USED;
        }

        Button *but = uiDefAutoButR(
            block, ptr, prop, layer, "", icon, 0, 0, UI_UNIT_X / 2, UI_UNIT_Y / 2);
        button_func_set(but, handle_layer_buttons, but, POINTER_FROM_INT(layer));
        but->type = ButtonType::Toggle;
      }
    }
  }
}

namespace {

class LayerCollectionTreeItem final : public BasicTreeViewItem {
 private:
  ID &scene_id_;
  LayerCollection &collection_;
  bool is_root_;

 public:
  LayerCollectionTreeItem(ID &scene_id, LayerCollection &collection, const bool is_root)
      : BasicTreeViewItem(is_root ? IFACE_("Scene Collection") :
                                   collection.collection->id.name + 2,
                          ICON_OUTLINER_COLLECTION),
        scene_id_(scene_id),
        collection_(collection),
        is_root_(is_root)
  {
    disable_activatable();
  }

  void build_row(Layout &row) override
  {
    Layout &name = row.row(true);
    name.alignment_set(LayoutAlign::Left);
    add_label(name);

    if (is_root_) {
      return;
    }

    PointerRNA ptr = RNA_pointer_create_discrete(&scene_id_, RNA_LayerCollection, &collection_);
    Layout &toggles = row.row(true);
    toggles.alignment_set(LayoutAlign::Right);
    toggles.use_property_decorate_set(false);
    constexpr eUI_Item_Flag flags = ITEM_R_ICON_ONLY | ITEM_R_NO_BG;
    toggles.prop(&ptr, "exclude", flags, "", ICON_NONE);

    Layout &visibility = toggles.row(true);
    visibility.active_set(!(collection_.flag & LAYER_COLLECTION_EXCLUDE));
    visibility.prop(&ptr, "hide_viewport", flags, "", ICON_NONE);
    visibility.prop(&ptr, "holdout", flags, "", ICON_NONE);
    visibility.prop(&ptr, "indirect_only", flags, "", ICON_NONE);
  }
};

class LayerCollectionTree final : public AbstractTreeView {
 private:
  ID &scene_id_;
  LayerCollection &root_;

  void add_branch(TreeViewOrItem &parent, LayerCollection &collection, const int depth)
  {
    auto &item = parent.add_tree_item<LayerCollectionTreeItem>(scene_id_, collection, depth == 0);
    if (depth < 2) {
      item.uncollapse_by_default();
    }
    for (LayerCollection &child : collection.layer_collections) {
      add_branch(item, child, depth + 1);
    }
  }

 public:
  LayerCollectionTree(ID &scene_id, LayerCollection &root) : scene_id_(scene_id), root_(root) {}

  void build_tree() override
  {
    add_branch(*this, root_, 0);
  }
};

}  // namespace

void template_view_layer_collection_tree(Layout *layout, const bContext *C, PointerRNA *ptr)
{
  if (!*ptr || !RNA_struct_is_a(ptr->type, RNA_ViewLayer) || !ptr->owner_id) {
    return;
  }

  Scene &scene = *reinterpret_cast<Scene *>(ptr->owner_id);
  ViewLayer &layer = *ptr->data_as<ViewLayer>();
  BKE_view_layer_synced_ensure(*CTX_data_main(C), &scene, &layer);
  LayerCollection *root = layer.layer_collections.first();
  if (!root) {
    return;
  }

  const std::string view_id = fmt::format("View Layer Collections {:p}", static_cast<void *>(&layer));
  AbstractTreeView *tree = block_add_view(
      *layout->block(), view_id, std::make_unique<LayerCollectionTree>(scene.id, *root));
  TreeViewBuilder::build_tree_view(*C, *tree, *layout, false);
}

}  // namespace blender::ui
