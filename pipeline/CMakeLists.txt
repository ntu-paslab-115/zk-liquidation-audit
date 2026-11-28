cmake_minimum_required(VERSION 3.28)
get_filename_component(ZKLA_REPO_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/.." ABSOLUTE)

# Build member 4 without editing the team's top-level CMakeLists.txt.
# Existing member 1/2 libraries are dependencies, not copied or patched sources.
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
  if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES)
    set(CMAKE_CUDA_ARCHITECTURES native)
  endif()
  project(zkla_pipeline LANGUAGES CXX CUDA)
  find_package(CUDAToolkit 12.0 REQUIRED)
  set(CMAKE_CXX_STANDARD 17)
  set(CMAKE_CXX_STANDARD_REQUIRED ON)
  set(CMAKE_CUDA_STANDARD 17)
  set(CMAKE_CUDA_STANDARD_REQUIRED ON)
  if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
  endif()
  set(ZKLA_INTERFACES "${ZKLA_REPO_ROOT}/interfaces")
  enable_testing()
  find_package(Python3 3.12 COMPONENTS Interpreter)
  add_subdirectory("${ZKLA_REPO_ROOT}/witness" deps/witness)
  add_subdirectory("${ZKLA_REPO_ROOT}/merkle_tree" deps/merkle_tree)
endif()

add_executable(prepare_worker src/prepare.cu)
target_link_libraries(prepare_worker PRIVATE merkle zkla_witness)
if(Python3_FOUND)
  add_test(NAME pipeline.prepare
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_prepare.py
      $<TARGET_FILE:prepare_worker> ${ZKLA_REPO_ROOT})
endif()
