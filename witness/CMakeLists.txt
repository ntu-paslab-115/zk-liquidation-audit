# GPU witness generation. Built from the top-level CMakeLists.txt.
add_library(zkla_witness STATIC src/accounts.cpp src/witness.cu)
target_include_directories(zkla_witness PUBLIC include)
target_link_libraries(zkla_witness PUBLIC CUDA::cudart) # accounts.cpp (g++) includes cuda_runtime.h

add_executable(gen_witness tools/gen_witness_main.cu)
target_link_libraries(gen_witness PRIVATE zkla_witness)

add_executable(bench_witness tools/bench_witness.cu)
target_link_libraries(bench_witness PRIVATE zkla_witness)

add_executable(test_witness tests/test_witness.cu)
target_link_libraries(test_witness PRIVATE zkla_witness)

# Tests: `ctest --test-dir build/witness`  (or `make test` inside build/witness with the Makefile generator)
add_test(NAME witness.unit
         COMMAND test_witness ${ZKLA_INTERFACES}/test_vectors
         WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR})

if(Python3_FOUND)
  # n=4 vector: generate with the reference root from zk_interface.json, verify independently in Python.
  set(_v ${ZKLA_INTERFACES}/test_vectors/accounts_example_n4.json)
  add_test(NAME witness.gen_n4
           COMMAND gen_witness ${_v} ${CMAKE_CURRENT_BINARY_DIR}/w_n4.bin
                   12fa8073344c63786a330216250e0daecc1d6ed6ce958e646fe756a1b331ec6e)
  add_test(NAME witness.verify_n4
           COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tools/verify_witness.py ${_v}
                   ${CMAKE_CURRENT_BINARY_DIR}/w_n4.bin --interface ${ZKLA_INTERFACES}/zk_interface.json --require-root)
  set_tests_properties(witness.verify_n4 PROPERTIES DEPENDS witness.gen_n4)
endif()
