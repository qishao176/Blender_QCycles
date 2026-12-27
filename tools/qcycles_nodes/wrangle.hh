/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* An original scalar Point language. No host callbacks, generated native code or external runtime.
 */
#include "QX_wire.hh"
#include <array>
#include <charconv>
#include <cmath>
#include <string>
#include <string_view>
#include <vector>

namespace wrangle {
struct Token {
  int slot = -1;
  float number = 0;

  float read(const float *values) const
  {
    return slot < 0 ? number : values[slot];
  }
};
struct Statement {
  int target;
  char assignment, op;
  Token lhs, rhs;
};

struct Compiler {
  std::string_view input;
  std::string column;

  void skip()
  {
    while (!input.empty() && (input.front() == ' ' || input.front() == '\r' ||
                              input.front() == '\t' || input.front() == '\n'))
    {
      input.remove_prefix(1);
    }
  }
  bool consume(std::string_view token)
  {
    skip();
    if (input.substr(0, token.size()) != token) {
      return false;
    }
    input.remove_prefix(token.size());
    return true;
  }
  int variable()
  {
    constexpr std::string_view slots[] = {
        "@P.x", "@P.y", "@P.z", "", "@ptnum", "@offset.x", "@offset.y", "@offset.z"};
    for (int i = 0; i < 8; ++i) {
      if (!slots[i].empty() && consume(slots[i])) {
        return i;
      }
    }
    return !column.empty() && consume(column) ? 3 : -1;
  }
  bool operand(Token &token)
  {
    token.slot = variable();
    if (token.slot >= 0) {
      return true;
    }
    skip();
    const char *start = input.data();
    const auto result = std::from_chars(start, start + input.size(), token.number);
    if (result.ec != std::errc() || !std::isfinite(token.number)) {
      return false;
    }
    input.remove_prefix(result.ptr - start);
    return true;
  }
  bool compile(std::vector<Statement> &code)
  {
    skip();
    while (!input.empty()) {
      Statement s{};
      s.target = variable();
      if (s.target < 0 || s.target > 3 || code.size() >= 64) {
        return false;
      }
      s.assignment = consume("+=") ? '+' :
                     consume("-=") ? '-' :
                     consume("*=") ? '*' :
                     consume("=")  ? '=' :
                                     0;
      if (!s.assignment || !operand(s.lhs)) {
        return false;
      }
      s.op = consume("+") ? '+' : consume("-") ? '-' : consume("*") ? '*' : consume("/") ? '/' : 0;
      if ((s.op && !operand(s.rhs)) || !consume(";")) {
        return false;
      }
      code.push_back(s);
      skip();
    }
    return !code.empty();
  }
};

inline float combine(float a, char op, float b)
{
  switch (op) {
    case '+':
      return a + b;
    case '-':
      return a - b;
    case '*':
      return a * b;
    case '/':
      return a / b;
    case '=':
      return b;
    default:
      return a;
  }
}

struct Program {
  std::string source, attribute;
  std::vector<Statement> code;
};

inline void execute(const qx_wire::Task &t,
                    qx_wire::Reply &reply,
                    const float *input,
                    float *output,
                    const uint8_t *selection)
{
  /* Sequential package lane, immutable compiled entries, no shared per-node registers.
   * Compare the exact bytes so hash collisions cannot alias two different programs. */
  static std::array<Program, 8> cache;
  static uint64_t compilations = 0;
  const std::string source(t.source, t.source_size);
  const std::string name(t.attribute);
  if (name == "P" || name == "ptnum" || name == "offset" ||
      name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789") !=
          std::string::npos)
  {
    reply.status = qx_wire::InvalidProgram;
    return;
  }
  const Program *program = nullptr;
  for (const auto &entry : cache) {
    if (!entry.code.empty() && entry.source == source && entry.attribute == name) {
      program = &entry;
      break;
    }
  }
  if (!program) {
    Program candidate{source, name, {}};
    Compiler compiler{source, name.empty() ? "" : "@" + name};
    if (!compiler.compile(candidate.code)) {
      reply.status = qx_wire::InvalidProgram;
      return;
    }
    auto &entry = cache[compilations++ % cache.size()];
    entry = std::move(candidate);
    program = &entry;
  }
  reply.compilations = compilations;
  for (size_t i = 0; i < t.count; ++i) {
    if (!selection[i]) {
      continue;
    }
    const size_t pos = 3 * i;
    float v[] = {input[pos],
                 input[pos + 1],
                 input[pos + 2],
                 t.column ? input[3 * t.count + i] : 0.0f,
                 float(i),
                 t.offset[0],
                 t.offset[1],
                 t.offset[2]};
    for (const Statement &s : program->code) {
      const float x = combine(s.lhs.read(v), s.op, s.rhs.read(v));
      v[s.target] = combine(v[s.target], s.assignment, x);
      if (!std::isfinite(v[s.target])) {
        reply.status = qx_wire::ComputationFailed;
        return;
      }
    }
    for (int j = 0; j < 3; j++) {
      output[pos + j] = v[j];
    }
    if (t.column) {
      output[3 * t.count + i] = v[3];
    }
  }
}
}  // namespace wrangle
