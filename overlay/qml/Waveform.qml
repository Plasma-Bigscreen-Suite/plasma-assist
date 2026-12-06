// Five bars that follow the microphone level, beside a microphone glyph.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Shapes

Row {
    id: waveform

    required property var assist
    required property var appearance

    readonly property real unit: 8 * waveform.appearance.scale

    spacing: unit
    opacity: waveform.assist.listening ? 1 : 0

    Behavior on opacity {
        NumberAnimation { duration: waveform.appearance.fade }
    }

    Shape {
        objectName: "microphone"
        width: 4 * waveform.unit
        height: 8 * waveform.unit
        anchors.verticalCenter: parent.verticalCenter
        preferredRendererType: Shape.CurveRenderer

        ShapePath {
            strokeColor: "white"
            strokeWidth: 0.5 * waveform.unit
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            // The capsule.
            startX: waveform.unit; startY: 2 * waveform.unit
            PathArc { x: 3 * waveform.unit; y: 2 * waveform.unit; radiusX: waveform.unit; radiusY: waveform.unit }
            PathLine { x: 3 * waveform.unit; y: 4 * waveform.unit }
            PathArc { x: waveform.unit; y: 4 * waveform.unit; radiusX: waveform.unit; radiusY: waveform.unit }
            PathLine { x: waveform.unit; y: 2 * waveform.unit }
        }
        ShapePath {
            strokeColor: "white"
            strokeWidth: 0.5 * waveform.unit
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            // The cradle and the stand.
            startX: 0.25 * waveform.unit; startY: 4 * waveform.unit
            PathArc { x: 3.75 * waveform.unit; y: 4 * waveform.unit; radiusX: 1.75 * waveform.unit; radiusY: 1.75 * waveform.unit; direction: PathArc.Counterclockwise }
            PathMove { x: 2 * waveform.unit; y: 5.75 * waveform.unit }
            PathLine { x: 2 * waveform.unit; y: 7.5 * waveform.unit }
        }
    }

    Repeater {
        model: [0.5, 0.8, 1.0, 0.8, 0.5]

        Rectangle {
            required property real modelData


            anchors.verticalCenter: parent.verticalCenter
            width: 1.5 * waveform.unit
            height: waveform.unit * (1.5 + 8 * modelData * waveform.assist.level)
            radius: width / 2
            color: "white"

            Behavior on height {
                NumberAnimation { duration: waveform.appearance.duration(60) }
            }
        }
    }
}
