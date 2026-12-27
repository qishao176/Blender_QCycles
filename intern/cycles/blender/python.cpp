/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <Python.h>

#include <exception>

#include "blender/CCL_api.h"

#include "blender/device.h"
#include "device/cuda/device.h"
#include "device/optix/device.h"
#include "blender/lpe.h"
#include "BKE_node_runtime.hh"
#include "blender/session.h"
#include "blender/sync.h"
#include "blender/util.h"

#include "session/denoising.h"
#include "session/merge.h"
#include "session/session.h"
#include "integrator/photon_probe.h"

#include "util/colorspace.h"
#include "util/debug.h"
#include "util/guiding.h"
#include "util/image_maketx.h"
#include "util/image_metadata.h"
#include "util/log.h"
#include "util/lpe_query.h"
#include "BKE_global.hh"
#include "BKE_image.hh"
#include "BLI_listbase.hh"
#include "util/openimagedenoise.h"
#include "util/path.h"
#include "util/scoped_defer.h"
#include "util/string.h"
#include "util/task.h"
#include "util/types.h"

#include "DEG_depsgraph_query.hh"
#include "GPU_state.hh"
#include "IMB_colormanagement.hh"
#include "IMB_imbuf_types.hh"
#include "RE_lpe.hh"
#include "RE_pipeline.h"
#include "RNA_define.hh"

#include "DNA_screen_types.h"
#include "DNA_image_types.h"
#include "DNA_scene_types.h"

#include "scene/osl.h"
#include "session/display_driver.h"
#include "scene/film.h"
#include "scene/pass.h"
#include "scene/scene.h"
#include "RE_engine.h"

#ifdef WITH_METAL
#  include "device/metal/device.h"
#endif

CCL_NAMESPACE_BEGIN

namespace {

/* Flag describing whether debug flags were synchronized from scene. */
bool debug_flags_set = false;

void *pylong_as_voidptr_typesafe(PyObject *object)
{
  if (object == Py_None) {
    return nullptr;
  }
  return PyLong_AsVoidPtr(object);
}

PyObject *pyunicode_from_string(const char *str)
{
  /* Ignore errors if device API returns invalid UTF8 strings. */
  return PyUnicode_DecodeUTF8(str, strlen(str), "ignore");
}

/* Synchronize debug flags from a given Blender scene.
 * Return truth when device list needs invalidation.
 */
void debug_flags_sync_from_scene(blender::Scene &b_scene)
{
  DebugFlagsRef flags = DebugFlags();
  blender::PointerRNA scene_rna_ptr = RNA_id_pointer_create(&b_scene.id);
  blender::PointerRNA cscene = RNA_pointer_get(&scene_rna_ptr, "cycles");
  /* Synchronize CPU flags. */
  flags.cpu.avx2 = get_boolean(cscene, "debug_use_cpu_avx2");
  flags.cpu.sse42 = get_boolean(cscene, "debug_use_cpu_sse42");
  flags.cpu.bvh_layout = (BVHLayout)get_enum(cscene, "debug_bvh_layout");
  /* Synchronize CUDA flags. */
  flags.cuda.adaptive_compile = get_boolean(cscene, "debug_use_cuda_adaptive_compile");
  flags.hip.adaptive_compile = get_boolean(cscene, "debug_use_hip_adaptive_compile");
  flags.metal.adaptive_compile = get_boolean(cscene, "debug_use_metal_adaptive_compile");
  /* Synchronize OptiX flags. */
  flags.optix.use_debug = get_boolean(cscene, "debug_use_optix_debug");
  /* Synchronize Texture Cache flags. */
  flags.texture_cache.use_eviction = get_boolean(cscene, "debug_use_texture_cache_eviction");
  flags.texture_cache.preserve_unused = get_int(cscene, "debug_texture_cache_preserve_unused");
}

/* Reset debug flags to default values.
 * Return truth when device list needs invalidation.
 */
void debug_flags_reset()
{
  DebugFlagsRef flags = DebugFlags();
  flags.reset();
}

} /* namespace */

static const char *PyC_UnicodeAsBytes(PyObject *py_str, PyObject **coerce)
{
  const char *result = PyUnicode_AsUTF8(py_str);
  if (result) {
    /* 99% of the time this is enough but we better support non unicode
     * chars since blender doesn't limit this.
     */
    return result;
  }
  PyErr_Clear();
  if (PyBytes_Check(py_str)) {
    return PyBytes_AS_STRING(py_str);
  }

  *coerce = PyUnicode_EncodeFSDefault(py_str);
  if (*coerce) {
    return PyBytes_AS_STRING(*coerce);
  }
  /* Clear the error, so Cycles can be at least used without
   * GPU and OSL support,
   */
  PyErr_Clear();
  return "";
}

static PyObject *init_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *path;
  PyObject *user_path;
  int headless;

  if (!PyArg_ParseTuple(args,
                        "O" /* `path` */
                        "O" /* `user_path` */
                        "i" /* `headless` */,
                        &path,
                        &user_path,
                        &headless))
  {
    return nullptr;
  }

  PyObject *path_coerce = nullptr;
  PyObject *user_path_coerce = nullptr;
  path_init(PyC_UnicodeAsBytes(path, &path_coerce),
            PyC_UnicodeAsBytes(user_path, &user_path_coerce));
  Py_XDECREF(path_coerce);
  Py_XDECREF(user_path_coerce);

  BlenderSession::headless = headless;

  blender::RE_lpe_graph_evaluator_set(lpe_graph_status);
  blender::RE_lpe_tree_updater_set(update_lpe_sessions);
  blender::RE_lpe_light_applier_set(apply_lpe_lights);

  Py_RETURN_NONE;
}

static PyObject *exit_func(PyObject * /*self*/, PyObject * /*args*/)
{
  blender::RE_lpe_graph_evaluator_set(nullptr);
  blender::RE_lpe_tree_updater_set(nullptr);
  blender::RE_lpe_light_applier_set(nullptr);
#ifdef WITH_METAL
  device_metal_exit();
#endif

  ColorSpaceManager::free_memory();
  OSLManager::free_memory();
  TaskScheduler::free_memory();
  Device::free_memory();
  Py_RETURN_NONE;
}

static PyObject *create_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyengine;
  PyObject *pypreferences;
  PyObject *pydata;
  PyObject *pyscreen;
  PyObject *pyregion;
  PyObject *pyv3d;
  PyObject *pyrv3d;
  int preview_osl;

  if (!PyArg_ParseTuple(args,
                        "O" /* `engine` */
                        "O" /* `preferences` */
                        "O" /* `data` */
                        "O" /* `screen` */
                        "O" /* `region` */
                        "O" /* `v3d` */
                        "O" /* `rv3d` */
                        "i" /* `preview_osl` */,
                        &pyengine,
                        &pypreferences,
                        &pydata,
                        &pyscreen,
                        &pyregion,
                        &pyv3d,
                        &pyrv3d,
                        &preview_osl))
  {
    return nullptr;
  }

  /* RNA */
  blender::ID *bScreen = (blender::ID *)PyLong_AsVoidPtr(pyscreen);

  blender::RenderEngine *engine = static_cast<blender::RenderEngine *>(PyLong_AsVoidPtr(pyengine));
  blender::UserDef *preferences = static_cast<blender::UserDef *>(PyLong_AsVoidPtr(pypreferences));
  blender::Main *data = static_cast<blender::Main *>(PyLong_AsVoidPtr(pydata));
  blender::View3D *v3d = static_cast<blender::View3D *>(pylong_as_voidptr_typesafe(pyv3d));
  blender::ARegion *region = static_cast<blender::ARegion *>(pylong_as_voidptr_typesafe(pyregion));

  /* create session */
  BlenderSession *session;

  if (region) {
    blender::RegionView3D *rv3d = static_cast<blender::RegionView3D *>(region->regiondata);
    /* interactive viewport session */
    const int width = region->winx;
    const int height = region->winy;

    session = new BlenderSession(*engine,
                                 *preferences,
                                 *data,
                                 blender::id_cast<blender::bScreen *>(bScreen),
                                 v3d,
                                 rv3d,
                                 width,
                                 height);
  }
  else {
    /* offline session or preview render */
    session = new BlenderSession(*engine, *preferences, *data, preview_osl);
  }

  return PyLong_FromVoidPtr(session);
}

static PyObject *free_func(PyObject * /*self*/, PyObject *value)
{
  delete (BlenderSession *)PyLong_AsVoidPtr(value);

  Py_RETURN_NONE;
}

static PyObject *render_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydepsgraph;
  PyObject *pylighting = Py_None;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `depsgraph` */
                        "|O" /* private viewport lighting */,
                        &pysession,
                        &pydepsgraph,
                        &pylighting))
  {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);
  blender::Depsgraph *b_depsgraph = static_cast<blender::Depsgraph *>(
      PyLong_AsVoidPtr(pydepsgraph));

  if (pylighting != Py_None) {
    if (!session->sync || !session->background || !lpe_query_active()) {
      PyErr_SetString(PyExc_RuntimeError, "Viewport lighting requires a private CPU query");
      return nullptr;
    }
    BlenderViewportParameters lighting;
    int scene_lights, scene_world;
    const char *path;
    if (!PyArg_ParseTuple(pylighting, "ppsfff", &scene_lights, &scene_world, &path,
                          &lighting.studiolight_rotate_z, &lighting.studiolight_intensity,
                          &lighting.studiolight_background_alpha)) {
      return nullptr;
    }
    lighting.use_scene_lights = scene_lights;
    lighting.use_scene_world = scene_world;
    lighting.studiolight_path = ustring(path);
    session->sync->query_lighting = std::move(lighting);
    session->sync->tag_update();
  }
  SCOPED_DEFER(if (pylighting != Py_None && session->sync) {
    session->sync->query_lighting.reset();
    session->sync->tag_update();
  });

  /* Allow Blender to execute other Python scripts. */
  Py_BEGIN_ALLOW_THREADS;
  session->render(*b_depsgraph);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *render_frame_finish_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;

  if (!PyArg_ParseTuple(args, "O" /* `session` */, &pysession)) {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);

  /* Allow Blender to execute other Python scripts. */
  Py_BEGIN_ALLOW_THREADS;
  session->render_frame_finish();
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *draw_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_session;
  PyObject *py_graph;
  PyObject *py_screen;
  PyObject *py_space_image;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `graph` */
                        "O" /* `screen` */
                        "O" /* `space_image` */,
                        &py_session,
                        &py_graph,
                        &py_screen,
                        &py_space_image))
  {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(py_session);

  blender::ID *b_screen = (blender::ID *)PyLong_AsVoidPtr(py_screen);

  blender::SpaceImage *b_space_image = static_cast<blender::SpaceImage *>(
      pylong_as_voidptr_typesafe(py_space_image));

  /* Release GIL, this is required because draw() can indirectly cause
   * a Python render_stats handler to be run, which can deadlock otherwise. */
  Py_BEGIN_ALLOW_THREADS;
  session->draw(blender::id_cast<blender::bScreen &>(*b_screen), *b_space_image);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

/* pixel_array and result passed as pointers */
static PyObject *bake_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydepsgraph;
  PyObject *pyobject;
  const char *pass_type;
  int pass_filter;
  int width;
  int height;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `depsgraph` */
                        "O" /* `object` */
                        "s" /* `pass_type` */
                        "i" /* `pass_filter` */
                        "i" /* `width` */
                        "i" /* `height` */,
                        &pysession,
                        &pydepsgraph,
                        &pyobject,
                        &pass_type,
                        &pass_filter,
                        &width,
                        &height))
  {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);

  blender::Depsgraph *b_depsgraph = static_cast<blender::Depsgraph *>(
      PyLong_AsVoidPtr(pydepsgraph));
  blender::Object *b_object = static_cast<blender::Object *>(PyLong_AsVoidPtr(pyobject));

  Py_BEGIN_ALLOW_THREADS;
  session->bake(*b_depsgraph, *b_object, pass_type, pass_filter, width, height);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *view_draw_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pygraph;
  PyObject *pyv3d;
  PyObject *pyrv3d;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `graph` */
                        "O" /* `v3d` */
                        "O" /* `rv3d` */,
                        &pysession,
                        &pygraph,
                        &pyv3d,
                        &pyrv3d))
  {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);

  if (PyLong_AsVoidPtr(pyrv3d)) {
    auto *graph = static_cast<blender::Depsgraph *>(PyLong_AsVoidPtr(pygraph));
    if (PyErr_Occurred()) {
      return nullptr;
    }
    /* A redraw can arrive before view_update after switching scenes or undo.
     * Only inspect the current graph. The cached graph and scene may already be freed. */
    if (!graph || !session->session || graph != session->b_depsgraph ||
        DEG_get_bmain(graph) != session->b_data ||
        DEG_get_evaluated_scene(graph) != session->b_scene)
    {
      session->tag_update();
      session->tag_redraw();
      Py_RETURN_NONE;
    }

    /* 3d view drawing */
    int viewport[4];
    blender::GPU_viewport_size_get_i(viewport);

    Py_BEGIN_ALLOW_THREADS;
    session->view_draw(viewport[2], viewport[3]);
    Py_END_ALLOW_THREADS;
  }

  Py_RETURN_NONE;
}

static PyObject *view_pause_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  int pause;

  if (!PyArg_ParseTuple(args, "Op", &pysession, &pause)) {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);
  Py_BEGIN_ALLOW_THREADS;
  session->view_pause(pause);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *reset_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydata;
  PyObject *pydepsgraph;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `data` */
                        "O" /* `depsgraph` */,
                        &pysession,
                        &pydata,
                        &pydepsgraph))
  {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);

  blender::Main *b_data = static_cast<blender::Main *>(PyLong_AsVoidPtr(pydata));
  blender::Depsgraph *b_depsgraph = static_cast<blender::Depsgraph *>(
      PyLong_AsVoidPtr(pydepsgraph));

  Py_BEGIN_ALLOW_THREADS;
  session->reset_session(*b_data, *b_depsgraph);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *sync_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pysession;
  PyObject *pydepsgraph;

  if (!PyArg_ParseTuple(args,
                        "O" /* `session` */
                        "O" /* `depsgraph` */,
                        &pysession,
                        &pydepsgraph))
  {
    return nullptr;
  }

  BlenderSession *session = (BlenderSession *)PyLong_AsVoidPtr(pysession);

  blender::Depsgraph *b_depsgraph = static_cast<blender::Depsgraph *>(
      PyLong_AsVoidPtr(pydepsgraph));

  Py_BEGIN_ALLOW_THREADS;
  session->synchronize(*b_depsgraph);
  Py_END_ALLOW_THREADS;

  Py_RETURN_NONE;
}

static PyObject *prewarm_optix_cache_func(PyObject * /*self*/, PyObject *args)
{
  const char *device_id;
  int cpu_threads = -2;
  OptiXPrewarmOptions options;
  const char *method = "ALL";
  const char *shading = "ALL";
  if (!PyArg_ParseTuple(args,
                        "s|iiss:prewarm_optix_cache",
                        &device_id,
                        &cpu_threads,
                        &options.geometry_profile,
                        &method,
                        &shading))
  {
    return nullptr;
  }
  options.method = method;
  options.shading = shading;
  string error;
  Py_BEGIN_ALLOW_THREADS;
  try {
    error = device_optix_prewarm_cache(device_id, cpu_threads, options);
  }
  catch (const std::exception &e) {
    Py_BLOCK_THREADS;
    return PyErr_Format(PyExc_RuntimeError, "OptiX cache warm-up failed: %s", e.what());
  }
  Py_END_ALLOW_THREADS;
  if (!error.empty()) {
    PyErr_SetString(PyExc_RuntimeError, error.c_str());
    return nullptr;
  }
  Py_RETURN_NONE;
}

static PyObject *photon_device_memory_func(PyObject * /*self*/, PyObject *args)
{
  const char *backend, *id;
  if (!PyArg_ParseTuple(args, "ss", &backend, &id)) {
    return nullptr;
  }
  const DeviceType type = Device::type_from_string(backend);
  if (type == DEVICE_CUDA || type == DEVICE_OPTIX) {
    for (const DeviceInfo &info : Device::available_devices(DEVICE_MASK(type))) {
      if (info.type == type && info.id == id) {
        return PyLong_FromSize_t(device_cuda_total_memory(info.num));
      }
    }
  }
  return PyLong_FromLong(0);
}

static PyObject *available_devices_func(PyObject * /*self*/, PyObject *args)
{
  const char *type_name;
  if (!PyArg_ParseTuple(args, "s" /* `type_name` */, &type_name)) {
    return nullptr;
  }

  const DeviceType type = Device::type_from_string(type_name);
  /* "NONE" is defined by the add-on, see: `CyclesPreferences.get_device_types`. */
  if ((type == DEVICE_NONE) && (strcmp(type_name, "NONE") != 0)) {
    PyErr_Format(PyExc_ValueError, "Device \"%s\" not known.", type_name);
    return nullptr;
  }

  uint mask = (type == DEVICE_NONE) ? DEVICE_MASK_ALL : DEVICE_MASK(type);
  mask |= DEVICE_MASK_CPU;

  vector<DeviceInfo> devices = Device::available_devices(mask);
  PyObject *ret = PyTuple_New(devices.size());

  for (size_t i = 0; i < devices.size(); i++) {
    const DeviceInfo &device = devices[i];
    const string type_name = Device::string_from_type(device.type);
    PyObject *device_tuple = PyTuple_New(10);
    PyTuple_SET_ITEM(device_tuple, 0, pyunicode_from_string(device.description.c_str()));
    PyTuple_SET_ITEM(device_tuple, 1, pyunicode_from_string(type_name.c_str()));
    PyTuple_SET_ITEM(device_tuple, 2, pyunicode_from_string(device.id.c_str()));
    PyTuple_SET_ITEM(device_tuple, 3, PyBool_FromLong(device.has_peer_memory));
    PyTuple_SET_ITEM(device_tuple, 4, PyBool_FromLong(device.use_hardware_raytracing));
    PyTuple_SET_ITEM(
        device_tuple, 5, PyBool_FromLong(device.denoisers & DENOISER_OPENIMAGEDENOISE));
    PyTuple_SET_ITEM(device_tuple, 6, PyBool_FromLong(device.denoisers & DENOISER_OPTIX));
    PyTuple_SET_ITEM(device_tuple, 7, PyBool_FromLong(device.has_execution_optimization));
    PyTuple_SET_ITEM(device_tuple, 8, PyBool_FromLong(device.meets_driver_requirement));
    PyTuple_SET_ITEM(device_tuple, 9, PyBool_FromLong(device.denoisers & DENOISER_DLSS));
    PyTuple_SET_ITEM(ret, i, device_tuple);
  }

  return ret;
}

#ifdef WITH_OSL

static PyObject *osl_compile_func(PyObject * /*self*/, PyObject *args)
{
  const char *inputfile = nullptr;
  const char *outputfile = nullptr;

  if (!PyArg_ParseTuple(args,
                        "s" /* `inputfile` */
                        "s" /* `outputfile` */,
                        &inputfile,
                        &outputfile))
  {
    return nullptr;
  }

  /* return */
  if (!OSLManager::osl_compile(inputfile, outputfile)) {
    Py_RETURN_FALSE;
  }

  Py_RETURN_TRUE;
}
#endif

static PyObject *system_info_func(PyObject * /*self*/, PyObject * /*value*/)
{
  const string system_info = Device::device_capabilities();
  return pyunicode_from_string(system_info.c_str());
}

static bool image_parse_filepaths(PyObject *pyfilepaths, vector<string> &filepaths)
{
  if (PyUnicode_Check(pyfilepaths)) {
    const char *filepath = PyUnicode_AsUTF8(pyfilepaths);
    filepaths.push_back(filepath);
    return true;
  }

  PyObject *sequence = PySequence_Fast(pyfilepaths,
                                       "File paths must be a string or sequence of strings");
  if (sequence == nullptr) {
    return false;
  }

  for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(sequence); i++) {
    PyObject *item = PySequence_Fast_GET_ITEM(sequence, i);
    const char *filepath = PyUnicode_AsUTF8(item);
    if (filepath == nullptr) {
      PyErr_SetString(PyExc_ValueError, "File paths must be a string or sequence of strings.");
      Py_DECREF(sequence);
      return false;
    }
    filepaths.push_back(filepath);
  }
  Py_DECREF(sequence);

  return true;
}

static PyObject *denoise_func(PyObject * /*self*/, PyObject *args, PyObject *keywords)
{
  static const char *keyword_list[] = {
      "preferences", "scene", "view_layer", "input", "output", nullptr};
  PyObject *pypreferences;
  PyObject *pyscene;
  PyObject *pyviewlayer;
  PyObject *pyinput;
  PyObject *pyoutput = nullptr;

  if (!PyArg_ParseTupleAndKeywords(args,
                                   keywords,
                                   "O" /* `preferences` */
                                   "O" /* `scene` */
                                   "O" /* `view_layer` */
                                   "O" /* `input` */
                                   "|" /* Optional arguments. */
                                   "O" /* `output` */,
                                   (char **)keyword_list,
                                   &pypreferences,
                                   &pyscene,
                                   &pyviewlayer,
                                   &pyinput,
                                   &pyoutput))
  {
    return nullptr;
  }

  /* Get device specification from preferences and scene. */
  blender::UserDef *b_preferences = static_cast<blender::UserDef *>(
      PyLong_AsVoidPtr(pypreferences));
  blender::Scene *b_scene = static_cast<blender::Scene *>(PyLong_AsVoidPtr(pyscene));

  DeviceInfo preferences_device;
  const DeviceInfo pathtrace_device = blender_device_info(
      *b_preferences, *b_scene, true, true, preferences_device);

  /* Get denoising parameters from view layer. */
  blender::ViewLayer *b_view_layer = static_cast<blender::ViewLayer *>(
      PyLong_AsVoidPtr(pyviewlayer));

  DenoiseParams params = BlenderSync::get_denoise_params(
      *b_scene, b_view_layer, true, preferences_device);
  params.use = true;

  /* Parse file paths list. */
  vector<string> input;
  vector<string> output;

  if (!image_parse_filepaths(pyinput, input)) {
    return nullptr;
  }

  if (pyoutput) {
    if (!image_parse_filepaths(pyoutput, output)) {
      return nullptr;
    }
  }
  else {
    output = input;
  }

  if (input.empty()) {
    PyErr_SetString(PyExc_ValueError, "No input file paths specified.");
    return nullptr;
  }
  if (input.size() != output.size()) {
    PyErr_SetString(PyExc_ValueError, "Number of input and output file paths does not match.");
    return nullptr;
  }

  /* Create denoiser. */
  /* We are using preference device here, because path trace device will be identical to it unless
   * scene is setting CPU render or command line override render device. But both of this options
   * are for render, not for denoising. */
  DenoiserPipeline denoiser(preferences_device, params);
  denoiser.input = input;
  denoiser.output = output;

  /* Run denoiser. */
  if (!denoiser.run()) {
    PyErr_SetString(PyExc_ValueError, denoiser.error.c_str());
    return nullptr;
  }

  Py_RETURN_NONE;
}

static PyObject *merge_func(PyObject * /*self*/, PyObject *args, PyObject *keywords)
{
  static const char *keyword_list[] = {"input", "output", nullptr};
  PyObject *pyinput;
  PyObject *pyoutput = nullptr;

  if (!PyArg_ParseTupleAndKeywords(args,
                                   keywords,
                                   "O" /* `input` */
                                   "O" /* `output` */,
                                   (char **)keyword_list,
                                   &pyinput,
                                   &pyoutput))
  {
    return nullptr;
  }

  /* Parse input list. */
  vector<string> input;
  if (!image_parse_filepaths(pyinput, input)) {
    return nullptr;
  }

  /* Parse output string. */
  if (!PyUnicode_Check(pyoutput)) {
    PyErr_SetString(PyExc_ValueError, "Output must be a string.");
    return nullptr;
  }
  const string output = PyUnicode_AsUTF8(pyoutput);

  /* Merge. */
  ImageMerger merger;
  merger.input = input;
  merger.output = output;

  if (!merger.run()) {
    PyErr_SetString(PyExc_ValueError, merger.error.c_str());
    return nullptr;
  }

  Py_RETURN_NONE;
}

static PyObject *debug_flags_update_func(PyObject * /*self*/, PyObject *args)
{
  PyObject *pyscene;
  if (!PyArg_ParseTuple(args, "O" /* `scene` */, &pyscene)) {
    return nullptr;
  }

  blender::Scene *b_scene = static_cast<blender::Scene *>(PyLong_AsVoidPtr(pyscene));

  debug_flags_sync_from_scene(*b_scene);

  debug_flags_set = true;

  Py_RETURN_NONE;
}

static PyObject *debug_flags_reset_func(PyObject * /*self*/, PyObject * /*args*/)
{
  debug_flags_reset();
  if (debug_flags_set) {
    debug_flags_set = false;
  }
  Py_RETURN_NONE;
}

static PyObject *enable_print_stats_func(PyObject * /*self*/, PyObject * /*args*/)
{
  BlenderSession::print_render_stats = true;
  Py_RETURN_NONE;
}

static PyObject *get_device_types_func(PyObject * /*self*/, PyObject * /*args*/)
{
  const vector<DeviceType> device_types = Device::available_types();
  bool has_cuda = false;
  bool has_optix = false;
  bool has_hip = false;
  bool has_metal = false;
  bool has_oneapi = false;
  bool has_hiprt = false;
  for (const DeviceType device_type : device_types) {
    has_cuda |= (device_type == DEVICE_CUDA);
    has_optix |= (device_type == DEVICE_OPTIX);
    has_hip |= (device_type == DEVICE_HIP);
    has_metal |= (device_type == DEVICE_METAL);
    has_oneapi |= (device_type == DEVICE_ONEAPI);
    has_hiprt |= (device_type == DEVICE_HIPRT);
  }
  PyObject *list = PyTuple_New(6);
  PyTuple_SET_ITEM(list, 0, PyBool_FromLong(has_cuda));
  PyTuple_SET_ITEM(list, 1, PyBool_FromLong(has_optix));
  PyTuple_SET_ITEM(list, 2, PyBool_FromLong(has_hip));
  PyTuple_SET_ITEM(list, 3, PyBool_FromLong(has_metal));
  PyTuple_SET_ITEM(list, 4, PyBool_FromLong(has_oneapi));
  PyTuple_SET_ITEM(list, 5, PyBool_FromLong(has_hiprt));
  return list;
}

static PyObject *set_device_override_func(PyObject * /*self*/, PyObject *arg)
{
  PyObject *override_string = PyObject_Str(arg);
  string override = PyUnicode_AsUTF8(override_string);
  Py_DECREF(override_string);

  bool include_cpu = false;
  const string cpu_suffix = "+CPU";
  if (string_endswith(override, cpu_suffix)) {
    include_cpu = true;
    override = override.substr(0, override.length() - cpu_suffix.length());
  }

  if (override == "CPU") {
    BlenderSession::device_override = DEVICE_MASK_CPU;
  }
  else if (override == "CUDA") {
    BlenderSession::device_override = DEVICE_MASK_CUDA;
  }
  else if (override == "OPTIX") {
    BlenderSession::device_override = DEVICE_MASK_OPTIX;
  }
  else if (override == "HIP") {
    BlenderSession::device_override = DEVICE_MASK_HIP;
  }
  else if (override == "METAL") {
    BlenderSession::device_override = DEVICE_MASK_METAL;
  }
  else if (override == "ONEAPI") {
    BlenderSession::device_override = DEVICE_MASK_ONEAPI;
  }
  else {
    LOG_ERROR << override << " is not a valid Cycles device.";
    Py_RETURN_FALSE;
  }

  if (include_cpu) {
    BlenderSession::device_override = (DeviceTypeMask)(BlenderSession::device_override |
                                                       DEVICE_MASK_CPU);
  }

  Py_RETURN_TRUE;
}

static PyObject *maketx_func(PyObject * /*self*/, PyObject *args, PyObject *keywords)
{
  static const char *keyword_list[] = {
      "filepath", "colorspace", "alpha_type", "cache_dir", nullptr};

  const char *filepath = nullptr;
  const char *colorspace = "auto";
  const char *alpha_type_str = "auto";
  const char *cache_dir = "";

  if (!PyArg_ParseTupleAndKeywords(args,
                                   keywords,
                                   "s" /* `filepath` */
                                   "|" /* Optional arguments. */
                                   "s" /* `colorspace` */
                                   "s" /* `alpha_type` */
                                   "s" /* `cache_dir` */,
                                   (char **)keyword_list,
                                   &filepath,
                                   &colorspace,
                                   &alpha_type_str,
                                   &cache_dir))
  {
    return nullptr;
  }

  /* Alpha type. */
  ImageAlphaType alpha_type;
  if (strcmp(alpha_type_str, "straight") == 0) {
    alpha_type = IMAGE_ALPHA_UNASSOCIATED;
  }
  else if (strcmp(alpha_type_str, "premultiplied") == 0) {
    alpha_type = IMAGE_ALPHA_ASSOCIATED;
  }
  else if (strcmp(alpha_type_str, "channel_packed") == 0) {
    alpha_type = IMAGE_ALPHA_CHANNEL_PACKED;
  }
  else if (strcmp(alpha_type_str, "none") == 0) {
    alpha_type = IMAGE_ALPHA_IGNORE;
  }
  else if (strcmp(alpha_type_str, "auto") == 0) {
    alpha_type = IMAGE_ALPHA_AUTO;
  }
  else {
    PyErr_Format(PyExc_ValueError, "Unknown alpha type: %s", alpha_type_str);
    return nullptr;
  }

  /* Colorspace. */
  const ustring colorspace_ustring = (strcmp(colorspace, "auto") == 0) ? u_colorspace_auto :
                                                                         ustring(colorspace);

  /* Resolve output path, and check if tx file is already up to date. */
  string out_filepath;
  ccl::ImageMetaData out_metadata;
  const bool up_to_date = resolve_tx(filepath,
                                     cache_dir,
                                     colorspace_ustring,
                                     alpha_type,
                                     IMAGE_FORMAT_PLAIN,
                                     out_filepath,
                                     out_metadata);

  if (out_filepath.empty()) {
    LOG_ERROR << "Source image not found: " << filepath;
    PyErr_Format(PyExc_RuntimeError, "Source image not found");
    return nullptr;
  }

  /* Generate tx file if needed. */
  if (!up_to_date) {
    bool ok;
    Py_BEGIN_ALLOW_THREADS;
    ok = make_tx(filepath, out_filepath, colorspace_ustring, alpha_type, IMAGE_FORMAT_PLAIN);
    Py_END_ALLOW_THREADS;

    if (!ok) {
      LOG_ERROR << "Failed to generate tx file";
      PyErr_Format(PyExc_RuntimeError, "Failed to generate tx file");
      return nullptr;
    }
  }

  return pyunicode_from_string(out_filepath.c_str());
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyObject *configure_lpe_controls_func(PyObject *, PyObject *property_pointer)
{
  auto *property = static_cast<blender::PropertyRNA *>(PyLong_AsVoidPtr(property_pointer));
  if (PyErr_Occurred())
    return nullptr;
  if (!property || !ELEM(string(blender::RNA_property_identifier(property)),
                         "display_pass", "lpe_display_output", "lpe_overlay", "lpe_overlay_output",
                         "lpe_viewer_signature", "lpe_previous_display")) {
    PyErr_SetString(PyExc_ValueError, "Expected a registered Cycles display-only property");
    return nullptr;
  }
  blender::RNA_def_property_flag(property, blender::PROP_NO_DEG_UPDATE);
  Py_RETURN_NONE;
}

static PyObject *lpe_viewport_select_func(PyObject *, PyObject *args)
{
  PyObject *space;
  const char *name;
  int overlay = 0;
  const char *status = "";
  if (!PyArg_ParseTuple(args, "Os|ps", &space, &name, &overlay, &status)) return nullptr;
  void *pointer = PyLong_AsVoidPtr(space);
  if (PyErr_Occurred()) return nullptr;
  select_lpe_viewport(pointer, name, overlay != 0, status);
  Py_RETURN_NONE;
}

static PyObject *lpe_viewport_outputs_func(PyObject *, PyObject *arg)
{
  auto *tree = static_cast<blender::bNodeTree *>(PyLong_AsVoidPtr(arg));
  if (PyErr_Occurred()) return nullptr;
  PyObject *result = PyList_New(0);
  if (!tree) return result;
  tree->ensure_topology_cache();
  string error;
  const auto graph = compile_lpe_graph(*tree, error, true);
  if (!error.empty()) return result;
  for (const auto &output : graph.program->outputs) {
    PyObject *name = PyUnicode_FromString(output.name.c_str());
    PyList_Append(result, name);
    Py_DECREF(name);
  }
  return result;
}

static PyObject *lpe_state_budget_func(PyObject *, PyObject *args)
{
  PyObject *py_tree, *py_scene, *py_layer;
  if (!PyArg_ParseTuple(args, "OOO", &py_tree, &py_scene, &py_layer)) {
    return nullptr;
  }
  const auto *tree = static_cast<blender::bNodeTree *>(PyLong_AsVoidPtr(py_tree));
  const auto *scene = static_cast<blender::Scene *>(PyLong_AsVoidPtr(py_scene));
  const auto *layer = static_cast<blender::ViewLayer *>(PyLong_AsVoidPtr(py_layer));
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!tree || !scene || !layer) {
    PyErr_SetString(PyExc_ValueError, "Expected an LPE tree, scene and view layer");
    return nullptr;
  }
  const auto status = blender::RE_lpe_graph_status(*tree, scene, layer);
  const auto budget_tuple = [](const blender::render::LPEStateBudget &budget) {
    return Py_BuildValue("(iiO)", budget.minimum, budget.unbound_shadows,
                         budget.dynamic_edits ? Py_True : Py_False);
  };
  const blender::render::LPEStateBudget unused{};
  return Py_BuildValue("{s:s,s:i,s:O,s:O,s:O,s:O,s:O,s:N,s:N,s:N,s:N}",
                       "error", status.error.c_str(),
                       "limit", status.limit,
                       "available", status.available ? Py_True : Py_False,
                       "exceeded", status.render_budget_exceeded() ? Py_True : Py_False,
                       "independent_photon", status.independent_photon ? Py_True : Py_False,
                       "independent_light_tracing", status.independent_light_tracing ? Py_True : Py_False,
                       "weak_lights", status.weak_light_entries.empty() ? Py_False : Py_True,
                       "render", budget_tuple(status.render_budget),
                       "photon", budget_tuple(status.independent_photon ? status.caustics_budget : unused),
                       "light_tracing", budget_tuple(status.independent_light_tracing ? status.caustics_budget : unused),
                       "viewport", budget_tuple(status.viewport_budget));
}

static PyObject *lpe_viewport_catalog_func(PyObject *, PyObject *arg)
{
  auto *tree = static_cast<blender::bNodeTree *>(PyLong_AsVoidPtr(arg));
  if (PyErr_Occurred()) return nullptr;
  PyObject *result = PyList_New(0);
  if (!tree) return result;
  for (const auto &[name, cached] : lpe_viewport_catalog(*tree)) {
    PyObject *item = Py_BuildValue("(sO)", name.c_str(), cached ? Py_True : Py_False);
    PyList_Append(result, item);
    Py_DECREF(item);
  }
  return result;
}

/* CPU-backed display for headless IPR regression tests. It exercises the normal
 * display conversion and draw/reset handshake without a graphics context. */
struct ViewportTestDisplayState {
  thread_mutex mutex;
  int2 texture_size = make_int2(0, 0);
  bool full_size = false;
  vector<half4> pixels;
  uint64_t updates = 0;
  uint64_t checksum = 0;
};

class ViewportTestDisplayDriver : public DisplayDriver {
 public:
  std::shared_ptr<ViewportTestDisplayState> state;
  explicit ViewportTestDisplayDriver(std::shared_ptr<ViewportTestDisplayState> state)
      : state(std::move(state)) {}
  void next_tile_begin() override {}
  bool update_begin(const Params &params, int width, int height) override
  {
    state->mutex.lock();
    state->texture_size = make_int2(width, height);
    state->full_size = params.size == state->texture_size;
    state->pixels.resize(size_t(params.size.x) * params.size.y);
    return true;
  }
  void update_end() override
  {
    uint64_t checksum = 14695981039346656037ull;
    for (const half4 &pixel : state->pixels) {
      for (const half value : {pixel.x, pixel.y, pixel.z}) {
        checksum = (checksum ^ uint16_t(value)) * 1099511628211ull;
      }
    }
    state->checksum = checksum;
    ++state->updates;
    state->mutex.unlock();
  }
  half4 *map_texture_buffer() override { return state->pixels.data(); }
  void unmap_texture_buffer() override {}
  void zero() override
  {
    const thread_scoped_lock lock(state->mutex);
    std::fill(state->pixels.begin(), state->pixels.end(), half4{});
  }
  void draw(const Params &) override {}
};

static PyObject *viewport_debug_display_func(PyObject *, PyObject *args)
{
  PyObject *session_arg, *capsule = Py_None, *navigating = Py_None;
  int read_pixels = 0, stop_render = 0, read_status = 0;
  if (!PyArg_ParseTuple(args, "O|OpOpp", &session_arg, &capsule, &read_pixels, &navigating, &stop_render, &read_status)) {
    return nullptr;
  }
  auto *owner = static_cast<BlenderSession *>(PyLong_AsVoidPtr(session_arg));
  if (PyErr_Occurred()) return nullptr;
  if (!BlenderSession::headless || !owner || !owner->session || owner->background) {
    PyErr_SetString(PyExc_RuntimeError, "A headless viewport session is required");
    return nullptr;
  }
  if (stop_render) {
    /* Exercise the stopped render thread while its UI-side session is still alive. */
    Py_BEGIN_ALLOW_THREADS
    owner->session->cancel(true);
    Py_END_ALLOW_THREADS
    Py_RETURN_NONE;
  }
  if (navigating == Py_True || navigating == Py_False) {
    owner->session->set_navigating(navigating == Py_True);
  }
  if (read_status) {
    Py_BEGIN_ALLOW_THREADS
    owner->update_status_progress();
    Py_END_ALLOW_THREADS
    return PyUnicode_FromString(owner->b_engine.text);
  }
  if (capsule == Py_None) {
    auto state = std::make_shared<ViewportTestDisplayState>();
    owner->session->set_display_driver(make_unique<ViewportTestDisplayDriver>(state));
    return PyCapsule_New(new std::shared_ptr<ViewportTestDisplayState>(state),
                         "cycles.viewport_test_display", [](PyObject *capsule) {
      delete static_cast<std::shared_ptr<ViewportTestDisplayState> *>(
          PyCapsule_GetPointer(capsule, "cycles.viewport_test_display"));
    });
  }
  auto *state_ptr = static_cast<std::shared_ptr<ViewportTestDisplayState> *>(
      PyCapsule_GetPointer(capsule, "cycles.viewport_test_display"));
  if (!state_ptr) return nullptr;
  owner->session->draw();
  auto &state = **state_ptr;
  const thread_scoped_lock lock(state.mutex);
  if (read_pixels) {
    const size_t pixels = size_t(state.texture_size.x) * state.texture_size.y;
    return PyBytes_FromStringAndSize(reinterpret_cast<const char *>(state.pixels.data()),
                                     Py_ssize_t(pixels * sizeof(half4)));
  }
  return Py_BuildValue("{s:K,s:K,s:(ii),s:O}", "updates", (unsigned long long)state.updates,
                       "checksum", (unsigned long long)state.checksum,
                       "texture_size", state.texture_size.x, state.texture_size.y,
                       "full_size", state.full_size ? Py_True : Py_False);
}

/* Headless integration tests inspect the real IPR session, not just RNA setters. */
static PyObject *viewport_debug_state_func(PyObject *, PyObject *arg)
{
  auto *owner = static_cast<BlenderSession *>(PyLong_AsVoidPtr(arg));
  if (PyErr_Occurred()) return nullptr;
  if (!BlenderSession::headless || !owner || !owner->session || !owner->scene) {
    PyErr_SetString(PyExc_RuntimeError, "A headless viewport session is required");
    return nullptr;
  }
  const thread_scoped_lock lock(owner->scene->mutex);
  const Film &film = *owner->scene->film;
  auto &progress = owner->session->progress;
  PyObject *result = Py_BuildValue(
      "{s:s,s:s,s:s,s:K,s:i,s:d,s:O,s:O,s:K,s:s}",
      "device", Device::string_from_type(owner->session->params.device.type).c_str(),
      "native_pass", (*Pass::get_type_enum())[int(film.get_display_pass())].c_str(),
      "selected", film.get_lpe_display_output().c_str(),
      "resets", (unsigned long long)owner->viewport_resets,
      "sample", progress.get_current_sample(),
      "progress", progress.get_progress(),
      "update_requested", (owner->b_engine.flag & blender::RE_ENGINE_DO_UPDATE) ? Py_True : Py_False,
      "resample_pending", owner->sync->viewport_pass_resample_pending ? Py_True : Py_False,
      "allocated_bytes", (unsigned long long)owner->session->stats.mem_used,
      "error", progress.get_error_message().c_str());
  PyObject *passes = PyList_New(0);
  for (const Pass *pass : owner->scene->passes) {
    if (!string_startswith(pass->get_name().string(), "__LPE_")) continue;
    PyObject *name = PyUnicode_FromString(pass->get_name().c_str());
    PyList_Append(passes, name);
    Py_DECREF(name);
  }
  PyDict_SetItemString(result, "raw_passes", passes);
  Py_DECREF(passes);
  PyObject *outputs = PyList_New(0);
  if (const auto program = film.get_lpe_program()) {
    for (const auto &output : program->outputs) {
      PyObject *name = PyUnicode_FromString(output.name.c_str());
      PyList_Append(outputs, name);
      Py_DECREF(name);
    }
  }
  PyDict_SetItemString(result, "outputs", outputs);
  Py_DECREF(outputs);
  return result;
}

/* The UI reads a completed host snapshot, never device memory. Do not stall IPR while a
 * scene update or kernel compilation owns the scene lock. */
static PyObject *photon_world_region_func(PyObject *, PyObject *arg)
{
  auto *owner = static_cast<BlenderSession *>(PyLong_AsVoidPtr(arg));
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!owner || !owner->scene) {
    Py_RETURN_NONE;
  }
  const thread_scoped_lock lock(owner->scene->mutex, std::try_to_lock);
  if (!lock) {
    Py_RETURN_NONE;
  }
  const float4 region = owner->scene->dscene.data.background.photon_sun;
  return Py_BuildValue("(ffff)", region.x, region.y, region.z, region.w);
}

static PyObject *query_render_source_func(PyObject *, PyObject *args)
{
  PyObject *scene_ptr, *image_ptr, *user_ptr;
  int index;
  if (!PyArg_ParseTuple(args, "OOiO", &scene_ptr, &image_ptr, &index, &user_ptr)) {
    return nullptr;
  }
  auto *scene = static_cast<blender::Scene *>(PyLong_AsVoidPtr(scene_ptr));
  auto *image = static_cast<blender::Image *>(PyLong_AsVoidPtr(image_ptr));
  auto *user = static_cast<blender::ImageUser *>(PyLong_AsVoidPtr(user_ptr));
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!scene || !image || !user || index < 0) {
    Py_RETURN_NONE;
  }
  blender::RenderResult *result = blender::BKE_image_acquire_renderresult(scene, image);
  PyObject *name = nullptr;
  if (result) {
    /* The image editor prepends Composite or Sequence to the actual render layers. */
    const blender::RenderView *view = result->views.first();
    const bool combined = view && view->ibuf &&
                          (view->ibuf->float_data() || view->ibuf->byte_data());
    const blender::RenderLayer *layer = nullptr;
    if (combined && index == 0) {
      layer = result->layers.is_single() ? result->layers.first() : nullptr;
    }
    else {
      layer = static_cast<const blender::RenderLayer *>(
          blender::BLI_findlink(&result->layers, index - int(combined)));
    }
    const int view_index = blender::BKE_image_is_stereo(image) &&
                                   (user->flag & blender::IMA_SHOW_STEREO) ?
                               user->multiview_eye :
                               user->view;
    const auto *selected = static_cast<const blender::RenderView *>(
        blender::BLI_findlink(&result->views, view_index));
    if (layer && selected) {
      name = Py_BuildValue("(ss)", layer->name, selected->name);
    }
  }
  blender::BKE_image_release_renderresult(scene, image, result);
  if (!name && !PyErr_Occurred()) {
    Py_RETURN_NONE;
  }
  return name;
}

/* The GPU fold and background publisher run outside the UI thread. Copy the native display
 * processor while the scene is available; subsequent pixel transforms need no Blender IDs. */
static constexpr char query_processor_capsule[] = "cycles.query_display_processor";

static void query_display_free(PyObject *capsule)
{
  delete static_cast<blender::ColormanageProcessor *>(
      PyCapsule_GetPointer(capsule, query_processor_capsule));
}

static PyObject *query_display_processor_func(PyObject *, PyObject *arg)
{
  auto *scene = static_cast<blender::Scene *>(PyLong_AsVoidPtr(arg));
  if (!scene || PyErr_Occurred()) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_ValueError, "A scene is required for the query preview");
    }
    return nullptr;
  }
  auto processor = std::make_unique<blender::ColormanageProcessor>(
      blender::ColormanageProcessor::display_processor_new(&scene->view_settings,
                                                           &scene->display_settings));
  PyObject *capsule = PyCapsule_New(processor.get(), query_processor_capsule, query_display_free);
  if (!capsule) {
    return nullptr;
  }
  processor.release();
  float luma[3];
  blender::IMB_colormanagement_get_luminance_coefficients(luma);
  return Py_BuildValue("(N(fff))", capsule, luma[0], luma[1], luma[2]);
}

static PyObject *query_display_apply_func(PyObject *, PyObject *args)
{
  PyObject *capsule, *image;
  if (!PyArg_ParseTuple(args, "OO", &capsule, &image)) {
    return nullptr;
  }
  auto *processor = static_cast<blender::ColormanageProcessor *>(
      PyCapsule_GetPointer(capsule, query_processor_capsule));
  if (!processor) {
    return nullptr;
  }
  Py_buffer buffer;
  if (PyObject_GetBuffer(image, &buffer, PyBUF_C_CONTIGUOUS | PyBUF_WRITABLE | PyBUF_FORMAT) < 0) {
    return nullptr;
  }
  if (buffer.ndim != 3 || buffer.shape[2] != 3 || strcmp(buffer.format, "f") != 0 ||
      buffer.shape[0] > INT_MAX || buffer.shape[1] > INT_MAX)
  {
    PyBuffer_Release(&buffer);
    PyErr_SetString(PyExc_ValueError, "Expected a contiguous float32 RGB image");
    return nullptr;
  }
  Py_BEGIN_ALLOW_THREADS;
  processor->apply(
      static_cast<float *>(buffer.buf), int(buffer.shape[1]), int(buffer.shape[0]), 3, false);
  Py_END_ALLOW_THREADS;
  PyBuffer_Release(&buffer);
  Py_RETURN_NONE;
}

/* The diagnostic process owns a single CPU render and reads back sparse rows after join. */
static PyObject *query_begin_func(PyObject *, PyObject *args)
{
  int total_light = 0;
  if (!PyArg_ParseTuple(args, "|p", &total_light)) {
    return nullptr;
  }
  if (!blender::G.background || lpe_query_active()) {
    PyErr_SetString(PyExc_RuntimeError, "A contribution query needs a separate background worker");
    return nullptr;
  }
  lpe_query_begin(total_light != 0);
  Py_RETURN_NONE;
}

static PyObject *query_pause_func(PyObject *, PyObject *arg)
{
  lpe_query_set_paused(arg == Py_True);
  Py_RETURN_NONE;
}

static PyObject *query_rows(const QueryResults &data)
{
  PyObject *rows = PyList_New(0), *objects = PyDict_New(), *materials = PyDict_New();
  const auto names = [](PyObject *dict, const auto &entries) {
    for (const auto &[id, name] : entries) {
      PyObject *key = PyLong_FromLong(id), *value = PyUnicode_FromString(name.c_str());
      PyDict_SetItem(dict, key, value);
      Py_DECREF(key);
      Py_DECREF(value);
    }
  };
  names(objects, data.objects);
  names(materials, data.materials);
  for (const auto &[key, image] : data.images) {
    PyObject *path = PyTuple_New(key.first.size());
    for (size_t i = 0; i < key.first.size(); ++i) {
      const auto &v = key.first[i];
      PyTuple_SET_ITEM(path, i, Py_BuildValue("(iii)", v[0], v[1], v[2]));
    }
    PyObject *pixels = PyList_New(image.size());
    Py_ssize_t i = 0;
    for (const auto &[point, rgb] : image) {
      PyList_SET_ITEM(pixels, i++, Py_BuildValue("(iiddd)", point[0], point[1], rgb[0], rgb[1], rgb[2]));
    }
    PyObject *row = Py_BuildValue("(NiN)", path, int(key.second), pixels);
    PyList_Append(rows, row);
    Py_DECREF(row);
  }
  return Py_BuildValue("(NNNi)", rows, objects, materials, data.world);
}

static PyObject *query_take_func(PyObject *, PyObject *arg)
{
  return query_rows(lpe_query_take(arg == Py_True));
}

using TicketPtr = std::shared_ptr<QueryTicket>;
static constexpr char query_capsule[] = "cycles.contribution_query";
static void query_ticket_free(PyObject *capsule)
{
  auto *ptr = static_cast<TicketPtr *>(PyCapsule_GetPointer(capsule, query_capsule));
  if (ptr) {
    (*ptr)->cancelled = true;
    delete ptr;
  }
}

static PyObject *photon_viewport_probe(PyObject *, PyObject *owner)
{
  auto *bs = static_cast<BlenderSession *>(PyLong_AsVoidPtr(owner));
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (!bs || bs->background || !bs->session) {
    Py_RETURN_NONE;
  }
  const auto p = bs->session->get_photon_viewport_probe();
  return Py_BuildValue("(IKKKKKffKKKKKKIIIIIidIKK)", p.maps, (unsigned long long)p.emitted,
                       (unsigned long long)p.stored, (unsigned long long)p.sampled,
                       (unsigned long long)p.isolated, (unsigned long long)p.wider_helped,
                       p.radius, p.max_scale, (unsigned long long)p.in_frame,
                       (unsigned long long)p.subpixel, (unsigned long long)p.radius_limited,
                       (unsigned long long)p.pixel_scale_sum, (unsigned long long)p.volume_stored,
                       (unsigned long long)p.device_maps, p.completed, p.requested, p.capacity,
                       p.interval, p.sample_limit, int(p.has_volumes), p.deposit_cv, p.max_emission,
                       (unsigned long long)p.all_emitted, (unsigned long long)p.all_stored);
}

static PyObject *query_gpu_ready(PyObject *, PyObject *owner)
{
  auto *bs = static_cast<BlenderSession *>(PyLong_AsVoidPtr(owner));
  if (PyErr_Occurred()) {
    return nullptr;
  }
  return PyLong_FromLong(int(bs && bs->session ? bs->session->gpu_query_status.load() :
                                                Session::GPUQueryStatus::UNAVAILABLE));
}

static PyObject *query_gpu_input_size(PyObject *, PyObject *owner)
{
  auto *bs = static_cast<BlenderSession *>(PyLong_AsVoidPtr(owner));
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (bs && bs->session) {
    const int2 size = bs->session->gpu_query_input_size.load();
    if (size.x && size.y) {
      return Py_BuildValue("(ii)", size.x, size.y);
    }
  }
  Py_RETURN_NONE;
}

static PyObject *query_gpu_submit(PyObject *, PyObject *args)
{
  PyObject *owner;
  QuerySlice s;
  int total_light = 0;
  unsigned long long stream = 0;
  int last_slice = 0;
  if (!PyArg_ParseTuple(args, "O(ii)(iiii)ii|pKp", &owner, &s.frame_w, &s.frame_h, &s.x, &s.y,
                        &s.w, &s.h, &s.sample, &s.count, &total_light, &stream, &last_slice)) return nullptr;
  s.stream = stream;
  s.last_slice = last_slice != 0;
  s.total_light = total_light != 0;
  if (s.frame_w < 1 || s.frame_h < 1 || s.x < 0 || s.y < 0 || s.w < 1 || s.h < 1 ||
      s.w > s.frame_w - s.x || s.h > s.frame_h - s.y || s.sample < 0 || s.count < 1 ||
      s.count > 4096 || int64_t(s.w)*s.h > 4096 / s.count || s.sample > INT_MAX - s.count) {
    PyErr_SetString(PyExc_ValueError, "Invalid GPU contribution query slice");
    return nullptr;
  }
  auto *bs = static_cast<BlenderSession *>(PyLong_AsVoidPtr(owner));
  if (PyErr_Occurred()) return nullptr;
  if (!bs || !bs->session || (bs->background && !blender::G.background)) Py_RETURN_NONE;
  auto ticket = std::make_shared<QueryTicket>();
  ticket->slice = s;
  auto owner_ticket = std::make_unique<TicketPtr>(ticket);
  PyObject *capsule = PyCapsule_New(owner_ticket.get(), query_capsule, query_ticket_free);
  if (!capsule) return nullptr;
  owner_ticket.release();
  Py_BEGIN_ALLOW_THREADS;
  bs->session->enqueue_query(ticket);
  Py_END_ALLOW_THREADS;
  return capsule;
}

static PyObject *query_gpu_release(PyObject *, PyObject *args)
{
  PyObject *owner;
  unsigned long long stream;
  if (!PyArg_ParseTuple(args, "OK", &owner, &stream)) return nullptr;
  auto *bs = static_cast<BlenderSession *>(PyLong_AsVoidPtr(owner));
  if (PyErr_Occurred()) return nullptr;
  if (bs && bs->session) bs->session->release_query(stream);
  Py_RETURN_NONE;
}

static PyObject *query_gpu_poll(PyObject *, PyObject *args)
{
  PyObject *capsule;
  int with_stats = 0;
  if (!PyArg_ParseTuple(args, "O|p", &capsule, &with_stats)) return nullptr;
  auto *ptr = static_cast<TicketPtr *>(PyCapsule_GetPointer(capsule, query_capsule));
  if (!ptr) return nullptr;
  if (!(*ptr)->finished) Py_RETURN_NONE;
  const auto &out = (*ptr)->result;
  if (with_stats) {
    return Py_BuildValue("(sKnNKK)", out.error.c_str(), (*ptr)->revision, Py_ssize_t(out.bytes),
                         query_rows(out.data), out.photon_builds, out.photon_reuses);
  }
  return Py_BuildValue("(sKnN)", out.error.c_str(), (*ptr)->revision,
                       Py_ssize_t(out.bytes), query_rows(out.data));
}

static PyMethodDef methods[] = {
    {"query_render_source", query_render_source_func, METH_VARARGS, nullptr},
    {"query_display_processor", query_display_processor_func, METH_O, nullptr},
    {"query_display_apply", query_display_apply_func, METH_VARARGS, nullptr},
    {"query_gpu_ready", query_gpu_ready, METH_O, nullptr},
    {"query_gpu_input_size", query_gpu_input_size, METH_O, nullptr},
    {"photon_viewport_probe", photon_viewport_probe, METH_O, nullptr},
    {"photon_device_memory", photon_device_memory_func, METH_VARARGS, nullptr},
    {"query_gpu_submit", query_gpu_submit, METH_VARARGS, nullptr},
    {"query_gpu_poll", query_gpu_poll, METH_VARARGS, nullptr},
    {"query_gpu_release", query_gpu_release, METH_VARARGS, nullptr},
    {"query_begin", query_begin_func, METH_VARARGS, nullptr},
    {"query_take", query_take_func, METH_O, nullptr},
    {"query_pause", query_pause_func, METH_O, nullptr},
    {"photon_world_region", photon_world_region_func, METH_O, ""},
    {"viewport_debug_display", viewport_debug_display_func, METH_VARARGS, ""},
    {"viewport_debug_state", viewport_debug_state_func, METH_O, ""},
    {"lpe_viewport_catalog", lpe_viewport_catalog_func, METH_O, ""},
    {"lpe_state_budget", lpe_state_budget_func, METH_VARARGS, ""},
    {"lpe_viewport_select", lpe_viewport_select_func, METH_VARARGS, ""},
    {"lpe_viewport_outputs", lpe_viewport_outputs_func, METH_O, ""},
    {"configure_lpe_controls", configure_lpe_controls_func, METH_O, ""},
    {"init", init_func, METH_VARARGS, ""},
    {"exit", exit_func, METH_VARARGS, ""},
    {"create", create_func, METH_VARARGS, ""},
    {"free", free_func, METH_O, ""},
    {"render", render_func, METH_VARARGS, ""},
    {"render_frame_finish", render_frame_finish_func, METH_VARARGS, ""},
    {"draw", draw_func, METH_VARARGS, ""},
    {"bake", bake_func, METH_VARARGS, ""},
    {"view_draw", view_draw_func, METH_VARARGS, ""},
    {"view_pause", view_pause_func, METH_VARARGS, ""},
    {"sync", sync_func, METH_VARARGS, ""},
    {"reset", reset_func, METH_VARARGS, ""},
#ifdef WITH_OSL
    {"osl_compile", osl_compile_func, METH_VARARGS, ""},
#endif
    {"available_devices", available_devices_func, METH_VARARGS, ""},
    {"prewarm_optix_cache", prewarm_optix_cache_func, METH_VARARGS, ""},
    {"system_info", system_info_func, METH_NOARGS, ""},

    /* Standalone denoising */
    {"denoise", (PyCFunction)denoise_func, METH_VARARGS | METH_KEYWORDS, ""},
    {"merge", (PyCFunction)merge_func, METH_VARARGS | METH_KEYWORDS, ""},

    /* Debugging routines */
    {"debug_flags_update", debug_flags_update_func, METH_VARARGS, ""},
    {"debug_flags_reset", debug_flags_reset_func, METH_NOARGS, ""},

    /* Statistics. */
    {"enable_print_stats", enable_print_stats_func, METH_NOARGS, ""},

    /* Compute Device selection */
    {"get_device_types", get_device_types_func, METH_VARARGS, ""},
    {"set_device_override", set_device_override_func, METH_O, ""},

    /* Texture cache */
    {"maketx", (PyCFunction)maketx_func, METH_VARARGS | METH_KEYWORDS, ""},

    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static struct PyModuleDef module = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "_cycles",
    /*m_doc*/ "Blender cycles render integration",
    /*m_size*/ -1,
    /*m_methods*/ methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

CCL_NAMESPACE_END

void *blender::CCL_python_module_init()
{
  PyObject *mod = PyModule_Create(&ccl::module);

#ifdef WITH_OSL
  /* TODO(sergey): This gives us library we've been linking against.
   *               In theory with dynamic OSL library it might not be
   *               accurate, but there's nothing in OSL API which we
   *               might use to get version in runtime.
   */
  const int curversion = OSL_LIBRARY_VERSION_CODE;
  PyModule_AddObjectRef(mod, "with_osl", Py_True);
  PyModule_AddObject(
      mod,
      "osl_version",
      Py_BuildValue("(iii)", curversion / 10000, (curversion / 100) % 100, curversion % 100));
  PyModule_AddObject(
      mod,
      "osl_version_string",
      PyUnicode_FromFormat(
          "%2d, %2d, %2d", curversion / 10000, (curversion / 100) % 100, curversion % 100));
#else
  PyModule_AddObjectRef(mod, "with_osl", Py_False);
  PyModule_AddStringConstant(mod, "osl_version", "unknown");
  PyModule_AddStringConstant(mod, "osl_version_string", "unknown");
#endif

  if (ccl::guiding_supported()) {
    PyModule_AddObjectRef(mod, "with_path_guiding", Py_True);
  }
  else {
    PyModule_AddObjectRef(mod, "with_path_guiding", Py_False);
  }

#ifdef WITH_EMBREE
  PyModule_AddObjectRef(mod, "with_embree", Py_True);
#else  /* WITH_EMBREE */
  PyModule_AddObjectRef(mod, "with_embree", Py_False);
#endif /* WITH_EMBREE */

#ifdef WITH_EMBREE_GPU
  PyModule_AddObjectRef(mod, "with_embree_gpu", Py_True);
#else  /* WITH_EMBREE_GPU */
  PyModule_AddObjectRef(mod, "with_embree_gpu", Py_False);
#endif /* WITH_EMBREE_GPU */

  if (ccl::openimagedenoise_supported()) {
    PyModule_AddObjectRef(mod, "with_openimagedenoise", Py_True);
  }
  else {
    PyModule_AddObjectRef(mod, "with_openimagedenoise", Py_False);
  }

#ifdef WITH_DLSS
  PyModule_AddObjectRef(mod, "with_dlss", Py_True);
#else
  PyModule_AddObjectRef(mod, "with_dlss", Py_False);
#endif

#ifdef WITH_CYCLES_DEBUG
  PyModule_AddObjectRef(mod, "with_debug", Py_True);
#else  /* WITH_CYCLES_DEBUG */
  PyModule_AddObjectRef(mod, "with_debug", Py_False);
#endif /* WITH_CYCLES_DEBUG */

  return (void *)mod;
}
