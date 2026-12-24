set(CMAKE_HOST_SYSTEM "Linux-7.3.8-arch1-1")
set(CMAKE_HOST_SYSTEM_NAME "Linux")
set(CMAKE_HOST_SYSTEM_VERSION "7.3.8-arch1-1")
set(CMAKE_HOST_SYSTEM_PROCESSOR "x86_64")

set(_CMAKE_INPUT_TOOLCHAIN_FILE [==[/home/devicey/pico-sdk/cmake/preload/toolchains/pico_arm_cortex_m0plus_gcc.cmake]==])
set(_CMAKE_SYSTEM_TOOLCHAIN_FILE "/home/devicey/pico-sdk/cmake/preload/toolchains/pico_arm_cortex_m0plus_gcc.cmake")
include("${_CMAKE_SYSTEM_TOOLCHAIN_FILE}")

set(CMAKE_SYSTEM "PICO")
set(CMAKE_SYSTEM_NAME "PICO")
set(CMAKE_SYSTEM_VERSION "")
set(CMAKE_SYSTEM_PROCESSOR "cortex-m0plus")

set(CMAKE_CROSSCOMPILING "TRUE")

set(CMAKE_SYSTEM_LOADED 1)
