# Member 6: CPU baseline (C++17 + OpenMP, no CUDA in the library). Built from the top-level CMakeLists.txt:
#   source env.sh && cmake -S . -B build && cmake --build build -j && ctest --test-dir build/baseline
#
# Reuses member 1's spec-derived files instead of copying them:
#   merkle_tree/params/poseidon2_bn254_w2.h    round keys (generated from zk_interface.json, checked by ctest)
#   merkle_tree/tests/gen_fr_vectors.py        Fr test cases from Python big integers
#   merkle_tree/tests/gen_test_vectors.py      hash / tree test vectors copied out of zk_interface.json
# The test also links the GPU `merkle` library to compare whole trees with build_merkle_host.
#
# Witness: reuses member 2's accounts.json loader (zkla_witness: witness/src/accounts.cpp) in the
# cpu_gen_witness tool, and its CPU reference, GPU kernel and margin.cuh in the test. The library itself
# (src/witness_cpu.cpp) does not depend on member 2's code.
find_package(OpenMP REQUIRED COMPONENTS CXX)

# -march for the CPU code. "native" = the CPU of the build machine: build on the machine you measure
# (A1 for the paper's CPU numbers). The value is recorded by scripts/run_bench.sh.
set(ZKLA_CPU_MARCH "native" CACHE STRING "CPU baseline: -march value")
set(ZKLA_MERKLE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../merkle_tree)

add_library(cpu_baseline STATIC src/merkle_cpu.cpp src/merkle_avx512.cpp src/witness_cpu.cpp)
target_include_directories(cpu_baseline PUBLIC include PRIVATE ${ZKLA_MERKLE_DIR}/params)
target_compile_options(cpu_baseline PRIVATE -march=${ZKLA_CPU_MARCH})
# Only this file may contain AVX-512 instructions, so the library still runs on CPUs without them:
# build_merkle_cpu checks the CPU at run time before calling into it.
set_source_files_properties(src/merkle_avx512.cpp PROPERTIES COMPILE_OPTIONS "-mavx512f;-mavx512ifma")
target_link_libraries(cpu_baseline PUBLIC OpenMP::OpenMP_CXX)

add_executable(bench_merkle_cpu bench/bench_merkle_cpu.cpp)
target_link_libraries(bench_merkle_cpu PRIVATE cpu_baseline)
add_executable(bench_witness_cpu bench/bench_witness_cpu.cpp)
target_link_libraries(bench_witness_cpu PRIVATE cpu_baseline)

# GPU: latency of one Poseidon2 hash in one thread (t_h) with member 1's poseidon2.cuh, for the Merkle model.
add_executable(bench_hash_latency bench/bench_hash_latency.cu)
target_include_directories(bench_hash_latency PRIVATE ${ZKLA_MERKLE_DIR}/include)

if(TARGET zkla_witness)
  # accounts.json -> witness.bin, all on the CPU (root from build_merkle_cpu, body from build_witness_cpu)
  add_executable(cpu_gen_witness tools/cpu_gen_witness.cpp)
  target_link_libraries(cpu_gen_witness PRIVATE cpu_baseline zkla_witness)
endif()

if(Python3_Interpreter_FOUND AND TARGET merkle)
  set(GEN ${CMAKE_CURRENT_BINARY_DIR}/generated)
  add_custom_command(OUTPUT ${GEN}/fr_vectors.h
                     COMMAND ${Python3_EXECUTABLE} ${ZKLA_MERKLE_DIR}/tests/gen_fr_vectors.py --out ${GEN}/fr_vectors.h
                     DEPENDS ${ZKLA_MERKLE_DIR}/tests/gen_fr_vectors.py
                     COMMENT "baseline: generating Fr test vectors")
  add_custom_command(OUTPUT ${GEN}/test_vectors.h
                     COMMAND ${Python3_EXECUTABLE} ${ZKLA_MERKLE_DIR}/tests/gen_test_vectors.py
                             --json ${ZKLA_INTERFACES}/zk_interface.json --out ${GEN}/test_vectors.h
                     DEPENDS ${ZKLA_MERKLE_DIR}/tests/gen_test_vectors.py ${ZKLA_INTERFACES}/zk_interface.json
                     COMMENT "baseline: generating spec test vectors from zk_interface.json")
  add_executable(test_merkle_cpu tests/test_merkle_cpu.cpp ${GEN}/fr_vectors.h ${GEN}/test_vectors.h)
  target_include_directories(test_merkle_cpu PRIVATE ${GEN})
  target_compile_options(test_merkle_cpu PRIVATE -march=${ZKLA_CPU_MARCH})
  target_link_libraries(test_merkle_cpu PRIVATE cpu_baseline merkle)
  target_compile_definitions(test_merkle_cpu PRIVATE ZKLA_EXAMPLE_JSON="${CMAKE_CURRENT_SOURCE_DIR}/../example.json")
  add_test(NAME baseline_test_merkle_cpu COMMAND test_merkle_cpu)
else()
  message(WARNING "baseline: Python 3.12 or the merkle target not found, skipping test_merkle_cpu")
endif()

if(TARGET zkla_witness AND TARGET merkle)
  add_executable(test_witness_cpu tests/test_witness_cpu.cpp)
  target_include_directories(test_witness_cpu PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../witness/src) # margin.cuh
  target_compile_options(test_witness_cpu PRIVATE -march=${ZKLA_CPU_MARCH})
  target_link_libraries(test_witness_cpu PRIVATE cpu_baseline zkla_witness merkle)
  add_test(NAME baseline_test_witness_cpu
           COMMAND test_witness_cpu ${ZKLA_INTERFACES}/test_vectors ${CMAKE_CURRENT_SOURCE_DIR}/../example.json)

  if(Python3_Interpreter_FOUND)
    # Independent check of the whole CPU path: cpu_gen_witness writes witness.bin, member 2's Python checker
    # (no shared code) re-reads accounts.json, recomputes the Poseidon2 root and the margins, compares.
    set(_verify ${CMAKE_CURRENT_SOURCE_DIR}/../witness/tools/verify_witness.py)
    foreach(_case n4 example)
      if(_case STREQUAL "n4")
        set(_json ${ZKLA_INTERFACES}/test_vectors/accounts_example_n4.json)
      else()
        set(_json ${CMAKE_CURRENT_SOURCE_DIR}/../example.json)
      endif()
      set(_bin ${CMAKE_CURRENT_BINARY_DIR}/cpu_w_${_case}.bin)
      add_test(NAME baseline_cpu_gen_witness_${_case} COMMAND cpu_gen_witness ${_json} ${_bin})
      add_test(NAME baseline_verify_witness_${_case}
               COMMAND ${Python3_EXECUTABLE} ${_verify} ${_json} ${_bin}
                       --interface ${ZKLA_INTERFACES}/zk_interface.json --require-root)
      set_tests_properties(baseline_verify_witness_${_case} PROPERTIES DEPENDS baseline_cpu_gen_witness_${_case})
    endforeach()
  endif()
else()
  message(WARNING "baseline: zkla_witness or merkle target not found, skipping test_witness_cpu")
endif()
