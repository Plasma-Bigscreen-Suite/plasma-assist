// The microphone dot: shown while audio goes to Home Assistant and nothing else is on screen
// (wake word mode "home_assistant").
import QtQuick

Rectangle {
    id: dot

    required property var assist
    required property var appearance
    required property bool shaderAvailable

    objectName: "dot"
    radius: width / 2
    color: "#cc101418"
    border.color: "#ff5a4f"
    border.width: 3 * dot.appearance.scale

    Rectangle {
        objectName: "dotLight"
        anchors.centerIn: parent
        width: parent.width * 0.4
        height: width
        radius: width / 2
        color: "#ff5a4f"
    }
}
