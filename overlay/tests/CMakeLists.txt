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

assist_test(tst_process integration)
target_compile_definitions(tst_process PRIVATE ASSIST_OVERLAY_BINARY="$<TARGET_FILE:plasma-assist-overlay>"
                                               ASSIST_VERSION="${PROJECT_VERSION}")
add_dependencies(tst_process plasma-assist-overlay)

assist_test(tst_with_service integration assistsettings)
target_compile_definitions(tst_with_service PRIVATE ASSIST_SOURCE_DIR="${PROJECT_SOURCE_DIR}/.."
                                                    ASSIST_SETTINGS_BINARY="$<TARGET_FILE:plasma-assist-settings>")
add_dependencies(tst_with_service plasma-assist-settings)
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
