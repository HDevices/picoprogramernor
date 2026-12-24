cmake_minimum_required(VERSION 3.13)

if (NOT DEFINED ENV{PICO_SDK_PATH})
    message(FATAL_ERROR "Define PICO_SDK_PATH antes de configurar el proyecto.")
endif()

include($ENV{PICO_SDK_PATH}/external/pico_sdk_import.cmake)

project(nor_reader C CXX ASM)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)

pico_sdk_init()

add_executable(nor_reader
    src/main.c
    src/nor_bus.c
    src/protocol.c
)

target_include_directories(nor_reader PRIVATE src)

target_link_libraries(nor_reader
    pico_stdlib
    pico_bootrom
    hardware_gpio
)

pico_enable_stdio_usb(nor_reader 1)
pico_enable_stdio_uart(nor_reader 0)
pico_add_extra_outputs(nor_reader)

target_compile_options(nor_reader PRIVATE
    -Wall
    -Wextra
    -Wno-unused-parameter
)
