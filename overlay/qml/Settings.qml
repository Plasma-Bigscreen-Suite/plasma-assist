// The settings window, for the remote: a status card on top, the sections on the left, the
// selected section's rows (or a sub-page) on the right and a hint bar at the bottom. Every key goes
// to the SettingsModel (C++), which decides what it does; this file only shows its state.
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls.Basic as Controls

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
    // Room around a list for its focused item, which grows by 1.5 % on each side.
    readonly property real focusRoomX: 24 * root.unit
    readonly property real focusRoomY: 10 * root.unit
    // The preview gives way when, with a large edge margin, it would leave the rows too little room.
    readonly property bool previewShown: root.settings.previewShown
                                         && root.width - 2 * root.marginX - 940 * root.unit >= 560 * root.unit
    readonly property bool subPage: root.settings.page === "choices" || root.settings.page === "confirm"
    // While the on-screen keyboard is up, the window keeps to the part above it: the text entry,
    // the message line and the hint bar, without the header, status card and sections.
    readonly property bool keyboardUp: root.settings.keyboardRect.height > 0
    readonly property real bottomEdge: root.keyboardUp
                                       ? Math.min(root.height - root.marginY, root.settings.keyboardRect.y - 16 * root.unit)
                                       : root.height - root.marginY

    focus: true
    Keys.onPressed: event => {
        event.accepted = root.settings.key(event.key, event.isAutoRepeat);
    }
    Keys.onReleased: event => {
        root.settings.release(event.key, event.isAutoRepeat);
    }

    Connections {
        target: root.settings
        // The text field has the keys while it has the focus; otherwise the window has them.
        function onFocusChanged() {
            if (root.settings.page !== "entry" || root.settings.entryButton >= 0)
                root.forceActiveFocus();
            else if (entry.visible)
                entry.forceActiveFocus();
        }
        function onFieldReset() {
            entry.text = root.settings.editText;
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
        // Above its neighbours, so nothing covers the outline.
        z: focusable.focused ? 1 : 0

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
        visible: !root.keyboardUp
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
        visible: !root.keyboardUp
        x: root.marginX
        y: header.y + header.height + 20 * root.unit
        width: root.width - 2 * root.marginX
        // Grows when a value needs a second line.
        height: Math.max(112 * root.unit, statusLines.height + 32 * root.unit)
        radius: 24 * root.unit
        color: root.cardColor

        Row {
            id: statusLines

            x: 32 * root.unit
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - 64 * root.unit

            Repeater {
                model: root.settings.status.length

                delegate: Column {
                    id: line

                    required property int index
                    readonly property var modelData: root.settings.status[line.index] ?? root.none

                    width: statusLines.width / Math.max(1, root.settings.status.length)
                    spacing: 4 * root.unit

                    Text {
                        width: parent.width - 16 * root.unit
                        text: line.modelData.label
                        color: root.secondaryColor
                        font.family: root.look.font
                        font.pixelSize: 22 * root.unit
                        wrapMode: Text.Wrap
                    }

                    Text {
                        width: parent.width - 16 * root.unit
                        text: line.modelData.value
                        textFormat: Text.PlainText
                        color: root.textColor
                        font.family: root.look.font
                        font.pixelSize: 28 * root.unit
                        wrapMode: Text.Wrap
                    }
                }
            }
        }
    }

    Item {
        id: body

        x: root.marginX
        y: root.keyboardUp ? root.marginY : statusCard.y + statusCard.height + 28 * root.unit
        width: root.width - 2 * root.marginX
        // Down to 60 px above the hint bar, clear of the message line.
        height: hintBar.y - 60 * root.unit - y

        // The sections. The gaps give way first; with a large edge margin the list scrolls with
        // the focus, as six sections of 88 px no longer fit.
        ListView {
            id: sectionColumn

            readonly property real sectionWidth: 420 * root.unit

            objectName: "settingsSections"
            visible: !root.keyboardUp
            x: -root.focusRoomX
            width: sectionWidth + 2 * root.focusRoomX
            height: body.height
            spacing: Math.max(4 * root.unit, Math.min(12 * root.unit,
                                                      (body.height - 2 * root.focusRoomY - root.settings.sections.length
                                                       * 88 * root.unit) / Math.max(1, root.settings.sections.length - 1)))
            clip: true
            interactive: false
            model: root.settings.sections.length
            currentIndex: root.settings.section
            highlight: Item {}
            highlightMoveDuration: root.settings.motionMs
            highlightMoveVelocity: -1
            highlightResizeDuration: 0
            highlightResizeVelocity: -1
            highlightRangeMode: ListView.ApplyRange
            // Every delegate made at once: where an item is never depends on an estimate.
            cacheBuffer: 100000
            topMargin: root.focusRoomY
            bottomMargin: root.focusRoomY
            preferredHighlightBegin: root.focusRoomY
            preferredHighlightEnd: height - root.focusRoomY

            delegate: Focusable {
                id: sectionItem

                required property int index
                readonly property var modelData: root.settings.sections[sectionItem.index] ?? root.none

                objectName: "section" + sectionItem.index
                transform: Translate { x: root.focusRoomX }
                width: sectionColumn.sectionWidth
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
                    wrapMode: Text.Wrap
                }
            }
        }

        // The selected section's rows.
        ListView {
            id: rows

            objectName: "settingsRows"
            x: sectionColumn.sectionWidth + 40 * root.unit - root.focusRoomX
            width: (root.previewShown ? body.width - 480 * root.unit : body.width) - x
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
            highlightMoveVelocity: -1
            // The range below holds the whole focused item at once, not a growing highlight.
            highlightResizeDuration: 0
            highlightResizeVelocity: -1
            highlightRangeMode: ListView.ApplyRange
            // Every delegate made at once: where an item is never depends on an estimate.
            cacheBuffer: 100000
            // The focused row, its outline and its larger size stay whole inside the list.
            topMargin: root.focusRoomY
            bottomMargin: root.focusRoomY
            preferredHighlightBegin: root.focusRoomY
            preferredHighlightEnd: height - root.focusRoomY

            delegate: Focusable {
                id: row

                required property int index
                readonly property var modelData: root.settings.rows[row.index] ?? root.none
                readonly property bool valueKind: row.modelData.kind === "choice" || row.modelData.kind === "stepper"
                readonly property bool pill: row.modelData.kind === "switch"
                                             && (row.modelData.value === "On" || row.modelData.value === "Off")
                readonly property bool meter: row.modelData.kind === "hold" && root.settings.testing
                // Only the warning about an update has an icon.
                readonly property string icon: row.modelData.icon ?? ""
                readonly property real iconRoom: row.icon !== "" ? 68 * root.unit : 0

                objectName: "row" + row.index
                // Room on both sides for the outline and the larger size; the list places its
                // delegates at x 0.
                transform: Translate { x: root.focusRoomX }
                width: rows.width - 2 * root.focusRoomX
                // A wide value (an address, a long choice, the level bar) goes under the text in a
                // narrow list.
                readonly property bool stacked: value.width > (row.width - 80 * root.unit) * 0.4
                // Grows when its explanation needs more lines.
                height: row.stacked ? rowText.height + value.height + 36 * root.unit
                                    : Math.max(104 * root.unit, rowText.height + 28 * root.unit)
                focused: root.settings.page === "rows" && root.settings.row === row.index
                opacity: row.modelData.enabled ? 1.0 : 0.6

                Image {
                    objectName: "rowIcon"
                    visible: row.icon !== ""
                    x: 28 * root.unit
                    anchors.verticalCenter: parent.verticalCenter
                    width: 48 * root.unit
                    height: width
                    sourceSize: Qt.size(width, height)
                    source: row.icon !== "" ? "image://icon/" + row.icon : ""
                }

                Column {
                    id: rowText

                    x: 28 * root.unit + row.iconRoom
                    y: row.stacked ? 14 * root.unit : (row.height - height) / 2
                    width: (row.stacked ? row.width - 56 * root.unit : row.width - 80 * root.unit - value.width) - row.iconRoom
                    spacing: 4 * root.unit

                    Text {
                        width: parent.width
                        text: row.modelData.label
                        color: row.modelData.kind === "danger" && !row.focused ? root.dangerColor : root.textColor
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        wrapMode: Text.Wrap
                    }

                    Text {
                        width: parent.width
                        text: row.modelData.hint
                        color: row.focused ? root.textColor : root.secondaryColor
                        font.family: root.look.font
                        font.pixelSize: 22 * root.unit
                        wrapMode: Text.Wrap
                    }
                }

                // A switch is drawn as one; other values as text, with arrows where Left and
                // Right change them; the microphone's level as a bar while it is tested.
                Rectangle {
                    id: value

                    x: row.width - 28 * root.unit - width
                    y: row.stacked ? rowText.y + rowText.height + 8 * root.unit : (row.height - height) / 2
                    width: row.pill ? 88 * root.unit : row.meter ? Math.min(320 * root.unit, row.width - 56 * root.unit)
                                                                 : valueText.width
                    height: row.pill ? 48 * root.unit : row.meter ? 20 * root.unit : valueText.height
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
                        width: Math.min(implicitWidth, row.width - 56 * root.unit)
                        horizontalAlignment: Text.AlignRight
                        wrapMode: Text.WrapAnywhere
                        text: row.valueKind ? "‹  " + row.modelData.value + "  ›" : row.modelData.value
                        textFormat: Text.PlainText
                        color: root.textColor
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        font.bold: true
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
            y: root.focusRoomY
            width: 448 * root.unit
            height: width * 9 / 16
            visible: root.previewShown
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

            x: root.keyboardUp ? 0 : sectionColumn.sectionWidth + 40 * root.unit
            width: (root.previewShown ? body.width - 480 * root.unit : body.width) - x
            height: body.height
            visible: root.subPage || root.settings.page === "entry"
            spacing: 12 * root.unit

            Text {
                id: pageTitle

                width: parent.width
                text: root.settings.pageTitle
                textFormat: Text.PlainText
                color: root.textColor
                font.family: root.look.font
                font.pixelSize: 40 * root.unit
                font.bold: true
                wrapMode: Text.Wrap
            }

            Text {
                id: pageHint

                width: parent.width
                text: root.settings.pageHint
                color: root.secondaryColor
                font.family: root.look.font
                font.pixelSize: 24 * root.unit
                wrapMode: Text.Wrap
            }

            ListView {
                id: items

                objectName: "settingsItems"
                x: -root.focusRoomX
                width: parent.width + root.focusRoomX
                height: subPageView.height - pageTitle.height - pageHint.height - 2 * subPageView.spacing
                visible: root.subPage
                spacing: 12 * root.unit
                clip: true
                interactive: false
                model: root.settings.items.length
                currentIndex: root.settings.item
                highlight: Item {}
                highlightMoveDuration: root.settings.motionMs
                highlightMoveVelocity: -1
                highlightResizeDuration: 0
                highlightResizeVelocity: -1
                highlightRangeMode: ListView.ApplyRange
                cacheBuffer: 100000
                topMargin: root.focusRoomY
                bottomMargin: root.focusRoomY
                preferredHighlightBegin: root.focusRoomY
                preferredHighlightEnd: height - root.focusRoomY

                delegate: Focusable {
                    id: entryItem

                    required property int index
                    readonly property var modelData: root.settings.items[entryItem.index] ?? root.none

                    objectName: "item" + entryItem.index
                    transform: Translate { x: root.focusRoomX }
                    width: items.width - 2 * root.focusRoomX
                    // Grows when its label needs more lines.
                    height: Math.max(88 * root.unit, itemLabel.implicitHeight + 32 * root.unit)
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
                        id: itemLabel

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
                        wrapMode: Text.Wrap
                    }
                }
            }

            // The text entry: the field takes a keyboard's keys at once; OK on it opens the
            // on-screen keyboard (never the focus alone). Its buttons are under it.
            Focusable {
                id: entryBox

                objectName: "settingsEntryBox"
                width: parent.width - root.focusRoomX
                height: 96 * root.unit
                visible: root.settings.page === "entry"
                focused: root.settings.entryButton < 0
                selected: true

                Controls.TextField {
                    id: entry

                    objectName: "settingsEntry"
                    anchors.fill: parent
                    anchors.leftMargin: 28 * root.unit
                    anchors.rightMargin: 28 * root.unit
                    verticalAlignment: TextInput.AlignVCenter
                    // Qt owns editor, placeholder and accessibility behavior; the controller
                    // retains remote-key routing and when the on-screen keyboard opens.
                    background: null
                    padding: 0
                    placeholderText: root.settings.editPlaceholder
                    placeholderTextColor: "#8a93a6"
                    Accessible.name: root.settings.pageTitle
                    Accessible.description: root.settings.editPlaceholder
                    // Gaining the focus must not open the on-screen keyboard.
                    activeFocusOnPress: false
                    color: root.textColor
                    selectionColor: root.look.accent
                    font.family: root.look.font
                    font.pixelSize: 32 * root.unit
                    clip: true
                    inputMethodHints: root.settings.editHints
                    // A secret is never shown, and never put back into the field.
                    echoMode: root.settings.editSecret ? TextInput.Password : TextInput.Normal
                    onVisibleChanged: {
                        if (entry.visible && root.settings.entryButton < 0)
                            entry.forceActiveFocus();
                    }
                    onTextChanged: root.settings.edited(entry.text)
                    Keys.onPressed: event => {
                        event.accepted = root.settings.key(event.key, event.isAutoRepeat);
                    }

                }
            }

            Row {
                objectName: "settingsEntryButtons"
                visible: root.settings.page === "entry"
                topPadding: 8 * root.unit
                spacing: 24 * root.unit

                Repeater {
                    model: root.settings.entryButtons.length

                    delegate: Focusable {
                        id: entryButton

                        required property int index

                        objectName: "settingsEntryButton"
                        width: Math.max(240 * root.unit, buttonLabel.implicitWidth + 64 * root.unit)
                        height: 88 * root.unit
                        focused: root.settings.entryButton === entryButton.index

                        Text {
                            id: buttonLabel

                            anchors.centerIn: parent
                            text: root.settings.entryButtons[entryButton.index] ?? ""
                            color: root.textColor
                            font.family: root.look.font
                            font.pixelSize: 30 * root.unit
                            font.bold: entryButton.focused
                        }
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
        y: root.bottomEdge - height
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
