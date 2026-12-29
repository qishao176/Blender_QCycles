/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstddef>
#include <cstdint>

/* Wire v1, little endian. No compiler, DLL ABI or Blender headers required by peers.
 * Handles are capabilities duplicated into one Windows process, never addresses.
 * Task and response are separate sections. Events delimit exclusive ownership. */
namespace qx_wire {
constexpr uint32_t magic = 0x31584e51;
constexpr uint32_t version = 1;
/* The native mesh API indexes elements with a signed int. Image axes are
 * additionally checked against the compositor's native allocation limits. */
constexpr uint32_t max_points = 0x7fffffff;
constexpr uint32_t max_program = 65536;
constexpr uint32_t guard_size = 64; /* Host-owned trailer, outside advertised output. */
enum : uint32_t {
  Hello = 1,
  ColorBatch = 3,
  ColorBatchGPU = 4,
  MeshBatch = 5,
  LayersBatch = 6,
  LayersBatchGPU = 7,
  SocketBatch = 8,
  SocketBatchGPU = 9,
  DescribeOutput = 10,
  FillOutput = 11
};
enum : uint32_t {
  Ok = 0,
  CpuOom,
  GpuOom,
  InvalidProgram,
  Unsupported,
  ComputationFailed,
  MappingFailed
};
/* ColorBatch and ColorBatchGPU: Header.reserved = width (echoed), Task.reserved = height,
 * offset[0] = single factor, offset[1:3] = optional X/Y pixel offsets.
 * ColorBatchGPU requests Worker GPU compute, still with host memory transport.
 * A retryable GPU error must leave all Reply layout fields zero.
 * column = 0 for image or 1 for single color.
 * Input and output are tightly packed linear premultiplied float RGBA.
 * Reply.format must match the shape, including for a one-pixel texture. */
enum : uint32_t {
  ImageRGBA = 2,
  SingleRGBA = 3,
  MeshColumns = 4,
  LayersRGBA = 5,
  SocketPlanes = 6
};
/* LayersBatch[GPU] reuses the ColorBatch dimensions and single factor.
 * Each bit of Task.column describes one single element instead of a full plane.
 * Planes are densely packed in the order below. Offsets are in floats, never bytes.
 * Reply.format echoes LayersRGBA | (Task.column << 8), including for 1x1 textures. */
constexpr uint32_t layer_channels[] = {
    4, 4, 1, 1, 3, 1}; /* Image, Overlay, Mask, Value, Vector, Depth. */
constexpr uint32_t layer_count = 6;
constexpr uint32_t all_singles = (1u << layer_count) - 1;
struct LayersShape {
  uint64_t offsets[layer_count] = {};
  uint64_t floats = 0;
};
inline LayersShape layers_shape(const uint64_t count, const uint32_t singles)
{
  LayersShape shape;
  if (!count || count > max_points || singles > all_singles ||
      (singles == all_singles && count != 1))
  {
    return shape;
  }
  for (uint32_t i = 0; i < layer_count; i++) {
    shape.offsets[i] = shape.floats;
    shape.floats += layer_channels[i] * ((singles & (1u << i)) ? 1 : count);
  }
  return shape;
}
/* MeshBatch: Header.reserved echoes the domain. Task.reserved and Task.column
 * are input and output float counts per element. Input starts with MeshSchema,
 * then contiguous columns (xyz interleaved within vectors), then selection bytes.
 * Only Point has an implicit leading position column. Output omits the schema,
 * read-only reference columns and selection. Detail uses one float4 in/out. */
enum : uint32_t { MeshPoint = 1, MeshFace = 2, MeshCorner = 3, MeshDetail = 4 };
constexpr uint32_t max_columns = 8;
struct MeshColumn {
  char name[64];
  uint32_t width, reference;
};
struct MeshSchema {
  uint32_t domain, columns;
  MeshColumn bindings[max_columns];
};
static_assert(sizeof(MeshSchema) == 584);

struct MeshShape {
  uint32_t input = 0, output = 0;
};
inline MeshShape mesh_shape(const MeshSchema &schema)
{
  if (schema.domain == MeshDetail && schema.columns == 0) {
    return {4, 4};
  }
  if (schema.domain < MeshPoint || schema.domain > MeshCorner || schema.columns > max_columns) {
    return {};
  }
  MeshShape shape = schema.domain == MeshPoint ? MeshShape{3, 3} : MeshShape{};
  for (uint32_t i = 0; i < schema.columns; i++) {
    const MeshColumn &col = schema.bindings[i];
    if ((col.width != 1 && col.width != 3) || col.reference > 1 || !col.name[0] || col.name[63]) {
      return {};
    }
    shape.input += col.width;
    if (!col.reference) {
      shape.output += col.width;
    }
  }
  return shape;
}

/* Socket schema v1. Task.column descriptors start the read-only section.
 * Offsets are bytes in the section selected by access. The host fixes both
 * layouts. Data is packed f32, vectors and colors interleaved within each plane.
 * access=1 input, 2 requested output, 0 unused output (offset=count=0).
 * Reply.count is the total output float count, stride=4, format=SocketPlanes. */
enum : uint32_t { Scalar = 1, Vec3 = 3, RGBA = 4, Positions = 5, Private = 6 };
enum : uint32_t { Single = 0, ImagePlane = 1, MeshVertices = 2 };
/* curve_2d_v1 appends a read-only "$curve" Vec3 plane. Each anchor contributes
 * three vectors in native order: left handle, anchor, right handle. */
enum : uint32_t { BezierOpen = 3, BezierCyclic = 4 };
/* curve_splines_v1 uses BezierSplines for $curve and adds read-only Scalar planes:
 * $splines (signed anchor counts, negative for cyclic) and $radius (one per anchor). */
enum : uint32_t { BezierSplines = 9, SplineSizes = 10, BezierRadii = 11 };
/* preview_mesh_inputs_v1: secondary triangle meshes have independent vertex counts.
 * Each has a matching read-only int32[3] plane after the declared sockets, in input
 * order, with the same id. Both planes have access=offset=count=0 when absent.
 * Task.count, Task.triangles, fields and output belong to the primary mesh. */
enum : uint32_t { TriangleIndices = 7 };
enum : uint32_t { AuxiliaryVertices = 5, AuxiliaryTriangles = 6 };
/* surface_preview_v1. The triangle trailer indexes primary corners. Each
 * $corners tuple is (vertex, edge, face). $time is (frame, fps, reserved).
 * Edge inputs use one f32 per edge, booleans are 0 or 1. $split is an edge
 * mask, and the geometry result contains one position per original corner. */
enum : uint32_t { EdgeScalar = 8, EdgeBoolean = 9, CornerIndices = 10 };
enum : uint32_t { SurfaceEdges = 7, SurfaceCorners = 8 };
/* simulation_zone_v1: read-only $simulation, Single. Use memcpy for unaligned
 * planes. Context includes group, object and all repeat parents. Identity is
 * session-local, not a persistent cache key. Negative IDs mean absent. */
enum : uint32_t { SimulationInfo = 11 };
struct SimulationSample {
  uint64_t context[2];
  float frame, fps;
  int32_t node, zone, iteration;
  uint32_t scene;
};
static_assert(sizeof(SimulationSample) == 40);
/* Opt-in variable output. DescribeOutput writes only these six words. FillOutput
 * uses the same generation/request, no input handle, Task.count = exact bytes.
 * Mesh layout: float3 positions, int2 edges, i32 offsets (faces+1), i32 corner
 * vertices, i32 corner edges, then declared attributes in manifest order.
 * Points use positions + columns. Canvas uses float RGBA.
 * Curves: points positions, edges+1 signed offsets, edges signed spline types,
 * then point/curve columns. Instances: points column-major 4x4 transforms,
 * points signed host reference indices, then instance columns. No addresses. */
enum : uint32_t { NewMesh = 12, NewPoints = 13, CanvasRGBA = 14, NewCurves = 15, NewInstances = 16 };
enum : uint32_t { Int32 = 12, Boolean = 13, EdgePairs = 14, FaceStarts = 15,
                  VertexIndices = 16, EdgeIndices = 17, ImageInfo = 18, Utf8 = 19, MenuIndex = 20,
                  CurveStarts = 21, CurveTypes = 22, ReferenceIndices = 23, InstanceTransforms = 24 };
enum : uint32_t { PointData = 15, EdgeData = 16, FaceData = 17, CornerData = 18,
                  CurveData = 19, InstanceData = 20, KnotData = 21 };
/* Single parameters. Int32 is signed, Boolean is 0/1, MenuIndex is a
 * declared stable item ID. Utf8 is a zero-padded native socket snapshot. */
constexpr uint32_t text_stride = 1024;
struct OutputShape {
  uint32_t kind, points, edges, faces, corners, reserved;
};
struct ImageDomain {
  uint32_t width, height;
  int32_t x, y;
};
static_assert(sizeof(OutputShape) == 24 && sizeof(ImageDomain) == 16);
struct SocketPlane {
  char id[40];
  uint32_t type, shape, access, stride;
  uint64_t offset, count;
};
static_assert(sizeof(SocketPlane) == 72 && offsetof(SocketPlane, offset) == 56);

/* Single, stride 32. Use memcpy, as a preceding f32 plane may not align u64.
 * The package owns the immutable payload until the host signals release_event.
 * The ticket identifies a requested output plane, never a pointer or OS handle. */
struct Ticket {
  uint64_t generation, request, plane, bytes;
};
static_assert(sizeof(Ticket) == 32);

struct Header {
  uint32_t signature, protocol, opcode, reserved;
  uint64_t generation, request;
};
struct Task {
  Header header;
  uint64_t input, output, count;
  uint32_t column, source_size;
  float offset[3];
  uint32_t reserved;
  char package[64], effect[64];
  uint64_t release_event;
  /* Mesh preview only. Zero outside a user-started viewport session.
   * The read-only input may end in triangles * 3 little endian vertex indices. */
  uint64_t session, tick, triangles;
  char reserved_bytes[32];
  char source[max_program];
};
struct Reply {
  Header header;
  uint64_t offset, bytes, count;
  uint32_t stride, format, access, status;
  uint64_t compilations;
  char package[64];
  /* On Ok, "WARNING " followed by a printable ASCII message reports a recoverable
   * condition. The complete output contract still applies. */
  char diagnostic[256];
};
static_assert(sizeof(Header) == 32 && sizeof(Task) == 65808 && offsetof(Task, source) == 272 &&
              sizeof(Reply) == 400);
inline bool valid_range(uint64_t offset, uint64_t count, uint64_t stride, uint64_t capacity)
{
  return offset <= capacity && stride > 0 && count <= (capacity - offset) / stride;
}
}  // namespace qx_wire
