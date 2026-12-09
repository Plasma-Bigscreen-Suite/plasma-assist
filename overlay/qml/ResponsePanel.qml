// Home Assistant's answer, at most five lines, and a short line when it could not be spoken.
import QtQuick

Rectangle {
    id: panel

    required property var assist
    required property var appearance
    property real maximumWidth: 1000
    readonly property real padding: 28 * panel.appearance.scale

    width: Math.min(panel.maximumWidth, answer.implicitWidth + 2 * panel.padding)
    height: answer.height + playback.height + 2 * panel.padding
    radius: 28 * panel.appearance.scale
    color: "#cc101418"
    opacity: panel.visible ? 1 : 0

    Behavior on opacity {
        NumberAnimation { duration: panel.appearance.fade }
    }

    Text {
        id: answer
        objectName: "responseText"
        x: panel.padding
        y: panel.padding
        width: panel.width - 2 * panel.padding
        text: panel.assist.response
        color: "white"
        font.pixelSize: panel.appearance.responsePixelSize
        wrapMode: Text.WordWrap
        maximumLineCount: 5
        elide: Text.ElideRight
    }

    Item {
        id: playback
        x: panel.padding
        y: answer.y + answer.height
        width: answer.width
        height: playback.visible ? status.implicitHeight + panel.padding / 2 : 0
        visible: panel.assist.playbackStatus.length > 0

        Text {
            id: status
            objectName: "playbackStatus"
            anchors.bottom: parent.bottom
            width: parent.width
            text: panel.assist.playbackStatus
            color: "#ffd08a"
            font.pixelSize: panel.appearance.responsePixelSize * 0.6
            elide: Text.ElideRight
        }
    }
}
