// The full-screen surface: the glow along the edges, the waveform, the captions and the answer.
// Bindings and animations only; every decision is in AssistModel and AppearanceObject.
import QtQuick

Item {
    id: root

    required property var assist
    required property var appearance
    required property bool shaderAvailable

    EdgeGlow {
        id: glow
        objectName: "glow"
        anchors.fill: parent
        assist: root.assist
        appearance: root.appearance
        shaderAvailable: root.shaderAvailable
        visible: root.shaderAvailable && status !== ShaderEffect.Error
    }

    EdgeGlowFallback {
        objectName: "glowFallback"
        anchors.fill: parent
        assist: root.assist
        appearance: root.appearance
        visible: !glow.visible
    }

    Waveform {
        objectName: "waveform"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: root.appearance.margin
        assist: root.assist
        appearance: root.appearance
        visible: root.assist.listening
    }

    Captions {
        objectName: "captions"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: root.appearance.margin + 140 * root.appearance.scale
        width: parent.width * 0.7
        assist: root.assist
        appearance: root.appearance
        visible: root.assist.transcript !== "" && root.assist.response === ""
    }

    // Push-to-talk: says that it listens for as long as the button is held, until words come.
    // A question asked back: says that a press answers it, above the question.
    Text {
        objectName: "holdPrompt"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: responsePanel.visible ? responsePanel.top : parent.bottom
        anchors.bottomMargin: responsePanel.visible ? 24 * root.appearance.scale : root.appearance.margin + 140 * root.appearance.scale
        width: parent.width * 0.7
        text: root.assist.prompt
        color: "white"
        style: Text.Outline
        styleColor: "#99000000"
        font.pixelSize: root.appearance.captionPixelSize
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        opacity: root.assist.prompt !== "" && root.assist.transcript === "" ? 1 : 0
        visible: opacity > 0

        Behavior on opacity {
            NumberAnimation { duration: root.appearance.fade }
        }
    }

    ResponsePanel {
        id: responsePanel
        objectName: "response"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: root.appearance.margin + 40 * root.appearance.scale
        maximumWidth: parent.width * 0.7
        assist: root.assist
        appearance: root.appearance
        visible: root.assist.response !== ""
    }
}
