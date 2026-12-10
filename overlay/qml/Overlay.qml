// The full-screen surface: the glow along the edges and the compact panel along the right edge.
// It takes no input: the centre of the screen stays clear and the application keeps the keyboard.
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

    Panel {
        objectName: "panel"
        anchors.bottom: parent.bottom
        anchors.bottomMargin: root.appearance.margin
        assist: root.assist
        appearance: root.appearance
    }
}
