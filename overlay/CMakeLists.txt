cmake_minimum_required(VERSION 3.22)

set(ASSIST_VERSION "0.0.0" CACHE STRING "The release version the overlay reports")
project(plasma-assist-overlay VERSION ${ASSIST_VERSION} LANGUAGES CXX)

option(COVERAGE "Build with coverage instrumentation" OFF)
option(ASSIST_WERROR "Treat warnings in own code as errors" ON)
option(ASSIST_NEEDS_SHADER "Fail without the tools for the edge glow's shader, instead of drawing it simpler" OFF)
option(BUILD_TESTING "Build the tests" ON)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 6.4 REQUIRED COMPONENTS Core Gui Quick DBus QuickControls2)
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
    src/core/settingsmodel.cpp
)
target_include_directories(assistcore PUBLIC src)
target_link_libraries(assistcore PUBLIC Qt6::Core Qt6::Gui)
assist_flags(assistcore)

# The D-Bus client, the layer surface and the program around the views.
add_library(assistservice STATIC
    src/service/assistclient.cpp
    src/service/layerwindow.cpp
    src/service/app.cpp
)
target_link_libraries(assistservice PUBLIC assistcore Qt6::Quick Qt6::DBus LayerShellQt::Interface)
target_compile_definitions(assistservice PUBLIC ASSIST_VERSION="${PROJECT_VERSION}")
assist_flags(assistservice)

# The views are plain resources (no QML cache): a release built against a newer Qt still loads them.
qt_add_resources(assistservice "views"
    PREFIX "/plasma-assist"
    FILES
        qml/Overlay.qml
        qml/EdgeGlow.qml
        qml/EdgeGlowFallback.qml
        qml/Waveform.qml
        qml/Captions.qml
        qml/Panel.qml
        qml/MicDot.qml
)

# The edge glow shader (see the README: shaders). qt_add_shaders needs the ShaderTools development
# package; without it the qsb tool alone will do; without that the gradient fallback is used.
find_package(Qt6 QUIET COMPONENTS ShaderTools)
find_program(ASSIST_QSB NAMES qsb qsb6 HINTS /usr/lib/qt6/bin ${QT6_INSTALL_PREFIX}/bin ${QT6_INSTALL_PREFIX}/libexec)
if(TARGET Qt6::ShaderTools)
    message(STATUS "edge glow shader: qt_add_shaders")
    qt_add_shaders(assistservice "shaders"
        PREFIX "/plasma-assist"
        FILES shaders/edgeglow.frag
    )
elseif(ASSIST_QSB)
    message(STATUS "edge glow shader: ${ASSIST_QSB}")
    set(ASSIST_QSB_OUTPUT ${CMAKE_CURRENT_BINARY_DIR}/shaders/edgeglow.frag.qsb)
    add_custom_command(
        OUTPUT ${ASSIST_QSB_OUTPUT}
        COMMAND ${CMAKE_COMMAND} -E make_directory ${CMAKE_CURRENT_BINARY_DIR}/shaders
        COMMAND ${ASSIST_QSB} --qt6 -o ${ASSIST_QSB_OUTPUT}
                ${CMAKE_CURRENT_SOURCE_DIR}/shaders/edgeglow.frag
        DEPENDS shaders/edgeglow.frag
        VERBATIM
    )
    set_source_files_properties(${ASSIST_QSB_OUTPUT} PROPERTIES QT_RESOURCE_ALIAS shaders/edgeglow.frag.qsb)
    qt_add_resources(assistservice "shaders" PREFIX "/plasma-assist" BASE ${CMAKE_CURRENT_BINARY_DIR}
        FILES ${ASSIST_QSB_OUTPUT})
elseif(ASSIST_NEEDS_SHADER)
    message(FATAL_ERROR "Qt's shader tools (the CMake package Qt6ShaderTools, or the program qsb) were not found")
else()
    message(STATUS "edge glow shader: none (the gradient fallback is used)")
    target_compile_definitions(assistservice PUBLIC ASSIST_NO_SHADER)
endif()

add_executable(plasma-assist-overlay src/main.cpp)
target_link_libraries(plasma-assist-overlay PRIVATE assistservice)
assist_flags(plasma-assist-overlay)
install(TARGETS plasma-assist-overlay RUNTIME DESTINATION bin)

# The settings window: an ordinary window, a second program, talking to the service over D-Bus only.
add_library(assistsettings STATIC
    src/settings/settingsclient.cpp
    src/settings/look.cpp
    src/settings/settingsapp.cpp
)
target_link_libraries(assistsettings PUBLIC assistservice)
assist_flags(assistsettings)
qt_add_resources(assistsettings "settingsviews"
    PREFIX "/plasma-assist"
    FILES qml/Settings.qml
)

add_executable(plasma-assist-settings src/settings_main.cpp)
target_link_libraries(plasma-assist-settings PRIVATE assistsettings)
assist_flags(plasma-assist-settings)
install(TARGETS plasma-assist-settings RUNTIME DESTINATION bin)

if(BUILD_TESTING)
    enable_testing()
    add_subdirectory(tests)
endif()

# The standard settings editor uses Qt Quick Controls, without KDE Frameworks.
target_link_libraries(assistsettings PRIVATE Qt6::QuickControls2)
