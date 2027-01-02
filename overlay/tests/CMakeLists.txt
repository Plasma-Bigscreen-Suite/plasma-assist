find_package(Qt6 REQUIRED COMPONENTS Test)

# assist_test(<name> <level> <libraries...>): tests/<level>/<name>.cpp, labelled with its level, run by
# the command in ASSIST_TEST_RUNNER, if any.
function(assist_test name level)
    add_executable(${name} ${level}/${name}.cpp)
    target_link_libraries(${name} PRIVATE Qt6::Test ${ARGN})
    assist_flags(${name})
    add_test(NAME ${name} COMMAND ${ASSIST_TEST_RUNNER} $<TARGET_FILE:${name}>)
    set_tests_properties(${name} PROPERTIES LABELS ${level} ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QML_DISABLE_DISK_CACHE=1")
endfunction()

assist_test(tst_assistmodel unit assistcore)
assist_test(tst_appearance unit assistcore)
assist_test(tst_demo unit assistcore)

assist_test(tst_assistclient component assistservice)
assist_test(tst_layerwindow component assistservice)
find_package(Qt6 REQUIRED COMPONENTS Gui Quick)
assist_test(tst_views component assistservice)

# Against a fake org.bigscreen.ExclusiveDisplay.
function(assist_fake_display name)
    target_sources(${name} PRIVATE support/fakedisplay.h)
    target_include_directories(${name} PRIVATE support)
endfunction()

assist_test(tst_film unit assistcore)
assist_test(tst_displayclient component assistservice)
assist_fake_display(tst_displayclient)
assist_test(tst_filmview component assistservice)
assist_fake_display(tst_filmview)
# Once more as on a television, with OpenGL (Mesa's software rasteriser will do) and the shader, at a
# scale of 1 and at a 4K television's. Needs an X server: Qt's offscreen platform has no OpenGL.
find_program(ASSIST_XVFB NAMES xvfb-run)
if(ASSIST_XVFB)
    foreach(scale 1 2.25)
        string(REPLACE "." "_" name tst_filmview_gl_${scale})
        add_test(NAME ${name} COMMAND ${ASSIST_XVFB} -a $<TARGET_FILE:tst_filmview>)
        set_tests_properties(${name} PROPERTIES LABELS component TIMEOUT 300
            ENVIRONMENT "QT_QPA_PLATFORM=xcb;QML_DISABLE_DISK_CACHE=1;QT_SCALE_FACTOR=${scale};ASSIST_TEST_OPENGL=1")
    endforeach()
endif()

assist_test(tst_film_process integration Qt6::Gui Qt6::DBus)
assist_fake_display(tst_film_process)
target_compile_definitions(tst_film_process PRIVATE ASSIST_OVERLAY_BINARY="$<TARGET_FILE:plasma-assist-overlay>")
add_dependencies(tst_film_process plasma-assist-overlay)

assist_test(tst_process integration)
target_compile_definitions(tst_process PRIVATE ASSIST_OVERLAY_BINARY="$<TARGET_FILE:plasma-assist-overlay>"
                                               ASSIST_VERSION="${PROJECT_VERSION}")
add_dependencies(tst_process plasma-assist-overlay)

assist_test(tst_with_service integration assistservice)
target_compile_definitions(tst_with_service PRIVATE ASSIST_SOURCE_DIR="${PROJECT_SOURCE_DIR}/.."
                                                    ASSIST_SETTINGS_BINARY="$<TARGET_FILE:plasma-assist-settings>")
target_compile_definitions(tst_with_service PRIVATE ASSIST_OVERLAY_BINARY="$<TARGET_FILE:plasma-assist-overlay>")
assist_fake_display(tst_with_service)
add_dependencies(tst_with_service plasma-assist-settings plasma-assist-overlay)
set_tests_properties(tst_with_service PROPERTIES TIMEOUT 120)

# The settings window.
assist_test(tst_settingsmodel unit assistcore)
# It waits for every scroll animation: two minutes one after the other, one at the same time.
set(ASSIST_TEST_RUNNER sh ${CMAKE_CURRENT_SOURCE_DIR}/each.sh)
assist_test(tst_settingsviews component assistsettings)
unset(ASSIST_TEST_RUNNER)
assist_test(tst_settingsclient component assistsettings)

assist_test(tst_settings_process integration Qt6::Gui)
target_compile_definitions(tst_settings_process PRIVATE ASSIST_SETTINGS_BINARY="$<TARGET_FILE:plasma-assist-settings>"
                                                        ASSIST_VERSION="${PROJECT_VERSION}")
add_dependencies(tst_settings_process plasma-assist-settings)
