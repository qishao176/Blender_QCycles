/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "QX_wire.hh"

/* Windows x64 debugging sidecar. The record is followed by a Task with all
 * transport handles cleared, then the exact immutable input section. */
namespace qx_capture {
constexpr uint64_t signature = 0x31504143584e5155ull;
constexpr uint64_t limit = 512ull << 20;
struct Record {
  uint64_t magic;
  uint64_t input_bytes, output_bytes;
  double frame;
  uint32_t has_candidate, timeout_ms;
  uint64_t digest, input_digest;
  qx_wire::OutputShape shape;
  char error[384];
};
static_assert(sizeof(Record) == 464);

/* Diagnostic comparison only. No authenticity or uniqueness guarantee. */
inline uint64_t fingerprint(const void *data, uint64_t bytes)
{
  uint64_t value = 14695981039346656037ull;
  const auto *p = static_cast<const uint8_t *>(data);
  for (uint64_t i = 0; i < bytes; i++) {
    value = (value ^ p[i]) * 1099511628211ull;
  }
  return value;
}
}  // namespace qx_capture
