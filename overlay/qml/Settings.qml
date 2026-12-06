// The settings window, for the remote: a status card on top, the sections on the left, the
// selected section's rows (or a sub-page) on the right and a hint bar at the bottom. Every key goes
// to the SettingsModel (C++), which decides what it does; this file only shows its state.
pragma ComponentBehavior: Bound

import QtQuick

Item {
    id: root

    required property var settings
    required property var look

    // Sizes are given at 1080p.
    readonly property real unit: height / 1080
    readonly property real marginX: width * root.settings.overscan + 48 * root.unit
    readonly property real marginY: height * root.settings.overscan + 28 * root.unit
    readonly property color cardColor: "#1d2433"
    readonly property color raisedColor: "#2a3346"
    readonly property color textColor: "#ffffff"
    readonly property color secondaryColor: "#c9d0dc"
    readonly property color dangerColor: "#ff8a80"
    // What a delegate shows while the list it belongs to is being replaced.
    readonly property var none: ({"label": "", "value": "", "hint": "", "kind": "", "title": "", "icon": "",
                                  "enabled": true, "selected": false, "destructive": false})
    readonly property bool subPage: root.settings.page === "choices" || root.settings.page === "confirm"

    focus: true
    Keys.onPressed: event => {
        event.accepted = root.settings.key(event.key, event.isAutoRepeat);
    }
    Keys.onReleased: event => {
        root.settings.release(event.key, event.isAutoRepeat);
    }

    Connections {
        target: root.settings
        // Leaving the text entry gives the keys back to the window.
        function onFocusChanged() {
            if (root.settings.page !== "entry")
                root.forceActiveFocus();
        }
    }

    // A dimmed backdrop.
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#141a26" }
            GradientStop { position: 1.0; color: "#07090d" }
        }
    }

    // The focus: a bright outline, the system's highlight colour (darkened, so white text keeps its
    // contrast) and a slightly larger size.
    component Focusable: Rectangle {
        id: focusable

        property bool focused: false
        property bool selected: false

        radius: 20 * root.unit
        color: focusable.focused ? Qt.darker(root.look.accent, 1.6) : focusable.selected ? root.raisedColor
                                                                                           : root.cardColor
        border.width: focusable.focused ? 4 * root.unit : 0
        border.color: "#ffffff"
        scale: focusable.focused ? 1.03 : 1.0

        Behavior on scale {
            NumberAnimation { duration: root.settings.motionMs; easing.type: Easing.OutCubic }
        }
        Behavior on color {
            ColorAnimation { duration: root.settings.motionMs }
        }
    }

    Row {
        id: header

        x: root.marginX
        y: root.marginY
        spacing: 20 * root.unit

        Image {
            width: 56 * root.unit
            height: width
            sourceSize: Qt.size(width, height)
            source: "image://icon/audio-input-microphone"
        }

        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "Assist Settings"
            color: root.textColor
            font.family: root.look.font
            font.pixelSize: 44 * root.unit
            font.bold: true
        }
    }

    Rectangle {
        id: statusCard

        objectName: "settingsStatus"
        x: root.marginX
        y: header.y + header.height + 20 * root.unit
        width: root.width - 2 * root.marginX
        height: 112 * root.unit
        radius: 24 * root.unit
        color: root.cardColor

        Row {
            anchors.fill: parent
            anchors.leftMargin: 32 * root.unit
            anchors.rightMargin: 32 * root.unit

            Repeater {
                model: root.settings.status.length

                delegate: Column {
                    id: line

                    required property int index
                    readonly property var modelData: root.settings.status[line.index] ?? root.none

                    anchors.verticalCenter: parent.verticalCenter
                    width: (statusCard.width - 64 * root.unit) / Math.max(1, root.settings.status.length)
                    spacing: 4 * root.unit

                    Text {
                        width: parent.width - 16 * root.unit
                        text: line.modelData.label
                        color: root.secondaryColor
                        font.family: root.look.font
                        font.pixelSize: 22 * root.unit
                        elide: Text.ElideRight
                    }

                    Text {
                        width: parent.width - 16 * root.unit
                        text: line.modelData.value
                        textFormat: Text.PlainText
                        color: root.textColor
                        font.family: root.look.font
                        font.pixelSize: 28 * root.unit
                        elide: Text.ElideRight
                    }
                }
            }
        }
    }

    Item {
        id: body

        x: root.marginX
        y: statusCard.y + statusCard.height + 28 * root.unit
        width: root.width - 2 * root.marginX
        // Six sections of 88 px fit above the message line.
        height: hintBar.y - 60 * root.unit - y

        // The sections.
        Column {
            id: sectionColumn

            objectName: "settingsSections"
            width: 420 * root.unit
            spacing: 8 * root.unit

            Repeater {
                model: root.settings.sections.length

                delegate: Focusable {
                    id: sectionItem

                    required property int index
                    readonly property var modelData: root.settings.sections[sectionItem.index] ?? root.none

                    objectName: "section" + sectionItem.index
                    width: sectionColumn.width
                    height: 88 * root.unit
                    focused: root.settings.page === "sections" && root.settings.section === sectionItem.index
                    selected: root.settings.section === sectionItem.index

                    Image {
                        id: sectionIcon

                        x: 24 * root.unit
                        anchors.verticalCenter: parent.verticalCenter
                        width: 48 * root.unit
                        height: width
                        sourceSize: Qt.size(width, height)
                        source: "image://icon/" + sectionItem.modelData.icon
                    }

                    Text {
                        anchors.left: sectionIcon.right
                        anchors.leftMargin: 20 * root.unit
                        anchors.right: parent.right
                        anchors.rightMargin: 20 * root.unit
                        anchors.verticalCenter: parent.verticalCenter
                        text: sectionItem.modelData.title
                        color: root.textColor
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        font.bold: sectionItem.selected
                        elide: Text.ElideRight
                    }
                }
            }
        }

        // The selected section's rows.
        ListView {
            id: rows

            objectName: "settingsRows"
            x: sectionColumn.width + 40 * root.unit
            width: (root.settings.previewShown ? body.width - 480 * root.unit : body.width) - x
            height: body.height
            visible: root.settings.page === "sections" || root.settings.page === "rows"
            opacity: root.settings.page === "rows" ? 1.0 : 0.75
            spacing: 14 * root.unit
            clip: true
            interactive: false
            // A count, not the list: a changed value must not reset the list.
            model: root.settings.rows.length
            currentIndex: root.settings.row
            highlight: Item {}
            highlightMoveDuration: root.settings.motionMs
            highlightRangeMode: ListView.ApplyRange
            // Room for the focused row's larger size and outline.
            topMargin: 4 * root.unit
            bottomMargin: 4 * root.unit
            preferredHighlightBegin: 0
            preferredHighlightEnd: height - topMargin - bottomMargin

            delegate: Focusable {
                id: row

                required property int index
                readonly property var modelData: root.settings.rows[row.index] ?? root.none
                readonly property bool valueKind: row.modelData.kind === "choice" || row.modelData.kind === "stepper"
                readonly property bool pill: row.modelData.kind === "switch"
                                             && (row.modelData.value === "On" || row.modelData.value === "Off")
                readonly property bool meter: row.modelData.kind === "hold" && root.settings.testing

                objectName: "row" + row.index
                x: 20 * root.unit
                width: rows.width - 40 * root.unit
                height: 104 * root.unit
                focused: root.settings.page === "rows" && root.settings.row === row.index
                opacity: row.modelData.enabled ? 1.0 : 0.6

                Column {
                    anchors.left: parent.left
                    anchors.leftMargin: 28 * root.unit
                    anchors.right: value.left
                    anchors.rightMargin: 24 * root.unit
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4 * root.unit

                    Text {
                        width: parent.width
                        text: row.modelData.label
                        color: row.modelData.kind === "danger" && !row.focused ? root.dangerColor : root.textColor
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        elide: Text.ElideRight
                    }

                    Text {
                        width: parent.width
                        text: row.modelData.hint
                        color: row.focused ? root.textColor : root.secondaryColor
                        font.family: root.look.font
                        font.pixelSize: 22 * root.unit
                        elide: Text.ElideRight
                    }
                }

                // A switch is drawn as one; other values as text, with arrows where Left and
                // Right change them; the microphone's level as a bar while it is tested.
                Rectangle {
                    id: value

                    anchors.right: parent.right
                    anchors.rightMargin: 28 * root.unit
                    anchors.verticalCenter: parent.verticalCenter
                    width: row.pill ? 88 * root.unit : row.meter ? 320 * root.unit
                                                                 : Math.min(valueText.implicitWidth, row.width * 0.45)
                    height: row.pill ? 48 * root.unit : row.meter ? 20 * root.unit : valueText.implicitHeight
                    radius: height / 2
                    color: row.meter ? "#5a6478" : !row.pill ? "transparent"
                                                             : row.modelData.value === "On" ? "#4caf50" : "#5a6478"

                    Rectangle {
                        visible: row.pill
                        width: 40 * root.unit
                        height: width
                        radius: width / 2
                        anchors.verticalCenter: parent.verticalCenter
                        x: row.modelData.value === "On" ? parent.width - width - 4 * root.unit : 4 * root.unit
                        color: "#ffffff"

                        Behavior on x {
                            NumberAnimation { duration: root.settings.motionMs }
                        }
                    }

                    Rectangle {
                        objectName: "meter"
                        visible: row.meter
                        width: parent.width * root.settings.level
                        height: parent.height
                        radius: height / 2
                        color: "#4caf50"
                    }

                    Text {
                        id: valueText

                        visible: !row.pill && !row.meter
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width
                        horizontalAlignment: Text.AlignRight
                        text: row.valueKind ? "‹  " + row.modelData.value + "  ›" : row.modelData.value
                        textFormat: Text.PlainText
                        color: root.textColor
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        font.bold: true
                        elide: Text.ElideMiddle
                    }
                }
            }
        }

        // The overlay as it would look with these settings: the glow along the edges and a caption
        // inside the edge margin.
        Rectangle {
            id: preview

            readonly property var glow: root.settings.preview
            readonly property real factor: width / 1920

            objectName: "settingsPreview"
            anchors.right: parent.right
            width: 448 * root.unit
            height: width * 9 / 16
            visible: root.settings.previewShown
            radius: 12 * root.unit
            color: "#000000"
            border.width: 3 * root.unit
            border.color: "#5a6478"
            clip: true

            Repeater {
                model: preview.glow.colors.length > 0 ? 4 : 0

                Rectangle {
                    id: edge

                    required property int index
                    readonly property bool across: edge.index % 2 === 0
                    readonly property real thickness: 64 * preview.factor * Math.max(0.2, preview.glow.intensity)

                    x: edge.index === 1 ? preview.width - edge.width : 0
                    y: edge.index === 2 ? preview.height - edge.height : 0
                    width: edge.across ? preview.width : edge.thickness
                    height: edge.across ? edge.thickness : preview.height
                    opacity: preview.glow.intensity
                    gradient: Gradient {
                        orientation: edge.across ? Gradient.Horizontal : Gradient.Vertical
                        GradientStop { position: 0; color: preview.glow.colors[edge.index] }
                        GradientStop { position: 1; color: preview.glow.colors[(edge.index + 1) % 4] }
                    }

                    SequentialAnimation on opacity {
                        running: preview.glow.looping && preview.visible
                        loops: Animation.Infinite
                        NumberAnimation { to: 0.4; duration: 1600 }
                        NumberAnimation { to: preview.glow.intensity; duration: 1600 }
                    }
                }
            }

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: (root.settings.overscan * 1080 + 80) * preview.factor
                visible: preview.glow.captions
                text: "Turn on the lights"
                color: root.textColor
                font.family: root.look.font
                font.pixelSize: Math.max(1, 44 * preview.factor * root.settings.textScale)
            }

            // The edge margin.
            Rectangle {
                anchors.fill: parent
                anchors.margins: root.settings.overscan * preview.height
                color: "transparent"
                border.width: 1
                border.color: "#8a93a6"
            }
        }

        Text {
            anchors.top: preview.bottom
            anchors.topMargin: 12 * root.unit
            anchors.horizontalCenter: preview.horizontalCenter
            visible: preview.visible
            text: "Preview"
            color: root.secondaryColor
            font.family: root.look.font
            font.pixelSize: 22 * root.unit
        }

        // A sub-page: the values of a choice, a text entry, a confirmation.
        Column {
            id: subPageView

            x: rows.x
            width: (root.settings.previewShown ? body.width - 480 * root.unit : body.width) - x
            height: body.height
            visible: root.subPage || root.settings.page === "entry"
            spacing: 12 * root.unit

            Text {
                width: parent.width
                text: root.settings.pageTitle
                textFormat: Text.PlainText
                color: root.textColor
                font.family: root.look.font
                font.pixelSize: 40 * root.unit
                font.bold: true
                elide: Text.ElideRight
            }

            Text {
                width: parent.width
                text: root.settings.pageHint
                color: root.secondaryColor
                font.family: root.look.font
                font.pixelSize: 24 * root.unit
                elide: Text.ElideRight
            }

            ListView {
                id: items

                objectName: "settingsItems"
                width: parent.width
                height: subPageView.height - 120 * root.unit
                visible: root.subPage
                spacing: 12 * root.unit
                clip: true
                interactive: false
                model: root.settings.items.length
                currentIndex: root.settings.item
                highlight: Item {}
                highlightMoveDuration: root.settings.motionMs
                highlightRangeMode: ListView.ApplyRange
                topMargin: 4 * root.unit
                bottomMargin: 4 * root.unit
                preferredHighlightBegin: 0
                preferredHighlightEnd: height - topMargin - bottomMargin

                delegate: Focusable {
                    id: entryItem

                    required property int index
                    readonly property var modelData: root.settings.items[entryItem.index] ?? root.none

                    objectName: "item" + entryItem.index
                    x: 20 * root.unit
                    width: items.width - 40 * root.unit
                    height: 88 * root.unit
                    focused: root.settings.item === entryItem.index

                    Rectangle {
                        id: mark

                        x: 28 * root.unit
                        anchors.verticalCenter: parent.verticalCenter
                        width: 20 * root.unit
                        height: width
                        radius: width / 2
                        color: entryItem.modelData.selected ? root.textColor : "transparent"
                        border.width: 2 * root.unit
                        border.color: entryItem.modelData.selected ? root.textColor : "transparent"
                    }

                    Text {
                        anchors.left: mark.right
                        anchors.leftMargin: 20 * root.unit
                        anchors.right: parent.right
                        anchors.rightMargin: 28 * root.unit
                        anchors.verticalCenter: parent.verticalCenter
                        text: entryItem.modelData.label
                        textFormat: Text.PlainText
                        color: entryItem.modelData.destructive && !entryItem.focused ? root.dangerColor
                                                                                      : root.textColor
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        font.bold: entryItem.modelData.selected
                        elide: Text.ElideMiddle
                    }
                }
            }

            // The text entry; the on-screen keyboard opens for it.
            Rectangle {
                width: parent.width
                height: 96 * root.unit
                visible: root.settings.page === "entry"
                radius: 20 * root.unit
                color: root.raisedColor
                border.width: 4 * root.unit
                border.color: "#ffffff"

                TextInput {
                    id: entry

                    objectName: "settingsEntry"
                    anchors.fill: parent
                    anchors.leftMargin: 28 * root.unit
                    anchors.rightMargin: 28 * root.unit
                    verticalAlignment: TextInput.AlignVCenter
                    focus: root.settings.page === "entry"
                    color: root.textColor
                    selectionColor: root.look.accent
                    font.family: root.look.font
                    font.pixelSize: 32 * root.unit
                    clip: true
                    echoMode: root.settings.editSecret ? TextInput.Password : TextInput.Normal
                    inputMethodHints: root.settings.editHints
                    onVisibleChanged: {
                        entry.text = root.settings.editText;
                        // A focused text field opens Plasma's on-screen keyboard.
                        if (entry.visible)
                            entry.forceActiveFocus();
                    }
                    Keys.onPressed: event => {
                        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                            root.settings.submitText(entry.text);
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Escape || event.key === Qt.Key_Back) {
                            event.accepted = root.settings.key(event.key, false);
                        }
                    }

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: entry.text.length === 0
                        text: root.settings.editPlaceholder
                        color: "#8a93a6"
                        font.family: root.look.font
                        font.pixelSize: 32 * root.unit
                    }
                }
            }
        }
    }

    Text {
        objectName: "settingsMessage"
        x: root.marginX
        width: root.width - 2 * root.marginX
        anchors.bottom: hintBar.top
        anchors.bottomMargin: 16 * root.unit
        text: root.settings.message
        textFormat: Text.PlainText
        color: root.textColor
        font.family: root.look.font
        font.pixelSize: 28 * root.unit
        elide: Text.ElideRight
    }

    Rectangle {
        id: hintBar

        objectName: "settingsHint"
        x: root.marginX
        y: root.height - root.marginY - height
        width: root.width - 2 * root.marginX
        height: 60 * root.unit
        radius: height / 2
        color: root.cardColor

        Text {
            anchors.centerIn: parent
            width: parent.width - 48 * root.unit
            horizontalAlignment: Text.AlignHCenter
            text: root.settings.hint
            color: root.secondaryColor
            font.family: root.look.font
            font.pixelSize: 24 * root.unit
            elide: Text.ElideRight
        }
    }
}
