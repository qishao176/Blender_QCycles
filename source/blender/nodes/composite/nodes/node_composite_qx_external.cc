/* SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cmath>
#include <cstring>
#include <map>

#include "BLI_fileops.hh"
#include "BLI_implicit_sharing.hh"
#include "BLI_implicit_sharing_ptr.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_math_half.hh"
#include "BLI_memory_utils.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "BKE_anim_data.hh"
#include "BKE_curve.hh"
#include "BKE_global.hh"
#include "BKE_image.hh"
#include "BKE_node_runtime.hh"
#include "BKE_node_tree_zones.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BLT_translation.hh"
#include "COM_node_operation.hh"
#include "COM_node_tree_evaluator.hh"
#include "COM_scheduler.hh"
#include "COM_utilities.hh"
#include "DNA_anim_types.h"
#include "DNA_image_types.h"
#include "DNA_key_types.h"
#include "GPU_capabilities.hh"
#include "GPU_state.hh"
#include "GPU_texture.hh"
#include "NOD_qx.hh"
#include "NOD_menu_value.hh"
#include "QX_wire.hh"
#include "UI_interface.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "node_composite_util.hh"

namespace blender::nodes::node_composite_qx_external_cc {
using namespace blender::compositor;
using compositor::Color;

static void declare(NodeDeclarationBuilder &b)
{
  if (qx::declare_schema(b, b.node_or_null(), true)) {
    return;
  }
  b.use_custom_socket_order();
  b.allow_any_socket_order();
  b.add_default_layout();
  b.add_input<decl::Color>("Image"_ustr)
      .default_value({1.0f, 1.0f, 1.0f, 1.0f})
      .compositor_realization_mode(CompositorInputRealizationMode::None)
      .structure_type(StructureType::Dynamic);
  b.add_output<decl::Color>("Image"_ustr)
      .structure_type(StructureType::Dynamic)
      .align_with_previous();
  /* Only Image can feed the output when muted, even if only a guide is linked. */
  b.add_input<decl::Float>("Factor"_ustr).default_value(1.0f).no_muted_links();
  b.add_input<decl::Float>("X"_ustr)
      .subtype(PROP_PIXEL)
      .min(-10000.0f)
      .max(10000.0f)
      .no_muted_links();
  b.add_input<decl::Float>("Y"_ustr)
      .subtype(PROP_PIXEL)
      .min(-10000.0f)
      .max(10000.0f)
      .no_muted_links();
  b.add_input<decl::Color>("Overlay"_ustr)
      .default_value({0.0f, 0.0f, 0.0f, 0.0f})
      .structure_type(StructureType::Dynamic)
      .no_muted_links();
  b.add_input<decl::Float>("Mask"_ustr)
      .default_value(1.0f)
      .structure_type(StructureType::Dynamic)
      .no_muted_links();
  b.add_input<decl::Float>("Value"_ustr)
      .default_value(1.0f)
      .structure_type(StructureType::Dynamic)
      .no_muted_links();
  b.add_input<decl::Vector>("Vector"_ustr).structure_type(StructureType::Dynamic).no_muted_links();
  b.add_input<decl::Float>("Depth"_ustr).structure_type(StructureType::Dynamic).no_muted_links();
}

static void update(bNodeTree *tree, bNode *node)
{
  if (node->custom2 & 1) {
    return;
  }
  /* Persist the socket shape even when opening a file without its extension. */
  for (const auto name : {"Overlay"_ustr, "Mask"_ustr, "Value"_ustr, "Vector"_ustr, "Depth"_ustr})
  {
    if (auto *socket = bke::node_find_socket(*node, SOCK_IN, name)) {
      bke::node_set_socket_availability(*tree, *socket, node->custom1 == 2);
    }
  }
  for (const auto name : {"X"_ustr, "Y"_ustr}) {
    if (auto *socket = bke::node_find_socket(*node, SOCK_IN, name)) {
      bke::node_set_socket_availability(*tree, *socket, node->custom1 == 1);
    }
  }
}

static qx::Module module(const bNode &node, const qx::Effect **descriptor = nullptr)
{
  bool program = false;
  const qx::Effect *effect = nullptr;
  auto package = qx::lookup(
      qx::binding(node, "qx_package"), qx::binding(node, "qx_effect"), program, true, &effect);
  if (!package || !qx::matches(node, *effect) ||
      node.custom1 != (effect->layers ? 2 : int(effect->translate)))
  {
    return nullptr;
  }
  if (descriptor) {
    *descriptor = effect;
  }
  return package;
}

static void draw(ui::Layout &layout, bContext *C, PointerRNA *ptr)
{
  const bNode &node = *static_cast<const bNode *>(ptr->data);
  const qx::Effect *effect = nullptr;
  const auto package = module(node, &effect);
  if (package ? effect->curve_2d : qx::binding(node, "qx_schema").starts_with("1B\n")) {
    ui::Layout &row = layout.row(true);
    template_id(&row, C, ptr, "curve", nullptr, nullptr, nullptr);
    if (package) {
      if (!effect->curve_splines || qx::bezier_2d(node.id)) {
        row.prop(ptr, "show_curve_gizmo", ui::ITEM_R_TOGGLE, "", ICON_GIZMO);
      }
      layout.op("node.new_bezier_path", IFACE_("New"), ICON_ADD);
    }
  }
  if (!package) {
    layout.label(IFACE_("Missing extension"), ICON_ERROR);
  }
}

/* A private, non-pooled candidate keeps failed allocations out of the Result and pool.
 * The GPU API returns void for both transfers. Do not publish on an incomplete round trip. */
using TextureOwner = std::unique_ptr<gpu::Texture, decltype(&GPU_texture_free)>;

struct SharedImage final : ImplicitSharingMixin {
  TextureOwner texture{nullptr, GPU_texture_free};
  std::unique_ptr<float[]> pixels;

  void delete_data_only() override
  {
    texture.reset();
    pixels.reset();
  }
  void delete_self() override
  {
    delete this;
  }
};

static bool test_failure(const int stage)
{
#ifdef WITH_QX_GPU_FAULT_TESTS
  return G.background && G.debug_value == stage;
#else
  UNUSED_VARS(stage);
  return false;
#endif
}

static const char *read_image(gpu::Texture *texture,
                              const int2 size,
                              const uint32_t channels,
                              std::unique_ptr<float[]> &scratch)
{
  /* Float3 is padded to RGBA in native GPU Results, but externally shared
   * textures may be RGB. Reserve an RGBA-sized buffer for upload verification. */
  if (!texture || GPU_texture_dimensions(texture) != 2 || GPU_texture_is_array(texture) ||
      GPU_texture_is_cube(texture) || GPU_texture_width(texture) != size.x ||
      GPU_texture_height(texture) != size.y ||
      !(GPU_texture_usage(texture) & GPU_TEXTURE_USAGE_HOST_READ))
  {
    return "HOST_GPU_INPUT_LAYOUT";
  }
  using Format = gpu::TextureFormat;
  const Format format = GPU_texture_format(texture);
  const bool scalar = ELEM(format, Format::SFLOAT_32, Format::SFLOAT_16);
  const bool rgb = ELEM(format, Format::SFLOAT_32_32_32, Format::SFLOAT_16_16_16);
  const bool rgba = ELEM(format, Format::SFLOAT_32_32_32_32, Format::SFLOAT_16_16_16_16);
  const size_t pixels = size_t(size.x) * size.y;
  const size_t count = pixels * (scalar ? 1 : 4);
  if (!(channels == 1 ? scalar :
        channels == 3 ? (rgb || rgba) :
                        rgba) ||
      GPU_texture_read_size_get(texture, GPU_DATA_FLOAT, 0) !=
          (rgb ? pixels * 3 : count) * sizeof(float))
  {
    return "HOST_GPU_INPUT_LAYOUT";
  }
  if (!test_failure(2701)) {
    scratch.reset(new (std::nothrow) float[count]);
  }
  if (!scratch) {
    return "HOST_GPU_READBACK_CPU_OOM";
  }
  memset(scratch.get(), 0xff, count * sizeof(float));
  GPU_memory_barrier(GPU_BARRIER_TEXTURE_UPDATE);
  if (!test_failure(2702)) {
    GPU_texture_read(texture, GPU_DATA_FLOAT, 0, scratch.get());
  }
  if (channels == 3 && rgba) {
    for (size_t i = 1; i < pixels; i++) {
      memmove(scratch.get() + 3 * i, scratch.get() + 4 * i, 3 * sizeof(float));
    }
  }
  for (size_t i = 0; i < pixels * channels; i++) {
    if (!std::isfinite(scratch[i])) {
      return "HOST_GPU_READBACK_INVALID";
    }
  }
  return nullptr;
}

static const char *upload_image(const gpu::TextureFormat format,
                                const int2 size,
                                const size_t count,
                                const float *pixels,
                                float *scratch,
                                TextureOwner &texture)
{
  if (!test_failure(2703) && GPU_is_safe_texture_size(size.x, size.y)) {
    texture.reset(GPU_texture_create_2d(
        __func__, size.x, size.y, 1, format, GPU_TEXTURE_USAGE_GENERAL, nullptr));
  }
  if (!texture || GPU_texture_width(texture.get()) != size.x ||
      GPU_texture_height(texture.get()) != size.y || GPU_texture_format(texture.get()) != format)
  {
    return "HOST_GPU_OUTPUT_ALLOCATION_FAILED";
  }
  const bool half = ELEM(
      format, gpu::TextureFormat::SFLOAT_16_16_16_16, gpu::TextureFormat::SFLOAT_16);
  const eGPUDataFormat transfer = half ? GPU_DATA_HALF_FLOAT : GPU_DATA_FLOAT;
  const size_t bytes = count * (half ? sizeof(uint16_t) : sizeof(float));
  if ((!half &&
       !ELEM(format, gpu::TextureFormat::SFLOAT_32_32_32_32, gpu::TextureFormat::SFLOAT_32)) ||
      GPU_texture_read_size_get(texture.get(), transfer, 0) != bytes)
  {
    return "HOST_GPU_OUTPUT_LAYOUT";
  }
  std::unique_ptr<uint16_t[]> converted;
  const void *data = pixels;
  if (half) {
    converted.reset(new (std::nothrow) uint16_t[count]);
    if (!converted) {
      return "HOST_GPU_UPLOAD_CPU_OOM";
    }
    math::float_to_half_make_finite_array(pixels, converted.get(), count);
    data = converted.get();
  }
  const void *upload = data;
  if (test_failure(2704)) {
    /* Deliberately upload a different finite pixel, without modifying the candidate. */
    memcpy(scratch, data, bytes);
    reinterpret_cast<unsigned char *>(scratch)[1] ^= 0x80;
    upload = scratch;
  }
  GPU_texture_update(texture.get(), transfer, upload);
  GPU_memory_barrier(GPU_BARRIER_TEXTURE_UPDATE);
  /* Reuse input staging. An unread channel is NaN and cannot match finite output. */
  memset(scratch, 0xff, bytes);
  if (!test_failure(2705)) {
    GPU_texture_read(texture.get(), transfer, 0, scratch);
  }
  return memcmp(scratch, data, bytes) == 0 ? nullptr : "HOST_GPU_UPLOAD_VERIFY_FAILED";
}

/* Sample only an explicit socket closure. Keep the caller's scene, view, device and
 * cancellation state, but never change scene time, publish previews or run a second output.
 * A sample has no access to current render passes or the outer group's mapped inputs. */
class SequenceContext final : public Context {
  Context &parent_;

 public:
  RenderData settings;

  SequenceContext(Context &parent, StaticCacheManager &cache)
      : Context(cache, parent.compute_context_cache()),
        parent_(parent),
        settings(dna::shallow_copy(parent.get_render_data()))
  {
  }

  const Main &get_main() const override
  {
    return parent_.get_main();
  }
  const Scene &get_scene() const override
  {
    return parent_.get_scene();
  }
  const RenderData &get_render_data() const override
  {
    return settings;
  }
  Domain get_compositing_domain() const override
  {
    return parent_.get_compositing_domain();
  }
  void write_viewer(Result & /*viewer*/) override
  {
    fail_evaluation();
  }
  bool use_gpu() const override
  {
    return parent_.use_gpu();
  }
  SideEffectOutputTypes needed_side_effect_output_types() const override
  {
    return SideEffectOutputTypes::None;
  }
  const ComputeContext *viewer_compute_context() const override
  {
    return nullptr;
  }
  ResultPrecision get_precision() const override
  {
    return parent_.get_precision();
  }
  StringRef get_view_name() const override
  {
    return parent_.get_view_name();
  }
  bool is_viewport() const override
  {
    return parent_.is_viewport();
  }
  RenderContext *render_context() const override
  {
    return parent_.render_context();
  }
  bool is_canceled() const override
  {
    return Context::is_canceled() || parent_.is_canceled();
  }
};

/* Retain CPU snapshots only for this invocation. Never reuse a processed image across
 * edits, dependency graph updates, views or retries. */
struct SequenceSamples {
  StaticCacheManager cache;
  SequenceContext context;
  std::map<std::pair<const bNodeSocket *, int>, Result> images;
  std::map<std::string, const Result *> ports;

  explicit SequenceSamples(Context &parent) : context(parent, cache) {}
  ~SequenceSamples()
  {
    for (auto &entry : images) {
      entry.second.release();
    }
    cache.free();
  }
};

/* Sequence ImageUser normally holds or cycles beyond the selected range. A time request
 * instead requires a real file in the range, even when an older decoded frame is cached. */
static const char *validate_image(Context &context, const bNode &node, const Schedule &schedule)
{
  auto *image = reinterpret_cast<Image *>(node.id);
  const auto *user = static_cast<const ImageUser *>(node.storage);
  if (!image || !user || image->source != IMA_SRC_SEQUENCE) {
    return "SEQUENCE_REQUIRED";
  }
  if (BKE_image_is_multiview(image) || BKE_image_is_multilayer(image)) {
    return "SEQUENCE_UNSUPPORTED_VIEW_OR_LAYER";
  }
  ushort digits;
  BLI_path_sequence_decode(image->filepath, nullptr, 0, nullptr, 0, &digits);
  if (!digits) {
    return "SEQUENCE_REQUIRED";
  }
  const int frame = context.get_frame_number();
  const int64_t index = int64_t(frame) - user->sfra + 1;
  if (index < 1 || index > user->frames || index + user->offset > INT_MAX ||
      index + user->offset <= INT_MIN)
  {
    return "SEQUENCE_OUT_OF_RANGE";
  }
  ImageUser current = *user;
  BKE_image_user_frame_calc(image, &current, frame);
  if (current.framenr != index + user->offset) {
    return "SEQUENCE_OUT_OF_RANGE";
  }
  char filepath[FILE_MAX];
  BKE_image_user_file_path_ex(&context.get_main(), &current, image, filepath, true, true);
  if (!BLI_is_file(filepath)) {
    return "SEQUENCE_MISSING_FRAME";
  }
  /* A missing or undecodable buffer normally becomes a single invalid color, which would
   * otherwise be indistinguishable from a successful upstream operation. */
  for (const bNodeSocket *output : node.output_sockets()) {
    if (is_socket_available(output) && compute_output_reference_count(*output, schedule) &&
        !context.cache_manager().cached_images.get(context, *image, *user, output->identifier)
             .is_allocated())
    {
      return "SEQUENCE_MISSING_FRAME";
    }
  }
  return nullptr;
}

static const char *validate_sequence(Context &context, const Schedule &schedule)
{
  if (schedule.nodes.is_empty()) {
    return "SEQUENCE_REQUIRED";
  }
  bool has_image = false;
  for (const bNode *node : schedule.nodes) {
    if (context.is_canceled()) {
      return "CANCELLED";
    }
    if (node->is_type("CompositorNodeImage"_ustr)) {
      if (const char *error = validate_image(context, *node, schedule)) {
        return error;
      }
      has_image = true;
    }
    else if (node->id || node->is_group() || node->is_group_input() ||
             node->is_group_output() || node->is_type("CompositorNodeRLayers"_ustr) ||
             node->is_type("CompositorNodeOutputFile"_ustr) ||
             schedule.node_group.zones()->get_zone_by_node(node->identifier))
    {
      return "SEQUENCE_UNSUPPORTED_DEPENDENCY";
    }
    if (node->is_type("CompositorNodeQXExternal"_ustr)) {
      const qx::Effect *effect = nullptr;
      const auto package = module(*node, &effect);
      if (!package || std::ranges::any_of(effect->ports, [](const qx::Port &port) {
            return !port.sample_from.empty();
          }))
      {
        return "SEQUENCE_NESTED_REQUEST";
      }
    }
  }
  if (!has_image) {
    return "SEQUENCE_REQUIRED";
  }
  /* Socket defaults on the evaluated tree are already evaluated at the current dependency
   * graph time. Never substitute those for animated values at another time. */
  bool animated = false;
  BKE_fcurves_id_cb(const_cast<ID *>(&schedule.node_group.id), [&](ID *, FCurve *curve) {
    if (animated || curve->rna_path().is_empty()) {
      return;
    }
    for (const bNode *node : schedule.nodes) {
      if (curve->rna_path().startswith("nodes[\"" + BLI_str_escape(node->name) + "\"]")) {
        animated = true;
        break;
      }
    }
  });
  return animated ? "SEQUENCE_ANIMATED_DEPENDENCY" : nullptr;
}

class ExternalOperation : public NodeOperation {
  static constexpr const char *plane_names[qx_wire::layer_count] = {
      "Image", "Overlay", "Mask", "Value", "Vector", "Depth"};
  const char *preflight_error_ = nullptr;
  mutable qx::Reservation lease_;
  std::unique_ptr<SequenceSamples> samples_;

  const Result &schema_input(const qx::Port &port) const
  {
    if (port.sample_from.empty()) {
      return get_input(port.id);
    }
    /* Reserve from the source extent before sampling. Re-check using exact sampled
     * domains before staging, since dimensions may vary within one sequence. */
    if (samples_ && samples_->ports.contains(port.id)) {
      return *samples_->ports.at(port.id);
    }
    return get_input(port.sample_from);
  }

  const char *sample_input(const qx::Port &port,
                           const qx::Effect &effect,
                           const qx::Module &package)
  {
    const bNodeSocket *socket = node().input_by_identifier(UString(port.sample_from));
    const bNodeSocket *output = socket ? get_output_linked_to_input(*socket) : nullptr;
    if (!output || output->type != SOCK_RGBA) {
      return "SEQUENCE_REQUIRED";
    }
    const RenderData &render = context().get_render_data();
    double time = double(render.cfra) + render.subframe + port.offset;
    if (!port.offset_port.empty()) {
      const Result &offset = get_input(port.offset_port);
      if (!offset.is_single_value() || !ELEM(offset.type(), ResultType::Float, ResultType::Int)) {
        return "SEQUENCE_BAD_OFFSET";
      }
      time += offset.type() == ResultType::Float ? double(offset.get_single_value<float>()) :
                                                  double(offset.get_single_value<int>());
    }
    if (!std::isfinite(time) || time < MINAFRAME || time > MAXFRAME) {
      return "SEQUENCE_OUT_OF_RANGE";
    }
    if (time != std::trunc(time) || render.subframe != 0.0f) {
      return "SEQUENCE_SUBFRAME_UNAVAILABLE";
    }
    if (!samples_) {
      samples_ = std::make_unique<SequenceSamples>(context());
    }
    auto &images = samples_->images;
    const auto key = std::make_pair(output, int(time));
    if (!images.contains(key)) {
      SequenceContext &sample = samples_->context;
      sample.settings.cfra = int(time);
      const Schedule schedule = compute_schedule(
          sample, node().owner_tree(), get_compute_context(),
          [](const bNodeSocket &) -> Result * { return nullptr; }, nullptr, output);
      const bool current = int(time) == render.cfra;
      if (const char *error = validate_sequence(current ? context() : sample, schedule)) {
        return error;
      }
      /* The visible input is also sent to the worker. Validate its current frame even for
       * offset-only nodes, so a held or invalid source never enters a request. */
      if (!current) {
        for (const bNode *source : schedule.nodes) {
          if (source->is_type("CompositorNodeImage"_ustr)) {
            if (const char *error = validate_image(context(), *source, schedule)) {
              return error;
            }
          }
        }
      }
      /* The private image cache must not pin one GPU texture per source per time.
       * Reset only this sample's cache after staging, never the parent compositor cache. */
      BLI_SCOPED_DEFER([&]() {
        samples_->cache.cached_images.reset();
        samples_->cache.cached_images.reset();
      });
      NodeTreeEvaluator evaluator(sample, schedule, *this, get_compute_context());
      if (!current) {
        evaluator.evaluate();
        if (sample.is_canceled()) {
          return "SEQUENCE_EVALUATION_FAILED";
        }
      }
      Result &result = current ? get_input(port.sample_from) :
                                 evaluator.get_result_from_output_socket(*output);
      BLI_SCOPED_DEFER([&]() {
        if (!current) {
          result.release();
        }
      });
      if (!result.is_allocated() || result.is_single_value() || result.type() != ResultType::Color) {
        return "SEQUENCE_UNAVAILABLE_RESULT";
      }
      samples_->ports.emplace(port.id, &result);
      qx::Plan exact(effect);
      if (const char *error = plan_schema(effect, package, exact, int2(1), false)) {
        return error;
      }
      auto &stored = images.try_emplace(key, sample, ResultType::Color, result.precision())
                         .first->second;
      if (sample.use_gpu()) {
        auto *owner = new (std::nothrow) SharedImage();
        if (!owner) {
          return "HOST_CPU_OWNER_OOM";
        }
        ImplicitSharingPtr<> lifetime(owner);
        if (const char *error = read_image(
                result.gpu_texture(), result.domain().data_size, 4, owner->pixels))
        {
          return error;
        }
        stored.share_data(owner->pixels.get(), result.domain().data_size, std::move(lifetime));
        stored.domain() = result.domain();
      }
      else {
        stored.share_data(result);
      }
    }
    samples_->ports.insert_or_assign(port.id, &images.at(key));
    return nullptr;
  }

  const char *check_size(const qx::Module &package,
                         const int2 size,
                         const qx::Layers *layers) const
  {
    if (size.x <= 0 || size.y <= 0 || !qx::fits_image(package, size.x, size.y, layers, &lease_)) {
      return "BUDGET_EXCEEDED";
    }
    const int max_size = context().use_gpu() ? 8192 : 32768;
    if (size.x > max_size || size.y > max_size) {
      return "Image exceeds compositor allocation limits";
    }
    return nullptr;
  }

  void mark_external()
  {
    context().has_external_image = true;
  }

  const char *plan_schema(const qx::Effect &effect,
                          const qx::Module &package,
                          qx::Plan &plan,
                          const int2 size,
                          const bool single)
  {
    const int limit = context().use_gpu() ? 8192 : 32768;
    if (size.x <= 0 || size.y <= 0 || size.x > limit || size.y > limit) {
      return "Image exceeds compositor allocation limits";
    }
    if (plan.variable == qx_wire::CanvasRGBA) {
      /* One ImageDomain per input, including constants. Do not realize all
       * clips into a common canvas. Output allocation waits for the reply. */
      plan.planes.back() = {"$domains",
                            qx_wire::ImageInfo,
                            qx_wire::ImagePlane,
                            1,
                            sizeof(qx_wire::ImageDomain),
                            0,
                            0};
      uint64_t sample_bytes = 0;
      for (const qx::Port &p : effect.ports) {
        if (p.output) {
          break;
        }
        const Result &input = schema_input(p);
        const bool constant = input.is_single_value();
        const int2 extent = constant ? int2(1) : input.domain().data_size;
        if ((!constant && !p.varying) || extent.x <= 0 || extent.y <= 0 || extent.x > limit ||
            extent.y > limit ||
            !plan.add(constant ? qx_wire::Single : qx_wire::ImagePlane,
                      uint64_t(extent.x) * extent.y,
                      true))
        {
          return "BAD_INPUT_DOMAIN";
        }
        if (!p.sample_from.empty()) {
          /* Budget held snapshots separately from the mapped input and staging. */
          sample_bytes += uint64_t(extent.x) * extent.y * sizeof(Color);
        }
      }
      if (!plan.add(qx_wire::ImagePlane, effect.ports.size() - 1, true) ||
          !plan.reserve(package, lease_, context().use_gpu(), sample_bytes))
      {
        return "BUDGET_EXCEEDED";
      }
      return nullptr;
    }
    for (const qx::Port &p : effect.ports) {
      const bool image = p.output ? (p.varying && !single) : !schema_input(p).is_single_value();
      if (image && !p.varying) {
        return "EXPECTED_SINGLE";
      }
      if (!plan.add(image ? qx_wire::ImagePlane : qx_wire::Single,
                    image ? uint64_t(size.x) * size.y : 1,
                    !p.output || get_result(p.id).should_compute()))
      {
        return "BAD_INPUT_LAYOUT";
      }
    }
    uint64_t scratch_bytes = 0;
    if (effect.curve_2d) {
      int splines;
      const int points = qx::bezier_point_count(node().id, effect.curve_splines, splines);
      if (!points) {
        return effect.curve_splines ?
                   "Select a 2D Bezier Curve with at least two points per spline" :
                   "Select a 2D Curve with one Bezier spline and at least two points";
      }
      const Curve &cu = *id_cast<const Curve *>(node().id);
      const uint32_t shape = effect.curve_splines ? uint32_t(qx_wire::BezierSplines) :
                             (cu.nurb.first()->flagu & CU_NURB_CYCLIC) ? qx_wire::BezierCyclic :
                                                                         qx_wire::BezierOpen;
      if (!plan.add(shape, 3 * uint64_t(points), true) ||
          (effect.curve_splines && (!plan.add(qx_wire::SplineSizes, splines, true) ||
                                    !plan.add(qx_wire::BezierRadii, points, true))))
      {
        return "BAD_CURVE_LAYOUT";
      }
      if (cu.key) {
        scratch_bytes = uint64_t(points) * (KEYELEM_FLOAT_LEN_BEZTRIPLE - 9) * sizeof(float);
      }
    }
    return plan.reserve(package, lease_, context().use_gpu(), scratch_bytes) ? nullptr :
                                                                               "BUDGET_EXCEEDED";
  }

  std::string execute_schema(const qx::Module &package, const qx::Effect &effect)
  {
    const auto &ports = effect.ports;
    const bool canvas = ports.back().component == qx_wire::CanvasRGBA;
    const Domain *domain = nullptr;
    for (const qx::Port &p : ports) {
      if (p.output) {
        continue;
      }
      if (!p.sample_from.empty()) {
        if (const char *error = sample_input(p, effect, package)) {
          return std::string(error) + " (" + p.id + ")";
        }
      }
      const Result &input = schema_input(p);
      const ResultType expected = p.type == qx_wire::Int32     ? ResultType::Int :
                                  p.type == qx_wire::Boolean   ? ResultType::Bool :
                                  p.type == qx_wire::Utf8      ? ResultType::String :
                                  p.type == qx_wire::MenuIndex ? ResultType::Menu :
                                  p.type == 4                  ? ResultType::Color :
                                  p.type == 3                  ? ResultType::Float3 :
                                                                 ResultType::Float;
      if (input.type() != expected) {
        return "BAD_INPUT_TYPE";
      }
      if (input.is_single_value()) {
        continue;
      }
      if (!canvas && domain && !Domain::is_equal(*domain, input.domain())) {
        return "BAD_INPUT_DOMAIN";
      }
      if (!domain)
        domain = &input.domain();
    }
    int2 size = domain ? domain->data_size : int2(1);
    if (canvas && !domain) {
      BKE_render_resolution(&context().get_render_data(), false, &size.x, &size.y);
    }
    Domain target(size);
    const auto data_origin = [](const Domain &d) {
      return d.transformation.location() + float2(d.data_offset) - float2(d.display_size) * 0.5f;
    };
    std::vector<qx_wire::ImageDomain> domains;
    if (canvas) {
      domains.resize(ports.size() - 1);
      if (domain)
        target = *domain;
    }
    qx::Plan plan(effect);
    if (auto reason = plan_schema(effect, package, plan, size, !domain)) {
      return reason;
    }
    qx::Batch batch{};
    const RenderData &timing = context().get_render_data();
    batch.capture_frame = double(timing.cfra) + timing.subframe;
    batch.protected_output = context().render_context() != nullptr;
    batch.is_canceled = [this]() { return context().is_canceled(); };
    batch.effect = effect.id;
    batch.plan = &plan;
    batch.width = size.x;
    batch.height = size.y;
    batch.count = uint64_t(size.x) * size.y;
    batch.single_color = !canvas && !domain;
    batch.compute = effect.compute;
    batch.gpu_staging = context().use_gpu() && (canvas || domain);
    std::vector<std::unique_ptr<float[]>> readbacks(ports.size());
    for (size_t i = 0; i < ports.size(); i++) {
      const auto &p = ports[i];
      if (p.output) {
        continue;
      }
      const Result &input = schema_input(p);
      const int2 extent = input.is_single_value() ? int2(1) : input.domain().data_size;
      if (canvas && !input.is_single_value()) {
        const auto &matrix = input.domain().transformation;
        if (matrix[0] != float3(1, 0, 0) || matrix[1] != float3(0, 1, 0)) {
          return "REALIZE_ROTATION_OR_SCALE_BEFORE_INPUT";
        }
        const float2 delta = data_origin(input.domain()) - data_origin(target);
        if (!std::isfinite(delta.x) || !std::isfinite(delta.y) || std::abs(delta.x) > 16777216 ||
            std::abs(delta.y) > 16777216 || delta.x != std::round(delta.x) ||
            delta.y != std::round(delta.y))
        {
          return "EXPECTED_INTEGER_PIXEL_ORIGIN";
        }
        domains[i] = {uint32_t(extent.x), uint32_t(extent.y), int(delta.x), int(delta.y)};
      }
      if (input.is_single_value() && (p.type == qx_wire::Int32 || p.type == qx_wire::Boolean ||
                                      p.type == qx_wire::MenuIndex || p.type == qx_wire::Utf8))
      {
        auto &value = readbacks[i];
        value.reset(new (std::nothrow) float[plan.planes[i].stride / 4]);
        if (!value)
          return "HOST_CPU_OOM";
        if (p.type == qx_wire::Utf8) {
          if (!qx::Port::copy_text(value.get(), input.get_single_value<std::string>())) {
            return "INVALID_TEXT";
          }
        }
        else {
          const int raw = p.type == qx_wire::Int32   ? input.get_single_value<int>() :
                          p.type == qx_wire::Boolean ? int(input.get_single_value<bool>()) :
                                                       input.get_single_value<MenuValue>().value;
          if (p.type == qx_wire::MenuIndex && !p.valid_menu(raw))
            return "INVALID_MENU";
          memcpy(value.get(), &raw, 4);
        }
        plan.inputs[i] = value.get();
      }
      else if (input.is_single_value()) {
        plan.inputs[i] = p.type == 4 ?
                             reinterpret_cast<const float *>(&input.get_single_value<Color>()) :
                         p.type == 3 ?
                             reinterpret_cast<const float *>(&input.get_single_value<float3>()) :
                             &input.get_single_value<float>();
      }
      else if (context().use_gpu() && p.sample_from.empty()) {
        if (auto error = read_image(input.gpu_texture(), extent, p.type, readbacks[i])) {
          return error;
        }
        plan.inputs[i] = readbacks[i].get();
      }
      else {
        if (uint64_t(input.cpu_data().size()) != plan.planes[i].count) {
          return "BAD_INPUT_LAYOUT";
        }
        plan.inputs[i] = static_cast<const float *>(input.cpu_data().data());
      }
    }
    std::unique_ptr<float[]> curve, sizes, radii;
    if (effect.curve_2d) {
      int splines;
      const int points = qx::bezier_point_count(node().id, effect.curve_splines, splines);
      if (!points || plan.planes[ports.size()].count != 3 * uint64_t(points) ||
          (effect.curve_splines && (plan.planes[ports.size() + 1].count != uint64_t(splines) ||
                                    plan.planes.back().count != uint64_t(points))))
      {
        return "BAD_CURVE_LAYOUT";
      }
      if (effect.curve_splines) {
        sizes.reset(new (std::nothrow) float[splines]);
        radii.reset(new (std::nothrow) float[points]);
        if (!sizes || !radii) {
          return "HOST_CPU_CURVE_OOM";
        }
        plan.inputs[ports.size() + 1] = sizes.get();
        plan.inputs[ports.size() + 2] = radii.get();
      }
      if (const char *error = qx::bezier_shape_keys(*node().id, points, curve, radii.get())) {
        return error;
      }
      const bool keyed = bool(curve);
      if (!keyed) {
        curve.reset(new (std::nothrow) float[9 * size_t(points)]);
      }
      if (!curve) {
        return "HOST_CPU_CURVE_OOM";
      }
      int offset = 0, index = 0;
      for (const Nurb &nu : id_cast<const Curve *>(node().id)->nurb) {
        if (sizes) {
          sizes[index++] = float((nu.flagu & CU_NURB_CYCLIC) ? -nu.pntsu : nu.pntsu);
        }
        if (!keyed) {
          for (const int i : IndexRange(nu.pntsu)) {
            if (radii) {
              radii[offset] = nu.bezt[i].radius;
            }
            memcpy(&curve[9 * size_t(offset++)], nu.bezt[i].vec, 9 * sizeof(float));
          }
        }
      }
      if (radii) {
        for (const int i : IndexRange(points)) {
          if (!std::isfinite(radii[i])) {
            return "Non-finite Bezier radius";
          }
        }
      }
      plan.inputs[ports.size()] = curve.get();
    }
    if (canvas) {
      plan.inputs.back() = reinterpret_cast<const float *>(domains.data());
    }
    qx::Candidate result;
    if (auto error = qx::run(package, batch, lease_, result); !error.empty()) {
      return error;
    }
    if (!result.warning.empty()) {
      add_warning(NodeWarningType::Warning, result.warning);
    }
    readbacks.clear();
    if (canvas) {
      const auto &s = result.shape;
      const int2 extent(s.points, s.edges);
      const float2 origin = data_origin(target);
      target = Domain(extent);
      /* Integer data origins already include odd/even center alignment. */
      target.realization_options.interpolation = Interpolation::Nearest;
      target.transformation.location() = origin + float2(int32_t(s.faces), int32_t(s.corners)) +
                                         float2(extent) * 0.5f;
      size = extent;
      domain = &target;
      batch.count = uint64_t(size.x) * size.y;
      plan.planes.back() = {{}, qx_wire::RGBA, qx_wire::ImagePlane, 2, 16, 0, batch.count};
    }
    if (!qx::current(package, result.epoch) || context().is_canceled()) {
      return "CANCELLED";
    }
    /* Prepare all owners before publishing any socket. CPU outputs share the
     * validated snapshot. GPU outputs own distinct textures and reuse one scratch. */
    std::vector<ImplicitSharingPtr<>> owners(ports.size());
    std::vector<gpu::Texture *> textures(ports.size());
    std::unique_ptr<float[]> scratch;
    float *base = result.data.get();
    ImplicitSharingPtr<> shared;
    for (size_t i = 0; i < ports.size(); i++) {
      const auto &p = ports[i];
      if (plan.planes[i].access != 2 || plan.planes[i].shape == qx_wire::Single) {
        continue;
      }
      if (!context().use_gpu() && shared) {
        owners[i] = shared;
        continue;
      }
      auto *owner = new (std::nothrow) SharedImage();
      if (!owner) {
        return "HOST_CPU_OWNER_OOM";
      }
      owners[i] = ImplicitSharingPtr<>(owner);
      if (!context().use_gpu()) {
        owner->pixels = std::move(result.data);
        shared = owners[i];
        continue;
      }
      const float *pixels = base + plan.planes[i].offset / 4;
      const uint32_t channels = p.type == 1 ? 1 : 4;
      if (!scratch) {
        scratch.reset(new (std::nothrow) float[batch.count * 4]);
      }
      if (!scratch) {
        return "HOST_GPU_UPLOAD_CPU_OOM";
      }
      std::unique_ptr<float[]> padded;
      if (p.type == 3) {
        padded.reset(new (std::nothrow) float[batch.count * 4]);
        if (!padded) {
          return "HOST_GPU_UPLOAD_CPU_OOM";
        }
        for (uint64_t j = 0; j < batch.count; j++) {
          memcpy(padded.get() + j * 4, pixels + j * 3, 3 * sizeof(float));
          padded[j * 4 + 3] = 0;
        }
        pixels = padded.get();
      }
      /* Exercise cleanup after earlier outputs already own private textures. */
      if (test_failure(2708) && p.type == qx_wire::Vec3) {
        return "HOST_GPU_OUTPUT_ALLOCATION_FAILED";
      }
      if (auto reason = upload_image(get_result(p.id).get_gpu_texture_format(),
                                     size,
                                     batch.count * channels,
                                     pixels,
                                     scratch.get(),
                                     owner->texture))
      {
        return reason;
      }
      textures[i] = owner->texture.get();
    }
    if (!qx::current(package, result.epoch) || context().is_canceled()) {
      return "CANCELLED";
    }
    for (size_t i = 0; i < ports.size(); i++) {
      const auto &p = ports[i];
      if (plan.planes[i].access != 2) {
        continue;
      }
      Result &output = get_result(p.id);
      const float *pixels = base + plan.planes[i].offset / 4;
      if (plan.planes[i].shape == qx_wire::Single) {
        output.allocate_single_value();
        if (p.type == 4) {
          output.set_single_value(Color(float4(pixels)));
        }
        else if (p.type == 3) {
          output.set_single_value(float3(pixels));
        }
        else {
          output.set_single_value(*pixels);
        }
      }
      else {
        if (context().use_gpu()) {
          output.share_data(textures[i], std::move(owners[i]));
        }
        else {
          output.share_data(pixels, size, std::move(owners[i]));
        }
        output.domain() = *domain;
        mark_external();
      }
    }
    return {};
  }

  /* Native realization may allocate all six inputs, or clamp a transformed
   * domain to the compositor limit. Reject oversized plans before either. */
  void evaluate_input_processors() override
  {
    if (node().custom2 & 1) {
      const qx::Effect *effect = nullptr;
      const auto package = module(node(), &effect);
      if (!package || !qx::trusted() || (context().use_gpu() && !effect->stage)) {
        preflight_error_ = "Extension unavailable during input processing";
        return;
      }
      bool single = true;
      const int limit = context().use_gpu() ? 8192 : 32768;
      for (const auto &p : effect->ports) {
        if (p.output || schema_input(p).is_single_value()) {
          continue;
        }
        const auto size = schema_input(p).domain().data_size;
        if (size.x <= 0 || size.y <= 0 || size.x > limit || size.y > limit) {
          preflight_error_ = "Image exceeds compositor allocation limits";
          return;
        }
        single = false;
      }
      qx::Plan plan(*effect);
      preflight_error_ = plan_schema(*effect,
                                     package,
                                     plan,
                                     single ? int2(1) :
                                              compute_domain().realize_transformation().data_size,
                                     single);
      if (preflight_error_) {
        return;
      }
    }
    else if (node().custom1 == 2) {
      const qx::Effect *effect = nullptr;
      const auto package = module(node(), &effect);
      if (!package || !qx::trusted() || (context().use_gpu() && !effect->stage)) {
        preflight_error_ = "Extension unavailable during input processing";
        return;
      }
      qx::Layers layers;
      const int limit = context().use_gpu() ? 8192 : 32768;
      for (uint32_t i = 0; i < qx_wire::layer_count; i++) {
        const Result &input = get_input(plane_names[i]);
        if (input.is_single_value()) {
          layers.singles |= 1u << i;
          continue;
        }
        /* Native type conversion can first allocate at the original size. */
        const int2 size = input.domain().data_size;
        if (size.x <= 0 || size.y <= 0 || size.x > limit || size.y > limit) {
          preflight_error_ = "Image exceeds compositor allocation limits";
          return;
        }
      }
      const int2 size = compute_domain().realize_transformation().data_size;
      preflight_error_ = check_size(package, size, &layers);
      if (preflight_error_) {
        return;
      }
    }
    NodeOperation::evaluate_input_processors();
  }

 public:
  ExternalOperation(Context &context, const bNode &node) : NodeOperation(context, node)
  {
    /* Preserve the old ColorBatch domain. Layers and schema ports use native realization. */
    if (node.custom1 == 2) {
      get_input_descriptor("Image").realization_mode = InputRealizationMode::OperationDomain;
    }
  }

  void execute() override
  {
    execute_batch();
    samples_.reset();
    lease_.release();
  }

  void execute_batch()
  {
    static_assert(sizeof(Color) == 4 * sizeof(float));
    auto fail = [&](const std::string &reason) {
      const std::string message = "QCycles " + qx::binding(node(), "qx_package") + " " +
                                  qx::binding(node(), "qx_effect") + ": " + reason;
      add_warning(NodeWarningType::Error, reason);
      for (const bNodeSocket *socket : node().output_sockets()) {
        if (!socket->is_available()) {
          continue;
        }
        Result &out = get_result(socket->identifier);
        if (out.should_compute() && !out.is_allocated()) {
          out.allocate_invalid();
        }
      }
      context().fail_evaluation();
      if (RenderContext *render = context().render_context()) {
        BKE_report(render->reports, RPT_ERROR, message.c_str());
      }
    };

    if (!qx::trusted()) {
      return fail("Node extensions are disabled. Enable Trust Node Extensions in Preferences");
    }
    const qx::Effect *effect = nullptr;
    const auto package = module(node(), &effect);
    if (!package) {
      return fail("Missing or incompatible extension");
    }
    if (context().use_gpu() && !effect->stage) {
      return fail("GPU_COMPOSITOR_UNSUPPORTED");
    }
    if (preflight_error_) {
      if (!effect->ports.empty()) {
        qx::host_error(package, effect->id, preflight_error_);
      }
      return fail(preflight_error_);
    }
    if (!effect->ports.empty()) {
      if (auto error = execute_schema(package, *effect); !error.empty()) {
        qx::host_error(package, effect->id, error.c_str());
        fail(error);
      }
      return;
    }
    const Result &input = get_input("Image");
    const Result &factor = get_input("Factor");
    Result &output = get_result("Image");
    if (!factor.is_single_value() || !std::isfinite(factor.get_single_value<float>())) {
      return fail("Expected a single finite factor");
    }
    qx::Batch batch{};
    const RenderData &timing = context().get_render_data();
    batch.capture_frame = double(timing.cfra) + timing.subframe;
    batch.protected_output = context().render_context() != nullptr;
    batch.is_canceled = [this]() { return context().is_canceled(); };
    batch.compute = effect->compute;
    if (effect->translate) {
      const Result &x = get_input("X");
      const Result &y = get_input("Y");
      if (!x.is_single_value() || !y.is_single_value() ||
          !std::isfinite(x.get_single_value<float>()) || !std::isfinite(y.get_single_value<float>()))
      {
        return fail("Expected finite X and Y pixel offsets");
      }
      batch.offset[1] = x.get_single_value<float>();
      batch.offset[2] = y.get_single_value<float>();
    }
    batch.effect = qx::binding(node(), "qx_effect");
    batch.offset[0] = factor.get_single_value<float>();
    static_assert(sizeof(float3) == 3 * sizeof(float));
    const Result *inputs[qx_wire::layer_count] = {&input};
    qx::Layers layers;
    if (effect->layers) {
      batch.layers = &layers;
      for (uint32_t i = 1; i < qx_wire::layer_count; i++) {
        inputs[i] = &get_input(plane_names[i]);
      }
    }
    const uint32_t planes = effect->layers ? qx_wire::layer_count : 1;
    const Domain *domain = nullptr;
    for (uint32_t i = 0; i < planes; i++) {
      const Result &plane = *inputs[i];
      if (plane.is_single_value()) {
        layers.singles |= 1u << i;
      }
      else if (!domain) {
        domain = &plane.domain();
      }
      else if (!Domain::is_equal(*domain, plane.domain())) {
        return fail("BAD_INPUT_DOMAIN");
      }
    }
    batch.single_color = domain == nullptr;
    const int2 size = domain ? domain->data_size : int2(1);
    if (const char *reason = check_size(package, size, batch.layers)) {
      return fail(reason);
    }
    batch.width = size.x;
    batch.height = size.y;
    batch.count = uint64_t(size.x) * size.y;
    auto host_fail = [&](const char *reason) {
      qx::host_error(package, batch.effect, reason);
      fail(reason);
    };
    std::unique_ptr<float[]> readbacks[qx_wire::layer_count];
    std::unique_ptr<float[]> upload_scratch;
    for (uint32_t i = 0; i < planes; i++) {
      const Result &plane = *inputs[i];
      const uint32_t channels = qx_wire::layer_channels[i];
      const ResultType expected = channels == 4 ? ResultType::Color :
                                  channels == 3 ? ResultType::Float3 :
                                                  ResultType::Float;
      if (plane.type() != expected) {
        return host_fail("BAD_INPUT_TYPE");
      }
      if (plane.is_single_value()) {
        layers.planes[i] = channels == 4 ?
                               reinterpret_cast<const float *>(&plane.get_single_value<Color>()) :
                           channels == 3 ?
                               reinterpret_cast<const float *>(&plane.get_single_value<float3>()) :
                               &plane.get_single_value<float>();
      }
      else if (context().use_gpu()) {
        batch.gpu_staging = true;
        if (const char *reason = read_image(plane.gpu_texture(), size, channels, readbacks[i])) {
          return host_fail(reason);
        }
        layers.planes[i] = readbacks[i].get();
        if (channels >= 3 && !upload_scratch) {
          upload_scratch = std::move(readbacks[i]);
        }
      }
      else {
        if (uint64_t(plane.cpu_data().size()) != batch.count) {
          return host_fail("BAD_INPUT_LAYOUT");
        }
        layers.planes[i] = static_cast<const float *>(plane.cpu_data().data());
      }
    }
    batch.data = layers.planes[0];

    qx::Candidate result;
    const std::string error = qx::run(package, batch, lease_, result);
    if (!error.empty()) {
      return fail(error);
    }
    if (!qx::current(package, result.epoch) || context().is_canceled()) {
      return fail("CANCELLED");
    }
    if (!result.warning.empty()) {
      add_warning(NodeWarningType::Warning, result.warning);
    }
    if (batch.single_color) {
      output.allocate_single_value();
      output.set_single_value(Color(float4(result.data.get())));
      return;
    }
    if (context().use_gpu()) {
      /* A scalar-only domain has no RGBA-sized input. Release its staging and
       * reuse the retired mappings' budget for verification of the upload. */
      for (auto &buffer : readbacks) {
        buffer.reset();
      }
      if (!upload_scratch) {
        if (!test_failure(2706)) {
          upload_scratch.reset(new (std::nothrow) float[batch.count * 4]);
        }
        if (!upload_scratch) {
          return host_fail("HOST_GPU_UPLOAD_CPU_OOM");
        }
      }
      TextureOwner texture(nullptr, GPU_texture_free);
      if (const char *reason = upload_image(output.get_gpu_texture_format(),
                                            size,
                                            batch.count * 4,
                                            result.data.get(),
                                            upload_scratch.get(),
                                            texture))
      {
        return host_fail(reason);
      }
      if (!qx::current(package, result.epoch) || context().is_canceled()) {
        return fail("CANCELLED");
      }
      auto *owner = new (std::nothrow) SharedImage();
      if (!owner) {
        return host_fail("HOST_GPU_OWNER_CPU_OOM");
      }
      owner->texture = std::move(texture);
      output.share_data(owner->texture.get(), ImplicitSharingPtr<>(owner));
    }
    else {
      /* Only the validated host copy may outlive the request. Reuse it rather
       * than allocating another full frame through Blender's array allocator. */
      auto *owner = test_failure(2707) ? nullptr : new (std::nothrow) SharedImage();
      if (!owner) {
        return host_fail("HOST_CPU_OWNER_OOM");
      }
      owner->pixels = std::move(result.data);
      output.share_data(owner->pixels.get(), size, ImplicitSharingPtr<>(owner));
    }
    output.domain() = *domain;
    mark_external();
  }
};

static void node_register()
{
  static bke::bNodeType type;
  cmp_node_type_base(&type, "CompositorNodeQXExternal"_ustr);
  type.ui_name = "QCycles Image Extension";
  type.ui_description = "Process a color or image in an enabled QCycles package";
  type.nclass = NODE_CLASS_OP_FILTER;
  type.declare = declare;
  type.updatefunc = update;
  /* Only a registered descriptor can provide a valid package/effect pair. */
  type.gather_link_search_ops = nullptr;
  type.draw_buttons = draw;
  type.get_compositor_operation = [](Context &context, const bNode &node) -> NodeOperation * {
    return new ExternalOperation(context, node);
  };
  bke::node_register_type(type);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blender::nodes::node_composite_qx_external_cc
