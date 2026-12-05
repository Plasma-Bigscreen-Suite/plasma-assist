// The glow, drawn by shaders/edgeglow.frag. Overlay.qml shows EdgeGlowFallback instead when the
// shader was not built or does not load on this graphics stack.
import QtQuick

ShaderEffect {
    id: effect

    required property var assist
    required property var appearance
    required property bool shaderAvailable

    property real time: 0
    property real level: effect.assist.glowLevel
    property real intensity: effect.appearance.intensity
    property real thickness: effect.appearance.glowThickness
    property vector2d resolution: Qt.vector2d(width, height)
    property color c0: effect.assist.state === "error" ? "#ff5a4f" : effect.appearance.colors[0]
    property color c1: effect.assist.state === "error" ? "#ff5a4f" : effect.appearance.colors[1]
    property color c2: effect.assist.state === "error" ? "#ff5a4f" : effect.appearance.colors[2]
    property color c3: effect.assist.state === "error" ? "#ff5a4f" : effect.appearance.colors[3]

    fragmentShader: effect.shaderAvailable ? "qrc:/plasma-assist/shaders/edgeglow.frag.qsb" : ""
    opacity: effect.assist.visible ? 1 : 0

    Behavior on opacity {
        NumberAnimation { duration: effect.appearance.fade }
    }
    Behavior on level {
        NumberAnimation { duration: effect.appearance.duration(80) }
    }

    NumberAnimation on time {
        objectName: "drift"
        running: effect.appearance.looping && effect.visible && effect.assist.visible
        from: 0
        to: 3600
        duration: 3600 * 1000
        loops: Animation.Infinite
    }
}
