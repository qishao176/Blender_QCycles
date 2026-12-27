/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Original, bounded Point expression language. No generated native code or host calls. */
#include "QX_wire.hh"

#include <array>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace wrangle {

constexpr int inputs = 8;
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
  std::string source, attribute;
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
    if (!length || length >= 64 ||
        (!attribute && input.front() >= '0' && input.front() <= '9'))
    {
      throw Error{"expected identifier"};
    }
    const auto name = input.substr(0, length);
    input.remove_prefix(length);
    return name;
  }

  /* Slots 0..7 always hold P.xyz, column, ptnum, offset.xyz. Every instruction can
   * introduce at most one new register, bounded by the program's instruction limit. */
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
      if (attr == "P" && name != "f@") {
        return {0, 1, 2};
      }
      if (!write && attr == "offset" && name != "f@") {
        return {5, 6, 7};
      }
      if (!write && attr == "ptnum" && name == "@") {
        return 4;
      }
      if (attr == program.attribute && name != "v@") {
        return 3;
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
  const std::string_view source(t.source, t.source_size);
  const std::string_view name(t.attribute);
  if (name == "P" || name == "ptnum" || name == "offset" ||
      name.find_first_not_of(Compiler::identifier_chars) != std::string_view::npos ||
      bool(t.column) != !name.empty())
  {
    reply.status = qx_wire::InvalidProgram;
    std::snprintf(reply.diagnostic, sizeof(reply.diagnostic), "invalid attribute binding");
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
    Program candidate{std::string(source), std::string(name), {}};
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
  /* Every temporary is written before its first use on each point. No per-point allocations. */
  float v[inputs + max_ops];
  v[5] = t.offset[0];
  v[6] = t.offset[1];
  v[7] = t.offset[2];
  for (size_t i = 0; i < t.count; ++i) {
    if (!selection[i]) {
      continue;
    }
    const size_t pos = 3 * i;
    v[0] = input[pos];
    v[1] = input[pos + 1];
    v[2] = input[pos + 2];
    v[3] = t.column ? input[3 * t.count + i] : 0.0f;
    v[4] = float(i);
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
      reply.status = qx_wire::ComputationFailed;
      std::snprintf(reply.diagnostic, sizeof(reply.diagnostic), "line %d, point %zu: %s",
                    line, i, error.reason);
      return;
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
