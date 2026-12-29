// SPDX-License-Identifier: GPL-2.0-or-later
static void grid_create(Input &in, Pending &saved)
{
  const auto &id = in.task.effect;
  const bool vector = same(id, "create_vector") || same(id, "volume_vector");
  const bool integer = same(id, "create_int") || same(id, "volume_int");
  const bool boolean = same(id, "create_bool") || same(id, "volume_bool");
  const int count = *in.get<int>("count", Int32, Single, 1, 1);
  const int fault = *in.get<int>("fault", Int32, Single, 1, 1);
  if (count < 0 || count > 1000000) throw InvalidProgram;
  const size_t n = fault == 6 ? 1200 : size_t(count);
  const size_t width = vector ? 3 : 1;
  auto &v = saved.native;
  v.resize(n * (3 + width));
  saved.shape = {NewPoints, uint32_t(n), 0, 0, 0, 0};
  for (size_t i = 0; i < n; ++i) {
    v[3*i] = fault == 6 ? float(i * 4096) : 1.0f - float(i);
    v[3*i + 1] = float(i % 3);
    v[3*i + 2] = -2.0f;
    if (integer || boolean) {
      const int x = boolean ? int(i % 2) : 16777219 + int(i);
      memcpy(v.data() + 3*n + i, &x, 4);
    }
    else {
      for (size_t j = 0; j < width; j++) v[3*n + i*width + j] = float(i) + 0.5f * float(j) - 1.0f;
    }
  }
  if (!n) return;
  if (fault == 1 && n >= 2) memcpy(v.data() + 3, v.data(), 12);
  if (fault == 2) v[0] = 0.25f;
  if (fault == 3) v[0] = 16777216.0f;
  if (fault == 4) v[0] = std::numeric_limits<float>::infinity();
  if (fault == 5) v.back() = std::numeric_limits<float>::quiet_NaN();
}

// Preserve every position bit. The worker can change the associated sparse cell value only.
static void grid_describe(Input &in, Pending &saved)
{
  if (in.task.column == 2) {
    grid_create(in, saved);
    return;
  }
  const bool vector = same(in.task.effect, "grid_vector");
  const bool integer = same(in.task.effect, "grid_int");
  const bool boolean = same(in.task.effect, "grid_bool");
  const size_t n = in.table[0].count;
  const uint32_t width = vector ? 3 : 1;
  const float *pos = in.get<float>("source", Positions, PointData, 3, n);
  const auto type = integer ? Int32 : boolean ? Boolean : vector ? Vec3 : Scalar;
  const float *values = in.get<float>("value", type, PointData, width, n);
  const float gain = *in.get<float>("gain", Scalar, Single, 1, 1);
  if (n == 1 && (pos[0] != -2.0f || pos[1] != 1.0f || pos[2] != 0.5f)) throw InvalidProgram;
  if (n == 24 && !integer && !boolean) {
    for (size_t i = 0; i < n * width; i++) {
      if (values[i] != pos[vector ? i : 3 * i]) throw InvalidProgram;
    }
  }
  auto &v = saved.native;
  v.assign(pos, pos + n * 3);
  if (integer || boolean) {
    v.resize(4 * n);
    for (size_t i = 0; i < n; i++) {
      int x;
      memcpy(&x, values + i, 4);
      if (x != (integer ? 16777219 : 0)) throw InvalidProgram;
      const int y = integer ? (gain < 0 ? -x : (gain == 2 ? 2 * x : x)) :
                              (gain == -1 ? 2 : int(gain == 2));
      memcpy(v.data() + 3 * n + i, &y, 4);
    }
  }
  else {
    for (size_t i = 0; i < n * width; i++) {
      v.push_back(values[i] * gain);
    }
    if (n && gain == -1) v.back() = std::numeric_limits<float>::quiet_NaN();
  }
  saved.shape = {NewPoints, uint32_t(n), 0, 0, 0, 0};
  if (n && gain == -2) v.front() += 1;
  if (gain == -3) {
    saved.shape.points++;
    v.resize((n + 1) * (3 + width));
  }
}
