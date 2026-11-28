# Member 6: CPU baseline (C++17 + OpenMP, no CUDA in the library). Built from the top-level CMakeLists.txt:
#   source env.sh && cmake -S . -B build && cmake --build build -j && ctest --test-dir build/baseline
#
# Reuses member 1's spec-derived files instead of copying them:
#   merkle_tree/params/poseidon2_bn254_w2.h    round keys (generated from zk_interface.json, checked by ctest)
#   merkle_tree/tests/gen_fr_vectors.py        Fr test cases from Python big integers
#   merkle_tree/tests/gen_test_vectors.py      hash / tree test vectors copied out of zk_interface.json
# The test also links the GPU `merkle` library to compare whole trees with build_merkle_host.
find_package(OpenMP REQUIRED COMPONENTS CXX)

# -march for the CPU code. "native" = the CPU of the build machine: build on the machine you measure
# (A1 for the paper's CPU numbers). The value is recorded by scripts/run_bench.sh.
set(ZKLA_CPU_MARCH "native" CACHE STRING "CPU baseline: -march value")
set(ZKLA_MERKLE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../merkle_tree)

add_library(cpu_baseline STATIC src/merkle_cpu.cpp)
target_include_directories(cpu_baseline PUBLIC include PRIVATE ${ZKLA_MERKLE_DIR}/params)
target_compile_options(cpu_baseline PRIVATE -march=${ZKLA_CPU_MARCH})
target_link_libraries(cpu_baseline PUBLIC OpenMP::OpenMP_CXX)

add_executable(bench_merkle_cpu bench/bench_merkle_cpu.cpp)
target_link_libraries(bench_merkle_cpu PRIVATE cpu_baseline)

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
