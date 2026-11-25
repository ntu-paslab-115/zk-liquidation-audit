# Member 1: GPU Poseidon2 Merkle tree.
#
# Normal build: from the repo root (top-level CMakeLists.txt has add_subdirectory(merkle_tree)),
# which sets the CUDA architectures, C++17, ZKLA_INTERFACES and enable_testing().
#
# Standalone dev build of this module only (does not need the other modules to exist):
#   source env.sh
#   cmake -S merkle_tree -B build-merkle && cmake --build build-merkle -j && ctest --test-dir build-merkle
# Standalone mode builds for the local GPU only (`native`); official numbers use the top-level build.
cmake_minimum_required(VERSION 3.28)

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
  # ---- standalone: minimal copy of the top-level setup -----------------------------------------
  if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES)
    set(CMAKE_CUDA_ARCHITECTURES native)
  endif()
  project(zkla_merkle_tree LANGUAGES CXX CUDA)
  set(CMAKE_CXX_STANDARD 17)
  set(CMAKE_CXX_STANDARD_REQUIRED ON)
  set(CMAKE_CUDA_STANDARD 17)
  set(CMAKE_CUDA_STANDARD_REQUIRED ON)
  if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
  endif()
  set(ZKLA_INTERFACES ${CMAKE_CURRENT_SOURCE_DIR}/../interfaces)
  enable_testing()
  find_package(Python3 3.12 COMPONENTS Interpreter)
  message(STATUS "merkle_tree standalone: CUDA ${CMAKE_CUDA_COMPILER_VERSION}, architectures: ${CMAKE_CUDA_ARCHITECTURES}")
endif()

# ---- library ------------------------------------------------------------------------------------
find_package(CUDAToolkit REQUIRED)
add_library(merkle STATIC src/io.cpp src/merkle_naive.cu src/merkle_fused.cu src/merkle_api.cu)
target_include_directories(merkle PUBLIC include)
target_link_libraries(merkle PUBLIC CUDA::cudart) # merkle.h uses cudaStream_t
# Fused kernel register cap (see src/merkle_fused.cu): 2 = <= 64 registers per thread, 1 = no cap (ablation).
set(MERKLE_FUSED_MIN_BLOCKS 2 CACHE STRING "fused kernel: min blocks of 512 threads per SM (__launch_bounds__)")
target_compile_definitions(merkle PRIVATE ZKLA_FUSED_MIN_BLOCKS=${MERKLE_FUSED_MIN_BLOCKS})

# ---- benchmark ----------------------------------------------------------------------------------
# bench/bench_merkle.cu: timing of every builder variant, CSV out (see scripts/run_bench.sh).
add_executable(bench_merkle bench/bench_merkle.cu)
target_link_libraries(bench_merkle PRIVATE merkle)

# ---- tests --------------------------------------------------------------------------------------
# params/poseidon2_bn254_w2.h is generated from zk_interface.json and committed; fail if it is stale.
if(Python3_Interpreter_FOUND)
  add_test(NAME merkle_params_up_to_date
           COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/scripts/gen_params.py
                   --json ${ZKLA_INTERFACES}/zk_interface.json
                   --out ${CMAKE_CURRENT_SOURCE_DIR}/params/poseidon2_bn254_w2.h --check)

  # test_fr: field arithmetic vs Python big integers (expected values generated at build time)
  set(FR_VECTORS ${CMAKE_CURRENT_BINARY_DIR}/generated/fr_vectors.h)
  add_custom_command(OUTPUT ${FR_VECTORS}
                     COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/gen_fr_vectors.py --out ${FR_VECTORS}
                     DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/tests/gen_fr_vectors.py
                     COMMENT "Generating Fr test vectors")
  add_executable(test_fr tests/test_fr.cu ${FR_VECTORS})
  target_include_directories(test_fr PRIVATE include ${CMAKE_CURRENT_BINARY_DIR}/generated)
  add_test(NAME merkle_test_fr COMMAND test_fr)

  # test_merkle: hash (and later pack / tree levels) vs the test vectors in zk_interface.json
  set(SPEC_VECTORS ${CMAKE_CURRENT_BINARY_DIR}/generated/test_vectors.h)
  add_custom_command(OUTPUT ${SPEC_VECTORS}
                     COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/gen_test_vectors.py
                             --json ${ZKLA_INTERFACES}/zk_interface.json --out ${SPEC_VECTORS}
                     DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/tests/gen_test_vectors.py ${ZKLA_INTERFACES}/zk_interface.json
                     COMMENT "Generating spec test vectors from zk_interface.json")
  add_executable(test_merkle tests/test_merkle.cu ${SPEC_VECTORS})
  target_include_directories(test_merkle PRIVATE ${CMAKE_CURRENT_BINARY_DIR}/generated)
  target_link_libraries(test_merkle PRIVATE merkle)
  target_compile_definitions(test_merkle PRIVATE
                             ZKLA_TEST_VECTOR_DIR="${ZKLA_INTERFACES}/test_vectors"
                             ZKLA_EXAMPLE_JSON="${CMAKE_CURRENT_SOURCE_DIR}/../example.json")
  add_test(NAME merkle_test_merkle COMMAND test_merkle)
else()
  message(WARNING "merkle_tree: Python 3.12 not found, skipping tests that need generated vectors")
endif()
