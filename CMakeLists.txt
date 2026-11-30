# Top-level build for all GPU modules.
#   source env.sh
#   cmake -S . -B build            # all GPU architectures (see below)
#   cmake --build build -j
#   ctest --test-dir build          # all modules;  ctest --test-dir build/witness  (one module)
# Quick single-arch dev build: cmake -S . -B build -DZKLA_CUDA_ARCHS=90
cmake_minimum_required(VERSION 3.28)

set(ZKLA_CUDA_ARCHS "auto" CACHE STRING "GPU architectures: 'auto' (all lab + Nano 5 GPUs) or a CMake list, e.g. 90")
# Keep CMake from caching its own default; the real list is set after the CUDA version is known.
set(CMAKE_CUDA_ARCHITECTURES OFF)

project(zk_liquidation_audit LANGUAGES CXX CUDA)
find_package(CUDAToolkit REQUIRED)

# ---- pinned toolchain (keep in sync with README.md) -------------------------------------------
set(ZKLA_CUDA_PINNED "12.4") # Nano 5: module load cuda/12.4
if(CMAKE_CUDA_COMPILER_VERSION VERSION_LESS 12.0)
  message(FATAL_ERROR "CUDA ${CMAKE_CUDA_COMPILER_VERSION} found; ICICLE needs >= 12.0 (pinned: ${ZKLA_CUDA_PINNED})")
endif()
string(REGEX MATCH "^[0-9]+\\.[0-9]+" ZKLA_CUDA_MM "${CMAKE_CUDA_COMPILER_VERSION}")
if(NOT ZKLA_CUDA_MM STREQUAL ZKLA_CUDA_PINNED)
  message(WARNING "CUDA ${CMAKE_CUDA_COMPILER_VERSION} found, project pins ${ZKLA_CUDA_PINNED}. "
                  "Official numbers must be built with ${ZKLA_CUDA_PINNED}.")
endif()

# ---- GPU architectures --------------------------------------------------------------------------
# Lab + Nano 5 GPUs: 2080 Ti sm_75, 3090 sm_86, 4090 sm_89, H100 sm_90, 5090 sm_120 (GB300 sm_103).
# CUDA < 12.8 cannot emit sm_100/sm_120 code: build up to sm_90 and embed compute_90 PTX, which the
# driver JIT-compiles on newer GPUs (correct, but timings there are not native).
if(ZKLA_CUDA_ARCHS STREQUAL "auto")
  if(CMAKE_CUDA_COMPILER_VERSION VERSION_GREATER_EQUAL 12.8)
    set(CMAKE_CUDA_ARCHITECTURES 75-real 80-real 86-real 89-real 90-real 100-real 120)
  else()
    set(CMAKE_CUDA_ARCHITECTURES 75-real 80-real 86-real 89-real 90)
  endif()
else()
  set(CMAKE_CUDA_ARCHITECTURES ${ZKLA_CUDA_ARCHS})
endif()
set(ZKLA_EFFECTIVE_CUDA_ARCHS "${CMAKE_CUDA_ARCHITECTURES}" CACHE INTERNAL "recorded by tools/record_env.sh")
message(STATUS "CUDA ${CMAKE_CUDA_COMPILER_VERSION}, architectures: ${CMAKE_CUDA_ARCHITECTURES}")

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CUDA_STANDARD 17)
set(CMAKE_CUDA_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE) # Release: -O3 -DNDEBUG
endif()

# CUDA 12.4 + glibc >= 2.39 on aarch64 (Ubuntu 24.04 on Grace) needs extra flags already for CMake's
# compiler check, so env.sh passes them through the CUDAFLAGS environment variable. Not needed on Nano 5.

set(ZKLA_INTERFACES ${CMAKE_SOURCE_DIR}/interfaces)
enable_testing()
find_package(Python3 3.12 COMPONENTS Interpreter)

# ---- modules (one folder each; add yours here) --------------------------------------------------
add_subdirectory(witness) # member 2
add_subdirectory(merkle_tree) # member 1
# add_subdirectory(prover)  # member 3
# add_subdirectory(pipeline) # member 4
add_subdirectory(baseline) # member 6 (after merkle_tree: its test links the merkle target)
