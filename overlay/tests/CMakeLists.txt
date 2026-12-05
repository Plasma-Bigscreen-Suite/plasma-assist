find_package(Qt6 REQUIRED COMPONENTS Test)

# assist_test(<name> <level> <libraries...>): tests/<level>/<name>.cpp, labelled with its level.
function(assist_test name level)
    add_executable(${name} ${level}/${name}.cpp)
    target_link_libraries(${name} PRIVATE Qt6::Test ${ARGN})
    assist_flags(${name})
    add_test(NAME ${name} COMMAND ${name})
    set_tests_properties(${name} PROPERTIES LABELS ${level} ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
endfunction()

assist_test(tst_assistmodel unit assistcore)
assist_test(tst_appearance unit assistcore)
assist_test(tst_demo unit assistcore)

assist_test(tst_assistclient component assistservice)
assist_test(tst_layerwindow component assistservice)
