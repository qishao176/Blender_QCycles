/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "RNA_define.hh"
#include "WM_types.hh"

#include "rna_internal.hh" /* own include */

#ifdef RNA_RUNTIME

#  include "DNA_text_types.h"

#  include "BKE_library.hh"
#  include "BKE_text.h"
#  include "BLT_translation.hh"
#  include "QX_wire.hh"

#  include "WM_api.hh"

namespace blender {

/* A view of the bound Text, not a second program stored in the node. The textbox
 * commits once on confirmation. Leave larger programs to the full Text Editor. */
static int rna_Text_qx_size(const Text &text)
{
  size_t bytes = 0;
  for (const TextLine &line : text.lines) {
    if (line.len < 0 || bytes + size_t(line.len) + 1 > qx_wire::max_program) {
      return -1;
    }
    bytes += size_t(line.len) + 1;
  }
  return bytes ? int(bytes - 1) : 0;
}

static int rna_Text_qx_editable(const PointerRNA *ptr, const char ** /*r_info*/)
{
  const Text &text = *static_cast<const Text *>(ptr->data);
  return ID_IS_EDITABLE(&text.id) && !ID_MISSING(&text.id) && !(text.flags & TXT_ISSCRIPT) &&
                 rna_Text_qx_size(text) >= 0 ?
             PROP_EDITABLE :
             0;
}

static int rna_Text_qx_length(PointerRNA *ptr)
{
  const int length = rna_Text_qx_size(*static_cast<const Text *>(ptr->data));
  return length < 0 ? 0 : length;
}

static void rna_Text_qx_get(PointerRNA *ptr, char *value)
{
  const Text &text = *static_cast<const Text *>(ptr->data);
  if (rna_Text_qx_size(text) >= 0) {
    for (const TextLine &line : text.lines) {
      if (line.prev) {
        *value++ = '\n';
      }
      if (line.len) {
        memcpy(value, line.line, line.len);
        value += line.len;
      }
    }
  }
  *value = '\0';
}

static void rna_Text_qx_set(PointerRNA *ptr, const char *value)
{
  if (!rna_Text_qx_editable(ptr, nullptr)) {
    return;
  }
  /* The wire includes a final LF. Never truncate a pasted program. */
  const size_t length = strlen(value);
  if (length >= qx_wire::max_program) {
    WM_global_report(RPT_ERROR, RPT_("Program exceeds 65535 bytes. Text left unchanged"));
    return;
  }
  /* Do not reset the Text Editor cursor when confirming unchanged code. */
  if (size_t(rna_Text_qx_length(ptr)) == length) {
    std::string current(length, '\0');
    rna_Text_qx_get(ptr, current.data());
    if (current == value) {
      return;
    }
  }
  /* The native bulk replacement format terminates every line, even the last
   * empty one. It clears selections and tags all dependent trees once. */
  std::string lines(value);
  lines.push_back('\n');
  Text *text = static_cast<Text *>(ptr->data);
  txt_from_buf_for_undo(text, lines.c_str(), lines.size());
}

static void rna_Text_clear(Text *text)
{
  BKE_text_clear(text);
  WM_main_add_notifier(NC_TEXT | NA_EDITED, text);
}

static void rna_Text_write(Text *text, const char *str)
{
  BKE_text_write(text, str, strlen(str));
  WM_main_add_notifier(NC_TEXT | NA_EDITED, text);
}

static void rna_Text_from_string(Text *text, const char *str)
{
  BKE_text_clear(text);
  BKE_text_write(text, str, strlen(str));
  WM_main_add_notifier(NC_TEXT | NA_EDITED, text);
}

static void rna_Text_as_string(Text *text, const char **result, int *r_result_len)
{
  size_t result_len;
  *result = txt_to_buf(text, &result_len);
  *r_result_len = result_len;
}

static void rna_Text_select_set(Text *text, int startl, int startc, int endl, int endc)
{
  txt_sel_set(text, startl, startc, endl, endc);
  WM_main_add_notifier(NC_TEXT | NA_EDITED, text);
}

static void rna_Text_cursor_set(Text *text, int line, int ch, bool select)
{
  txt_move_to(text, line, ch, select);
  WM_main_add_notifier(NC_TEXT | NA_EDITED, text);
}

}  // namespace blender

#else

namespace blender {

void RNA_api_text(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  PropertyRNA *prop = RNA_def_property(srna, "qx_source", PROP_STRING, PROP_NONE);
  RNA_def_property_string_funcs(prop, "rna_Text_qx_get", "rna_Text_qx_length", "rna_Text_qx_set");
  RNA_def_property_editable_func(prop, "rna_Text_qx_editable");
  RNA_def_property_flag(prop, PROP_HIDDEN | PROP_SKIP_SAVE);
  RNA_def_property_clear_flag(prop, PROP_ANIMATABLE);
  RNA_def_property_ui_text(prop,
                           "Node Source",
                           "Shift+Enter inserts a line, Enter confirms and Esc cancels. "
                           "All nodes sharing this Text use the same code");
  RNA_def_property_update(prop, NC_TEXT | NA_EDITED, nullptr);

  func = RNA_def_function(srna, "clear", "rna_Text_clear");
  RNA_def_function_ui_description(func, "clear the text block");

  func = RNA_def_function(srna, "write", "rna_Text_write");
  RNA_def_function_ui_description(
      func, "write text at the cursor location and advance to the end of the text block");
  parm = RNA_def_string(func, "text", "Text", 0, "", "New text for this data-block");
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = RNA_def_function(srna, "from_string", "rna_Text_from_string");
  RNA_def_function_ui_description(func, "Replace text with this string.");
  parm = RNA_def_string(func, "text", "Text", 0, "", "");
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = RNA_def_function(srna, "as_string", "rna_Text_as_string");
  RNA_def_function_ui_description(func, "Return the text as a string");
  parm = RNA_def_string(func, "text", "Text", 0, "", "");
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);

  func = RNA_def_function(
      srna, "is_syntax_highlight_supported", "ED_text_is_syntax_highlight_supported");
  RNA_def_function_return(func,
                          RNA_def_boolean(func, "is_syntax_highlight_supported", false, "", ""));
  RNA_def_function_ui_description(func,
                                  "Returns True if the editor supports syntax highlighting "
                                  "for the current text data-block");

  func = RNA_def_function(srna, "select_set", "rna_Text_select_set");
  RNA_def_function_ui_description(func, "Set selection range by line and character index");
  parm = RNA_def_int(func, "line_start", 0, INT_MIN, INT_MAX, "Start Line", "", INT_MIN, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_int(
      func, "char_start", 0, INT_MIN, INT_MAX, "Start Character", "", INT_MIN, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_int(func, "line_end", 0, INT_MIN, INT_MAX, "End Line", "", INT_MIN, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_int(func, "char_end", 0, INT_MIN, INT_MAX, "End Character", "", INT_MIN, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = RNA_def_function(srna, "cursor_set", "rna_Text_cursor_set");
  RNA_def_function_ui_description(func, "Set cursor by line and (optionally) character index");
  parm = RNA_def_int(func, "line", 0, 0, INT_MAX, "Line", "", 0, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_int(func, "character", 0, 0, INT_MAX, "Character", "", 0, INT_MAX);
  RNA_def_boolean(func, "select", false, "", "Select when moving the cursor");
}

}  // namespace blender

#endif
