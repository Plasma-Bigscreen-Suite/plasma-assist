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

    ResponsePanel {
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
