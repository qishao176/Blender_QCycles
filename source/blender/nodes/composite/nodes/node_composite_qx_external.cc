/* SPDX-License-Identifier: GPL-2.0-or-later */

#include <cmath>
#include <cstring>

#include "BLI_implicit_sharing.hh"
#include "BLI_implicit_sharing_ptr.hh"
#include "BLI_math_half.hh"

#include "BKE_global.hh"
#include "BKE_report.hh"
#include "COM_node_operation.hh"
#include "GPU_capabilities.hh"
#include "GPU_state.hh"
#include "GPU_texture.hh"
#include "NOD_qx.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "node_composite_util.hh"

namespace blender::nodes::node_composite_qx_external_cc {
using namespace blender::compositor;
using compositor::Color;

static void declare(NodeDeclarationBuilder &b)
{
  b.use_custom_socket_order();
  b.allow_any_socket_order();
  b.add_input<decl::Color>("Image"_ustr)
      .default_value({1.0f, 1.0f, 1.0f, 1.0f})
      .compositor_realization_mode(CompositorInputRealizationMode::None)
      .structure_type(StructureType::Dynamic);
  b.add_output<decl::Color>("Image"_ustr)
      .structure_type(StructureType::Dynamic)
      .align_with_previous();
  b.add_input<decl::Float>("Factor"_ustr).default_value(1.0f);
  b.add_input<decl::Float>("X"_ustr).subtype(PROP_PIXEL).min(-10000.0f).max(10000.0f);
  b.add_input<decl::Float>("Y"_ustr).subtype(PROP_PIXEL).min(-10000.0f).max(10000.0f);
}

static void update(bNodeTree *tree, bNode *node)
{
  /* Persist the socket shape even when opening a file without its extension. */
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
  if (!package || node.custom1 != int(effect->translate)) {
    return nullptr;
  }
  if (descriptor) {
    *descriptor = effect;
  }
  return package;
}

static void draw(ui::Layout &layout, bContext * /*C*/, PointerRNA *ptr)
{
  if (!module(*static_cast<const bNode *>(ptr->data))) {
    layout.label("Missing extension", ICON_ERROR);
  }
}

/* A private, non-pooled candidate keeps failed allocations out of the Result and pool.
 * The GPU API returns void for both transfers. Do not publish on an incomplete round trip. */
using TextureOwner = std::unique_ptr<gpu::Texture, decltype(&GPU_texture_free)>;

struct SharedTexture final : ImplicitSharingMixin {
  TextureOwner texture{nullptr, GPU_texture_free};

  void delete_data_only() override
  {
    texture.reset();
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
                              const size_t count,
                              std::unique_ptr<float[]> &scratch)
{
  if (!texture || GPU_texture_dimensions(texture) != 2 || GPU_texture_is_array(texture) ||
      GPU_texture_is_cube(texture) || GPU_texture_width(texture) != size.x ||
      GPU_texture_height(texture) != size.y ||
      !(GPU_texture_usage(texture) & GPU_TEXTURE_USAGE_HOST_READ) ||
      !ELEM(GPU_texture_format(texture),
            gpu::TextureFormat::SFLOAT_32_32_32_32,
            gpu::TextureFormat::SFLOAT_16_16_16_16) ||
      GPU_texture_read_size_get(texture, GPU_DATA_FLOAT, 0) != count * sizeof(float))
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
  for (size_t i = 0; i < count; i++) {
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
  const bool half = format == gpu::TextureFormat::SFLOAT_16_16_16_16;
  const eGPUDataFormat transfer = half ? GPU_DATA_HALF_FLOAT : GPU_DATA_FLOAT;
  const size_t bytes = count * (half ? sizeof(uint16_t) : sizeof(float));
  if ((!half && format != gpu::TextureFormat::SFLOAT_32_32_32_32) ||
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

class ExternalOperation : public NodeOperation {
 public:
  using NodeOperation::NodeOperation;

  void execute() override
  {
    static_assert(sizeof(Color) == 4 * sizeof(float));
    const Result &input = get_input("Image");
    const Result &factor = get_input("Factor");
    Result &output = get_result("Image");
    auto fail = [&](const std::string &reason) {
      const std::string message = "QCycles " + qx::binding(node(), "qx_package") + " " +
                                  qx::binding(node(), "qx_effect") + ": " + reason;
      add_warning(NodeWarningType::Error, message);
      output.allocate_invalid();
      context().fail_evaluation();
      if (RenderContext *render = context().render_context()) {
        BKE_report(render->reports, RPT_ERROR, message.c_str());
      }
    };

    if (!(G.f & G_FLAG_SCRIPT_AUTOEXEC)) {
      return fail("Trusted file required");
    }
    const qx::Effect *effect = nullptr;
    const auto package = module(node(), &effect);
    if (!package) {
      return fail("Missing or incompatible extension");
    }
    if (!factor.is_single_value() || !std::isfinite(factor.get_single_value<float>())) {
      return fail("Expected a single finite factor");
    }

    if (context().use_gpu() && !effect->stage) {
      return fail("GPU_COMPOSITOR_UNSUPPORTED");
    }
    qx::Batch batch{};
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
    batch.single_color = input.is_single_value();
    const int2 size = batch.single_color ? int2(1) : input.domain().data_size;
    if (size.x <= 0 || size.y <= 0 || !qx::fits_image(package, size.x, size.y)) {
      return fail("BUDGET_EXCEEDED");
    }
    batch.width = size.x;
    batch.height = size.y;
    batch.count = uint64_t(size.x) * size.y;
    const int max_size = context().use_gpu() ? 8192 : 32768;
    if (size.x > max_size || size.y > max_size) {
      return fail("Image exceeds compositor allocation limits");
    }
    auto host_fail = [&](const char *reason) {
      qx::host_error(package, batch.effect, reason);
      fail(reason);
    };
    std::unique_ptr<float[]> readback;
    if (batch.single_color) {
      batch.data = reinterpret_cast<const float *>(&input.get_single_value<Color>());
    }
    else if (context().use_gpu()) {
      batch.gpu_staging = true;
      if (const char *reason = read_image(input.gpu_texture(), size, batch.count * 4, readback)) {
        return host_fail(reason);
      }
      batch.data = readback.get();
    }
    else {
      if (uint64_t(input.cpu_data().size()) != batch.count) {
        return fail("Unexpected image shape");
      }
      batch.data = static_cast<const float *>(input.cpu_data().data());
    }

    qx::Candidate result;
    const std::string error = qx::run(package, batch, result);
    if (!error.empty()) {
      return fail(error);
    }
    if (!qx::current(package, result.epoch) || context().is_canceled()) {
      return fail("CANCELLED");
    }
    if (batch.single_color) {
      output.allocate_single_value();
      output.set_single_value(Color(float4(result.data.get())));
      return;
    }
    if (context().use_gpu()) {
      TextureOwner texture(nullptr, GPU_texture_free);
      if (const char *reason = upload_image(output.get_gpu_texture_format(),
                                            size,
                                            batch.count * 4,
                                            result.data.get(),
                                            readback.get(),
                                            texture))
      {
        return host_fail(reason);
      }
      if (!qx::current(package, result.epoch) || context().is_canceled()) {
        return fail("CANCELLED");
      }
      auto *owner = new (std::nothrow) SharedTexture();
      if (!owner) {
        return host_fail("HOST_GPU_OWNER_CPU_OOM");
      }
      owner->texture = std::move(texture);
      output.share_data(owner->texture.get(), ImplicitSharingPtr<>(owner));
      output.domain() = input.domain();
    }
    else {
      output.allocate_texture(input.domain());
      memcpy(output.cpu_data_for_write().data(), result.data.get(), batch.count * sizeof(Color));
    }
    context().has_external_image = true;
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
