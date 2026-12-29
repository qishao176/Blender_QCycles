# SPDX-FileCopyrightText: 2019 Blender Foundation
# SPDX-FileCopyrightText: 2026 QCycles contributors
# SPDX-License-Identifier: GPL-3.0-or-later
cmake_minimum_required(VERSION 3.24)
project(qx_quad_remesh LANGUAGES CXX)
set(QCYCLES_SOURCE "" CACHE PATH "QCycles source tree containing extern/quadriflow and QX_wire.hh")
set(EIGEN_INCLUDE_DIR "" CACHE PATH "Include directory containing Eigen/Core")
if(NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "Use a native Windows x64 MSVC build")
endif()
set(QF "${QCYCLES_SOURCE}/extern/quadriflow")
set(WIRE "${QCYCLES_SOURCE}/source/blender/nodes")
if(NOT EXISTS "${EIGEN_INCLUDE_DIR}/Eigen/Core" OR NOT EXISTS "${WIRE}/QX_wire.hh")
  message(FATAL_ERROR "Set QCYCLES_SOURCE and EIGEN_INCLUDE_DIR to existing source paths")
endif()
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
add_compile_options(/utf-8 /bigobj /EHsc /permissive- /Zc:__cplusplus)
add_compile_definitions(NOMINMAX _USE_MATH_DEFINES _CRT_SECURE_NO_WARNINGS EIGEN_MPL2_ONLY EIGEN_DONT_PARALLELIZE)
set(LEMON_ROOT "${QF}/3rd/lemon-1.3.1")
set(LEMON "${LEMON_ROOT}/lemon")
set(GEN "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(PROJECT_VERSION 1.3.1)
configure_file("${LEMON}/config.h.in" "${GEN}/lemon/config.h")
# Do not compile any MiniSAT code or shell probes. Modify a build-tree copy only.
file(READ "${QF}/src/hierarchy.cpp" HIERARCHY)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${QF}/src/hierarchy.cpp")
string(FIND "${HIERARCHY}" "int Hierarchy::FixFlipSat(int depth, int threshold) {" START_SAT)
string(FIND "${HIERARCHY}" "void Hierarchy::PushDownwardFlip(int depth) {" END_SAT)
if(START_SAT LESS 1 OR END_SAT LESS_EQUAL START_SAT)
  message(FATAL_ERROR "Unexpected QuadriFlow revision. Check the SAT-free build before updating.")
endif()
string(SUBSTRING "${HIERARCHY}" 0 ${START_SAT} HEAD)
string(SUBSTRING "${HIERARCHY}" ${END_SAT} -1 TAIL)
file(CONFIGURE OUTPUT "${GEN}/hierarchy.cpp" CONTENT
  "${HEAD}int Hierarchy::FixFlipSat(int, int) { throw \"SAT disabled\"; }\n${TAIL}" @ONLY)
add_library(qflow STATIC
  "${LEMON}/arg_parser.cc"
  "${LEMON}/base.cc"
  "${LEMON}/color.cc"
  "${LEMON}/lp_base.cc"
  "${LEMON}/lp_skeleton.cc"
  "${LEMON}/random.cc"
  "${LEMON}/bits/windows.cc"
  "${GEN}/hierarchy.cpp"
  "${QF}/src/adjacent-matrix.cpp"
  "${QF}/src/dedge.cpp"
  "${QF}/src/loader.cpp"
  "${QF}/src/merge-vertex.cpp"
  "${QF}/src/optimizer.cpp"
  "${QF}/src/parametrizer.cpp"
  "${QF}/src/parametrizer-flip.cpp"
  "${QF}/src/parametrizer-int.cpp"
  "${QF}/src/parametrizer-mesh.cpp"
  "${QF}/src/parametrizer-scale.cpp"
  "${QF}/src/parametrizer-sing.cpp"
  "${QF}/src/subdivide.cpp")
target_include_directories(qflow SYSTEM PUBLIC
  "${QF}/src" "${QF}/3rd/pcg32" "${LEMON_ROOT}" "${GEN}" "${EIGEN_INCLUDE_DIR}")
target_compile_options(qflow PRIVATE /W0)
add_executable(qx_quad_remesh worker.cc solver.cc)
target_compile_options(qx_quad_remesh PRIVATE /W4)
target_include_directories(qx_quad_remesh PRIVATE "${WIRE}")
target_link_libraries(qx_quad_remesh PRIVATE qflow)
