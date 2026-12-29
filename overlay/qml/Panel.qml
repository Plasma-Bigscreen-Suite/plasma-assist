// The compact panel along the right edge, inside the overscan margin, clear of the centre of the
// screen: the person's question at the top, smaller and softer; the answer beneath it, larger.
// While listening: the waveform and the live captions. It slides in from the right edge and leaves
// the same way; without full motion it fades. Bindings and animations only.
import QtQuick

Rectangle {
    id: panel

    required property var assist
    required property var appearance
    readonly property real padding: 28 * panel.appearance.scale
    readonly property real gap: 14 * panel.appearance.scale
    readonly property real restX: (parent ? parent.width : 0) - panel.appearance.margin - panel.width

    width: panel.appearance.panelWidth
    height: content.implicitHeight + 2 * panel.padding
    radius: 28 * panel.appearance.scale
    color: "#e6101418"
    x: panel.assist.visible || !panel.appearance.slides ? panel.restX : (parent ? parent.width : 0)
    opacity: panel.assist.visible ? 1 : 0

    Behavior on x {
        NumberAnimation { duration: panel.appearance.slide; easing.type: Easing.OutCubic }
    }
    Behavior on opacity {
        NumberAnimation { duration: panel.appearance.fade }
    }

    Column {
        id: content
        objectName: "content"
        x: panel.padding
        y: panel.padding
        width: panel.width - 2 * panel.padding
        spacing: panel.gap

        Waveform {
            objectName: "waveform"
            assist: panel.assist
            appearance: panel.appearance
            visible: panel.assist.hearing
        }

        Captions {
            objectName: "captions"
            width: parent.width
            assist: panel.assist
            appearance: panel.appearance
            visible: panel.assist.transcript !== "" && !panel.assist.transcriptFinal
        }

        Text {
            objectName: "question"
            width: parent.width
            text: panel.assist.question
            textFormat: Text.PlainText
            color: "#b4bec9"
            font.pixelSize: panel.appearance.questionPixelSize
            wrapMode: Text.WordWrap
            maximumLineCount: 2
            elide: Text.ElideRight
            visible: text !== ""
        }

        // The phone the turn came from, by the name its owner gave it.
        Text {
            objectName: "from"
            width: parent.width
            text: panel.assist.from
            textFormat: Text.PlainText
            color: "#b4bec9"
            font.pixelSize: panel.appearance.questionPixelSize
            elide: Text.ElideRight
            visible: text !== ""
        }

        Item {
            objectName: "response"
            width: parent.width
            height: answer.height + playback.height
            visible: panel.assist.response !== ""

            Text {
                id: answer
                objectName: "responseText"
                width: parent.width
                text: panel.assist.response
                textFormat: Text.PlainText
                color: "white"
                font.pixelSize: panel.appearance.responsePixelSize
                wrapMode: Text.WordWrap
                maximumLineCount: 6
                elide: Text.ElideRight
            }

            Item {
                id: playback
                y: answer.height
                width: parent.width
                height: playback.visible ? status.implicitHeight + panel.gap : 0
                visible: panel.assist.playbackStatus.length > 0

                Text {
                    id: status
                    objectName: "playbackStatus"
                    anchors.bottom: parent.bottom
                    width: parent.width
                    text: panel.assist.playbackStatus
                    color: "#ffd08a"
                    font.pixelSize: panel.appearance.questionPixelSize
                    elide: Text.ElideRight
                }
            }
        }

        // Push-to-talk: it listens for as long as the button is held, until words come. A
        // question asked back: a press answers it.
        Text {
            objectName: "holdPrompt"
            width: parent.width
            text: panel.assist.prompt
            color: "#9fd3ff"
            font.pixelSize: panel.appearance.questionPixelSize
            wrapMode: Text.WordWrap
            visible: panel.assist.prompt !== "" && panel.assist.transcript === ""
        }

        Text {
            objectName: "expandHint"
            width: parent.width
            text: panel.assist.expandHint
            color: "#9fd3ff"
            font.pixelSize: panel.appearance.questionPixelSize
            elide: Text.ElideRight
            visible: text !== ""
        }
    }
}
