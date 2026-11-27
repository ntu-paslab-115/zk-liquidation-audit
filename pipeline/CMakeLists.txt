add_executable(prepare_worker src/prepare.cu)
target_link_libraries(prepare_worker PRIVATE merkle zkla_witness)
if(Python3_FOUND)
  add_test(NAME pipeline.prepare
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_prepare.py
      $<TARGET_FILE:prepare_worker> ${CMAKE_SOURCE_DIR})
endif()
