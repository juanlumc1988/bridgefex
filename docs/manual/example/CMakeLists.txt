cmake_minimum_required(VERSION 3.16)
project(shop LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)

# Your code, and the C layer that bridgefex wrote (run bridgefex before this, or from CMake).
file(GLOB SHOP_C_LAYER CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/out/c/*.cpp")

add_library(shop SHARED catalog.cpp ${SHOP_C_LAYER})
target_include_directories(shop PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/out/c"   # the generated headers
  "${CMAKE_CURRENT_SOURCE_DIR}")        # your headers: the generated sources include them
