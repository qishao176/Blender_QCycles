/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <set>
#include <string>

#include "testing/testing.h"

#include "scene/lightgroup_pass.h"

CCL_NAMESPACE_BEGIN

TEST(LightgroupPassPolicy, descriptors_are_complete_and_unique)
{
  const auto &descriptors = lightgroup_split_pass_descriptors();
  EXPECT_EQ(descriptors.size(), 16u);

  std::set<PassType> pass_types;
  std::set<std::string> property_names;
  std::set<std::string> pass_name_suffixes;
  KernelFilm kernel_film = {};
  for (const LightgroupSplitPassDescriptor &descriptor : descriptors) {
    EXPECT_TRUE(pass_types.insert(descriptor.pass_type).second);
    EXPECT_TRUE(property_names.insert(descriptor.property_name).second);
    EXPECT_TRUE(pass_name_suffixes.insert(descriptor.pass_name_suffix).second);
    EXPECT_NE(lightgroup_pass_offset(kernel_film, descriptor.pass_type), nullptr);
  }
}

TEST(LightgroupPassPolicy, each_component_maps_only_its_requested_groups)
{
  vector<int> offsets;
  int diffuse = PASS_UNUSED, glossy = PASS_UNUSED;
  set_lightgroup_split_offset(offsets, diffuse, 3, 2, 10);
  set_lightgroup_split_offset(offsets, glossy, 3, 0, 13);
  set_lightgroup_split_offset(offsets, diffuse, 3, 0, 16);
  EXPECT_EQ(offsets, (vector<int>{16, PASS_UNUSED, 10, 13, PASS_UNUSED, PASS_UNUSED}));
  EXPECT_EQ(diffuse, 0);
  EXPECT_EQ(glossy, 3);
}

CCL_NAMESPACE_END
