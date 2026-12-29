# SPDX-License-Identifier: GPL-3.0-or-later
cmake_minimum_required(VERSION 3.20)
project(qx_xpbd LANGUAGES CXX)
if(NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "Use a Visual Studio x64 developer prompt")
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")
add_compile_options(/utf-8 /EHsc /fp:precise)
add_compile_definitions(NOMINMAX WIN32_LEAN_AND_MEAN USE_DOUBLE EIGEN_MPL2_ONLY EIGEN_DONT_PARALLELIZE)

# The four upstream translation units are unmodified. No demos, Python bindings,
# OpenGL front end, other solvers, or external dependency downloads.
add_library(PositionBasedDynamics STATIC
  "${PBD_SOURCE}/PositionBasedDynamics/XPBD.cpp"
  "${PBD_SOURCE}/PositionBasedDynamics/TimeIntegration.cpp"
  "${PBD_SOURCE}/PositionBasedDynamics/MathFunctions.cpp"
  "${PBD_SOURCE}/PositionBasedDynamics/PositionBasedDynamics.cpp")
target_include_directories(PositionBasedDynamics PUBLIC "${PBD_SOURCE}" "${PBD_SOURCE}/extern/eigen")
add_executable(worker worker.cc)
target_link_libraries(worker PRIVATE PositionBasedDynamics)
target_link_options(worker PRIVATE /Brepro)
