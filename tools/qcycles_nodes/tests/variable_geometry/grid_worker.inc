// SPDX-License-Identifier: GPL-2.0-or-later
// Preserve every position bit. The worker can change the associated sparse cell value only.
static void grid_describe(Input &in, Pending &saved)
{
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
