// The glow without a shader: a gradient along each edge, in the first two colours.
import QtQuick

Item {
    id: fallback

    required property var assist
    required property var appearance

    readonly property real band: fallback.appearance.glowThickness * (0.6 + 0.4 * fallback.assist.glowLevel)
    readonly property color inner: "transparent"
    readonly property color outer: fallback.assist.state === "error" ? "#ff5a4f" : fallback.appearance.colors[0]
    readonly property color outerSecond: fallback.assist.state === "error" ? "#ff5a4f" : fallback.appearance.colors[1]

    opacity: fallback.assist.visible ? 1 : 0

    Behavior on opacity {
        NumberAnimation { duration: fallback.appearance.fade }
    }

    Rectangle {
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: fallback.band
        gradient: Gradient {
            GradientStop { position: 0; color: fallback.outer }
            GradientStop { position: 1; color: fallback.inner }
        }
    }
    Rectangle {
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: fallback.band
        gradient: Gradient {
            GradientStop { position: 0; color: fallback.inner }
            GradientStop { position: 1; color: fallback.outerSecond }
        }
    }
    Rectangle {
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        width: fallback.band
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: fallback.outer }
            GradientStop { position: 1; color: fallback.inner }
        }
    }
    Rectangle {
        anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
        width: fallback.band
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: fallback.inner }
            GradientStop { position: 1; color: fallback.outerSecond }
        }
    }
}
