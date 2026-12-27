/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Original, bounded mesh expression language. No generated native code or host calls. */
#include "QX_wire.hh"

#include <array>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

namespace wrangle {

/* Registers 0..2: Point position or Detail counts. 3: Detail value. 4: element index.
 * 5..7: offset. Three lanes per binding follow, reused for the Detail vector. */
constexpr int column_slot(uint32_t i)
{
  return 8 + 3 * int(i);
}
constexpr int inputs = column_slot(qx_wire::max_columns);
constexpr int max_ops = 512;
constexpr int max_statements = 64;
constexpr int max_locals = 16;
constexpr int max_depth = 32;

enum class Op {
  Number, Copy, Add, Sub, Mul, Div, Negate, Sin, Cos, Sqrt, Abs, Floor, Ceil, Min, Max
};

struct Instruction {
  Op op;
  int dst, a, b, line;
  float number;
};

struct Program {
  std::string source;
  qx_wire::MeshSchema layout; /* Domain 0 identifies the legacy Point protocol. */
  std::vector<Instruction> code;
};

/* Scalar operands broadcast by referencing the same register in all three lanes.
 * Only the compiler creates register indices. There is no indexing operation in the language. */
struct Value {
  int reg[3];
  int width;

  Value(int x = 0) : reg{x, x, x}, width(1) {}
  Value(int x, int y, int z) : reg{x, y, z}, width(3) {}
};

struct Error {
  const char *reason;
};

class Compiler {
  Program &program;
  std::string_view input;
  int statement_line = 1;
  std::vector<std::pair<std::string_view, Value>> locals;

  void skip()
  {
    while (!input.empty()) {
      if (input.substr(0, 2) == "//") {
        while (!input.empty() && input.front() != '\n') {
          input.remove_prefix(1);
        }
      }
      else if (input.substr(0, 2) == "/*") {
        input.remove_prefix(2);
        while (input.substr(0, 2) != "*/") {
          if (input.empty()) {
            throw Error{"unfinished comment"};
          }
          line += input.front() == '\n';
          input.remove_prefix(1);
        }
        input.remove_prefix(2);
      }
      else if (input.front() == ' ' || input.front() == '\r' || input.front() == '\n' ||
               input.front() == '\t')
      {
        line += input.front() == '\n';
        input.remove_prefix(1);
      }
      else {
        break;
      }
    }
  }

  bool take(std::string_view token)
  {
    skip();
    if (input.substr(0, token.size()) != token) {
      return false;
    }
    input.remove_prefix(token.size());
    return true;
  }

  void expect(std::string_view token, const char *message)
  {
    if (!take(token)) {
      throw Error{message};
    }
  }

  std::string_view identifier(bool attribute = false)
  {
    skip();
    const auto length = input.substr(0, input.find_first_not_of(identifier_chars)).size();
    const bool reference = attribute && program.layout.domain && input.substr(0, 4) == "ref_";
    if (!length || length >= (reference ? 68u : 64u) ||
        (!attribute && input.front() >= '0' && input.front() <= '9'))
    {
      throw Error{"expected identifier"};
    }
    const auto name = input.substr(0, length);
    input.remove_prefix(length);
    return name;
  }

  /* Each instruction may introduce one temporary, always above the input registers. */
  int emit(Op op, int a = 0, int b = 0, int dst = -1, float number = 0.0f)
  {
    if (program.code.size() >= max_ops) {
      throw Error{"instruction limit exceeded"};
    }
    if (dst < 0) {
      dst = inputs + int(program.code.size());
    }
    program.code.push_back({op, dst, a, b, statement_line, number});
    return dst;
  }

  Value apply(Op op, Value a, Value b = {})
  {
    const int x = emit(op, a.reg[0], b.reg[0]);
    if (a.width == 1 && b.width == 1) {
      return x;
    }
    return {x, emit(op, a.reg[1], b.reg[1]), emit(op, a.reg[2], b.reg[2])};
  }

  Value variable(std::string_view name, bool write)
  {
    if (name == "@" || name == "f@" || name == "v@") {
      const auto attr = identifier(true);
      const auto &layout = program.layout;
      const bool legacy = layout.domain == 0;
      const bool point = legacy || layout.domain == qx_wire::MeshPoint;
      if (attr == "P" && point && name != "f@") {
        return {0, 1, 2};
      }
      if (!write && attr == "offset" && name != "f@") {
        return {5, 6, 7};
      }
      if (attr == "ptnum" || (!legacy && (attr == "primnum" || attr == "vtxnum"))) {
        if (!(point && attr == "ptnum") &&
            !(layout.domain == qx_wire::MeshFace && attr == "primnum") &&
            !(layout.domain == qx_wire::MeshCorner && attr == "vtxnum"))
        {
          throw Error{"index unavailable on this domain"};
        }
        if (write || name != "@") {
          throw Error{"expected a read-only untyped domain index"};
        }
        return 4;
      }
      if (layout.domain == qx_wire::MeshDetail) {
        if (attr == "value" && name != "v@") {
          return 3;
        }
        if (attr == "vector" && name != "f@") {
          return {8, 9, 10};
        }
        if (!write && name == "@" && (attr == "numpt" || attr == "numprim" || attr == "numvtx")) {
          return attr == "numpt" ? 0 : attr == "numprim" ? 1 : 2;
        }
      }
      const bool reference = !legacy && attr.substr(0, 4) == "ref_";
      const auto key = reference ? attr.substr(4) : attr;
      for (uint32_t i = 0; i < layout.columns; i++) {
        const auto &column = layout.bindings[i];
        if (bool(column.reference) != reference || key != column.name) {
          continue;
        }
        if (write && reference) {
          throw Error{"reference attribute is read-only"};
        }
        if ((column.width == 1 && name == "v@") || (column.width == 3 && name == "f@")) {
          throw Error{"incompatible attribute width"};
        }
        const int slot = column_slot(i);
        return column.width == 1 ? Value(slot) : Value(slot, slot + 1, slot + 2);
      }
      throw Error{"unknown, read-only or incompatible attribute"};
    }
    for (const auto &item : locals) {
      if (item.first == name) {
        return item.second;
      }
    }
    throw Error{"unknown local"};
  }

  std::string_view symbol()
  {
    for (const auto tag : {"@", "f@", "v@"}) {
      if (take(tag)) {
        return tag;
      }
    }
    return identifier();
  }

  Value component(Value value)
  {
    if (!take(".")) {
      return value;
    }
    const auto member = identifier();
    const auto index = std::string_view("xyz").find(member);
    if (member.size() != 1 || index == std::string_view::npos || value.width != 3) {
      throw Error{"expected a vector component x, y or z"};
    }
    return value.reg[index];
  }

  Value call(std::string_view name, int depth)
  {
    Value args[3];
    int count = 0;
    do {
      if (count == 3) {
        throw Error{"too many arguments"};
      }
      args[count++] = expression(depth + 1);
    } while (take(","));
    expect(")", "expected closing parenthesis");
    const Value a = args[0], b = args[1], c = args[2];
    if (name == "set" && count == 3 && a.width == 1 && b.width == 1 && c.width == 1) {
      return {a.reg[0], b.reg[0], c.reg[0]};
    }
    if ((name == "length" && count == 1 && a.width == 3) ||
        (name == "dot" && count == 2 && a.width == 3 && b.width == 3))
    {
      const Value product = apply(Op::Mul, a, count == 1 ? a : b);
      const int xy = emit(Op::Add, product.reg[0], product.reg[1]);
      const int xyz = emit(Op::Add, xy, product.reg[2]);
      return count == 1 ? emit(Op::Sqrt, xyz) : xyz;
    }
    if (count == 1) {
      static constexpr std::pair<std::string_view, Op> functions[] = {
          {"sin", Op::Sin}, {"cos", Op::Cos}, {"sqrt", Op::Sqrt},
          {"abs", Op::Abs}, {"floor", Op::Floor}, {"ceil", Op::Ceil}};
      for (const auto &function : functions) {
        if (name == function.first) {
          return apply(function.second, a);
        }
      }
    }
    if (count == 2 && (name == "min" || name == "max")) {
      return apply(name == "min" ? Op::Min : Op::Max, a, b);
    }
    if (count == 3 && name == "clamp") {
      return apply(Op::Min, apply(Op::Max, a, b), c);
    }
    if (count == 3 && name == "lerp") {
      return apply(Op::Add, a, apply(Op::Mul, apply(Op::Sub, b, a), c));
    }
    throw Error{"unknown function or incompatible arguments"};
  }

  Value expression(int depth, int precedence = 0)
  {
    if (depth >= max_depth) {
      throw Error{"expression nesting limit exceeded"};
    }
    Value result;
    if (take("(")) {
      result = expression(depth + 1);
      expect(")", "expected closing parenthesis");
    }
    else if (take("-")) {
      result = apply(Op::Negate, expression(depth + 1, 3));
    }
    else if (take("+")) {
      result = expression(depth + 1, 3);
    }
    else if (!input.empty() && (input.front() == '.' ||
                                (input.front() >= '0' && input.front() <= '9')))
    {
      float number;
      const char *begin = input.data();
      const auto parsed = std::from_chars(begin, begin + input.size(), number);
      if (parsed.ec != std::errc() || !std::isfinite(number)) {
        throw Error{"invalid numeric literal"};
      }
      input.remove_prefix(parsed.ptr - begin);
      result = emit(Op::Number, 0, 0, -1, number);
    }
    else {
      const auto name = symbol();
      result = take("(") ? call(name, depth) : variable(name, false);
    }
    result = component(result);

    while (true) {
      skip();
      if (input.empty()) {
        break;
      }
      const char op = input.front();
      const int level = (op == '+' || op == '-') ? 1 : (op == '*' || op == '/') ? 2 : 0;
      if (level <= precedence) {
        break;
      }
      input.remove_prefix(1);
      const Value rhs = expression(depth + 1, level);
      result = apply(op == '+' ? Op::Add : op == '-' ? Op::Sub : op == '*' ? Op::Mul : Op::Div,
                     result, rhs);
    }
    return result;
  }

  void statement()
  {
    statement_line = line;
    const auto first = symbol();
    const bool declaration = first == "float" || first == "vector";
    std::string_view local;
    Value target;
    if (declaration) {
      local = identifier();
      if (locals.size() >= max_locals || local == "float" || local == "vector") {
        throw Error{"invalid local or too many locals"};
      }
      for (const auto &item : locals) {
        if (item.first == local) {
          throw Error{"duplicate local"};
        }
      }
      target = first == "vector" ? Value(0, 0, 0) : Value();
    }
    else {
      target = component(variable(first, true));
    }
    Op assignment = Op::Copy;
    if (!declaration) {
      assignment = take("+=") ? Op::Add : take("-=") ? Op::Sub :
                   take("*=") ? Op::Mul : take("/=") ? Op::Div : Op::Copy;
    }
    if (assignment == Op::Copy) {
      expect("=", "expected assignment");
    }
    Value rhs = expression(0);
    if (target.width == 1 && rhs.width != 1) {
      throw Error{"cannot assign vector to scalar"};
    }
    expect(";", "expected semicolon");
    if (assignment != Op::Copy) {
      rhs = apply(assignment, target, rhs);
    }
    /* Snapshot all RHS lanes before writing any of them (including swaps). */
    if (!declaration && target.width == 3 && assignment == Op::Copy) {
      rhs = apply(Op::Copy, rhs);
    }
    for (int i = 0; i < target.width; ++i) {
      target.reg[i] = emit(Op::Copy, rhs.reg[i], 0, declaration ? -1 : target.reg[i]);
    }
    if (declaration) {
      if (target.width == 1) {
        target = Value(target.reg[0]);
      }
      locals.emplace_back(local, target);
    }
  }

 public:
  static constexpr std::string_view identifier_chars =
      "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789";
  int line = 1;

  explicit Compiler(Program &p) : program(p), input(p.source) {}

  void compile()
  {
    int count = 0;
    skip();
    while (!input.empty()) {
      if (++count > max_statements) {
        throw Error{"statement limit exceeded"};
      }
      statement();
      skip();
    }
    if (!count) {
      throw Error{"empty program"};
    }
  }
};

inline float evaluate(const Instruction &s, const float *v)
{
  const float a = v[s.a], b = v[s.b];
  switch (s.op) {
    case Op::Number:
      return s.number;
    case Op::Copy:
      return a;
    case Op::Add:
      return a + b;
    case Op::Sub:
      return a - b;
    case Op::Mul:
      return a * b;
    case Op::Div:
      if (b == 0.0f) {
        throw Error{"division by zero"};
      }
      return a / b;
    case Op::Negate:
      return -a;
    case Op::Sin:
      return std::sin(a);
    case Op::Cos:
      return std::cos(a);
    case Op::Sqrt:
      if (a < 0.0f) {
        throw Error{"negative square root"};
      }
      return std::sqrt(a);
    case Op::Abs:
      return std::abs(a);
    case Op::Floor:
      return std::floor(a);
    case Op::Ceil:
      return std::ceil(a);
    case Op::Min:
      return a < b ? a : b;
    case Op::Max:
      return a > b ? a : b;
  }
  throw Error{"invalid instruction"};
}

/* These schemas are local copies. Canonicalize padding after the first NUL so
 * no uninitialized bytes from the sender can influence program identity. */
inline bool make_layout(const qx_wire::Task &t,
                        const qx_wire::MeshSchema *schema,
                        qx_wire::MeshSchema &layout)
{
  if (!schema) {
    /* Legacy Point attributes predate the reserved names of MeshBatch. */
    if (t.column > 1 || !std::memchr(t.attribute, 0, sizeof(t.attribute))) {
      return false;
    }
    const std::string_view name(t.attribute);
    if (name == "P" || name == "ptnum" || name == "offset" ||
        name.find_first_not_of(Compiler::identifier_chars) != std::string_view::npos ||
        bool(t.column) != !name.empty())
    {
      return false;
    }
    if (t.column) {
      layout.columns = 1;
      layout.bindings[0].width = 1;
      std::memcpy(layout.bindings[0].name, name.data(), name.size());
    }
    return true;
  }

  const auto shape = qx_wire::mesh_shape(*schema);
  if (!shape.output || shape.input != t.reserved || shape.output != t.column ||
      schema->domain != t.header.reserved ||
      (schema->domain == qx_wire::MeshDetail && t.count != 1))
  {
    return false;
  }
  layout.domain = schema->domain;
  layout.columns = schema->columns;
  for (uint32_t i = 0; i < layout.columns; i++) {
    const auto &column = schema->bindings[i];
    /* mesh_shape checked the column count, width, reference flag and terminator. */
    const std::string_view name(column.name);
    if ((name.front() >= '0' && name.front() <= '9') ||
        name.find_first_not_of(Compiler::identifier_chars) != std::string_view::npos ||
        name.substr(0, 4) == "ref_" || name == "offset" || name == "ptnum" || name == "primnum" ||
        name == "vtxnum" || name == "numpt" || name == "numprim" || name == "numvtx" ||
        name == "value" || name == "vector" ||
        (name == "P" &&
         !(layout.domain == qx_wire::MeshPoint && column.reference && column.width == 3)))
    {
      return false;
    }
    for (uint32_t j = 0; j < i; j++) {
      const auto &other = layout.bindings[j];
      if (column.reference == other.reference && name == other.name) {
        return false;
      }
    }
    auto &dest = layout.bindings[i];
    std::memcpy(dest.name, name.data(), name.size());
    dest.width = column.width;
    dest.reference = column.reference;
  }
  return true;
}

inline void execute(const qx_wire::Task &t,
                    qx_wire::Reply &reply,
                    const float *input,
                    float *output,
                    const uint8_t *selection,
                    const qx_wire::MeshSchema *schema = nullptr)
{
  /* Sequential package lane, immutable compiled entries, no shared per-node registers.
   * Compare exact source and canonical wire layout, including domain and column order. */
  static std::array<Program, 8> cache;
  static uint64_t compilations = 0;
  qx_wire::MeshSchema layout{};
  if (!input || !output || !t.count || t.count > qx_wire::max_points ||
      t.source_size > sizeof(t.source) || !make_layout(t, schema, layout))
  {
    reply.status = qx_wire::InvalidProgram;
    std::snprintf(
        reply.diagnostic, sizeof(reply.diagnostic), "invalid attribute binding or layout");
    return;
  }
  const std::string_view source(t.source, t.source_size);
  const Program *program = nullptr;
  for (const auto &entry : cache) {
    if (!entry.code.empty() && entry.source == source &&
        std::memcmp(&entry.layout, &layout, sizeof(layout)) == 0)
    {
      program = &entry;
      break;
    }
  }
  if (!program) {
    Program candidate{std::string(source), layout, {}};
    Compiler compiler(candidate);
    try {
      compiler.compile();
    }
    catch (const Error &error) {
      reply.status = qx_wire::InvalidProgram;
      std::snprintf(reply.diagnostic, sizeof(reply.diagnostic), "line %d: %s",
                    compiler.line, error.reason);
      return;
    }
    auto &entry = cache[compilations++ % cache.size()];
    entry = std::move(candidate);
    program = &entry;
  }
  reply.compilations = compilations;
  /* Resolve planes once. Reference columns consume input space only. The caller has
   * already copied every unselected element to its compacted output position. */
  struct Plane {
    const float *src;
    float *dst;
    int width;
  };
  std::array<Plane, qx_wire::max_columns> planes{};
  const bool point = !schema || layout.domain == qx_wire::MeshPoint;
  const bool detail = layout.domain == qx_wire::MeshDetail;
  const char *domain = point                              ? "point" :
                       detail                             ? "detail" :
                       layout.domain == qx_wire::MeshFace ? "face" :
                                                            "corner";
  const size_t count = size_t(t.count);
  size_t src = point ? 3 * count : 0;
  size_t dst = src;
  for (uint32_t j = 0; j < layout.columns; j++) {
    const auto &column = layout.bindings[j];
    planes[j] = {input + src, column.reference ? nullptr : output + dst, int(column.width)};
    src += count * column.width;
    if (!column.reference) {
      dst += count * column.width;
    }
  }

  /* Disjoint row ranges share only the immutable program and input planes.
   * Join before replying even if a later thread fails to start. Report the first
   * error in mesh order, independent of which range completed first. */
  constexpr size_t max_parts = 4;
  const size_t parts = count >= 65536 ? max_parts : 1;
  struct Failure {
    const char *reason;
    int line;
    size_t index;
  };
  std::array<Failure, max_parts> errors{};
  auto evaluate_range = [&](const size_t part) {
    const size_t begin = count * part / parts;
    const size_t end = count * (part + 1) / parts;
    /* Temporaries are assigned before use on every row. Detail executes once with
     * zero-initialized output registers and no dependency on a selection buffer. */
    float v[inputs + max_ops]{};
    v[5] = t.offset[0];
    v[6] = t.offset[1];
    v[7] = t.offset[2];
    for (size_t i = begin; i < end; ++i) {
      if (!detail && selection && !selection[i]) {
        continue;
      }
      if (point || detail) {
        v[0] = input[3 * i];
        v[1] = input[3 * i + 1];
        v[2] = input[3 * i + 2];
      }
      v[4] = float(i);
      for (uint32_t j = 0; j < layout.columns; j++) {
        const Plane &plane = planes[j];
        const float *row = plane.src + i * plane.width;
        const int slot = column_slot(j);
        v[slot] = row[0];
        if (plane.width == 3) {
          v[slot + 1] = row[1];
          v[slot + 2] = row[2];
        }
      }
      int line = 0;
      try {
        for (const Instruction &s : program->code) {
          line = s.line;
          const float result = evaluate(s, v);
          if (!std::isfinite(result)) {
            throw Error{"non-finite result"};
          }
          v[s.dst] = result;
        }
      }
      catch (const Error &error) {
        errors[part] = {error.reason, line, i};
        return;
      }
      if (detail) {
        output[0] = v[3];
        output[1] = v[8];
        output[2] = v[9];
        output[3] = v[10];
        return;
      }
      if (point) {
        output[3 * i] = v[0];
        output[3 * i + 1] = v[1];
        output[3 * i + 2] = v[2];
      }
      for (uint32_t j = 0; j < layout.columns; j++) {
        const Plane &plane = planes[j];
        if (!plane.dst) {
          continue;
        }
        const int slot = column_slot(j);
        float *row = plane.dst + i * plane.width;
        row[0] = v[slot];
        if (plane.width == 3) {
          row[1] = v[slot + 1];
          row[2] = v[slot + 2];
        }
      }
    }
  };
  std::array<std::thread, max_parts - 1> threads;
  try {
    for (size_t i = 1; i < parts; ++i) {
      threads[i - 1] = std::thread(evaluate_range, i);
    }
    evaluate_range(0);
  }
  catch (const std::bad_alloc &) {
    reply.status = qx_wire::CpuOom;
  }
  catch (const std::system_error &) {
    reply.status = qx_wire::ComputationFailed;
    std::snprintf(reply.diagnostic, sizeof(reply.diagnostic), "could not start CPU thread");
  }
  for (std::thread &thread : threads) {
    if (thread.joinable()) {
      thread.join();
    }
  }
  if (reply.status != qx_wire::Ok) {
    return;
  }
  for (const Failure &error : errors) {
    if (error.reason) {
      reply.status = qx_wire::ComputationFailed;
      std::snprintf(reply.diagnostic,
                    sizeof(reply.diagnostic),
                    "line %d, %s %zu: %s",
                    error.line,
                    domain,
                    error.index,
                    error.reason);
      return;
    }
  }
}
}  // namespace wrangle
