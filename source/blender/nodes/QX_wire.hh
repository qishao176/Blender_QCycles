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
constexpr uint32_t max_points = 10000000;
constexpr uint32_t max_program = 65536;
constexpr uint32_t guard_size = 64; /* Host-owned trailer, outside advertised output. */
enum : uint32_t { Hello = 1, Execute = 2, ColorBatch = 3, ColorBatchGPU = 4 };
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
enum : uint32_t { PointColumns = 1, ImageRGBA = 2, SingleRGBA = 3 };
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
  char package[64], effect[64], attribute[64];
  char source[max_program];
};
struct Reply {
  Header header;
  uint64_t offset, bytes, count;
  uint32_t stride, format, access, status;
  uint64_t compilations;
  char package[64];
  char diagnostic[256];
};
static_assert(sizeof(Header) == 32 && offsetof(Task, source) == 272 && sizeof(Reply) == 400);
/* Input = positions (xyz f32), optional f32 column, then count selection bytes.
 * Output = positions, optional column. Reply describes exactly this whole payload. */
inline bool valid_range(uint64_t offset, uint64_t count, uint64_t stride, uint64_t capacity)
{
  return offset <= capacity && stride > 0 && count <= (capacity - offset) / stride;
}
}  // namespace qx_wire
