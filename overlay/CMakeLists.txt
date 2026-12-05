cmake_minimum_required(VERSION 3.22)

set(ASSIST_VERSION "0.0.0" CACHE STRING "The release version the overlay reports")
project(plasma-assist-overlay VERSION ${ASSIST_VERSION} LANGUAGES CXX)

option(COVERAGE "Build with coverage instrumentation" OFF)
option(ASSIST_WERROR "Treat warnings in own code as errors" ON)
option(BUILD_TESTING "Build the tests" ON)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 6.4 REQUIRED COMPONENTS Core Gui Quick DBus)
find_package(LayerShellQt REQUIRED)

function(assist_flags target)
    target_compile_options(${target} PRIVATE -Wall -Wextra -Wpedantic)
    if(ASSIST_WERROR)
        target_compile_options(${target} PRIVATE -Werror)
    endif()
    if(COVERAGE)
        target_compile_options(${target} PRIVATE --coverage -O0 -g)
        target_link_options(${target} PUBLIC --coverage)
    endif()
endfunction()

# Pure logic: no windows, no D-Bus.
add_library(assistcore STATIC
    src/core/assistmodel.cpp
    src/core/appearance.cpp
    src/core/demo.cpp
)
target_include_directories(assistcore PUBLIC src)
target_link_libraries(assistcore PUBLIC Qt6::Core Qt6::Gui)
assist_flags(assistcore)

# The D-Bus client, the layer surface and the program around the views.
add_library(assistservice STATIC
    src/service/assistclient.cpp
    src/service/layerwindow.cpp
)
target_link_libraries(assistservice PUBLIC assistcore Qt6::Quick Qt6::DBus LayerShellQt::Interface)
target_compile_definitions(assistservice PUBLIC ASSIST_VERSION="${PROJECT_VERSION}")
assist_flags(assistservice)

if(BUILD_TESTING)
    enable_testing()
    add_subdirectory(tests)
endif()
