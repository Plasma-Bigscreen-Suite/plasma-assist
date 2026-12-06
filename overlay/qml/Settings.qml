// The settings window, for the remote from across the room. Status on top, the sections on the
// left, the chosen section's settings on the right, what the keys do at the bottom. Every value and
// every decision comes from SettingsModel (C++): this file binds to it and hands it the keys.
// Sizes are for 1080 lines and scale with the window.
pragma ComponentBehavior: Bound

import QtQuick

Rectangle {
    id: root

    required property var settings
    required property var look

    readonly property real unit: height / 1080
    readonly property color text: "#ffffff"
    readonly property color secondary: "#c3cddb"
    readonly property color card: "#1c2430"
    readonly property color cardFocus: "#34445e"
    readonly property color danger: "#ff9a8f"
    readonly property string area: root.settings.area

    // The dimmed backdrop: the desktop shows faintly through it.
    color: "#eb0d1117"
    focus: true

    onAreaChanged: {
        if (root.area === "editor") {
            entry.text = root.settings.editText;
            // A focused text field opens Plasma's on-screen keyboard.
            entry.forceActiveFocus();
        } else {
            root.forceActiveFocus();
        }
    }

    Keys.onPressed: event => {
        event.accepted = root.settings.press(event.key, event.isAutoRepeat);
    }
    Keys.onReleased: event => {
        root.settings.release(event.key, event.isAutoRepeat);
    }

    // What every focusable card looks like: larger, outlined and lighter when it has the focus.
    component Card: Rectangle {
        id: card

        property bool focused: false

        radius: 20 * root.unit
        color: card.focused ? root.cardFocus : root.card
        border.width: card.focused ? 4 * root.unit : 0
        border.color: root.text
        scale: card.focused ? 1.02 : 1

        Behavior on scale {
            NumberAnimation { duration: root.settings.fade }
        }

        Rectangle {
            width: 8 * root.unit
            height: parent.height - 32 * root.unit
            anchors.left: parent.left
            anchors.leftMargin: 10 * root.unit
            anchors.verticalCenter: parent.verticalCenter
            radius: width / 2
            color: root.look.accent
            visible: card.focused
        }
    }

    // Inside the overscan margin of 5 %: nothing important goes there.
    Item {
        id: safe

        anchors.fill: parent
        anchors.leftMargin: 96 * root.unit
        anchors.rightMargin: 96 * root.unit
        anchors.topMargin: 54 * root.unit
        anchors.bottomMargin: 54 * root.unit

        Row {
            id: header

            spacing: 20 * root.unit

            Image {
                width: 56 * root.unit
                height: width
                sourceSize: Qt.size(width, height)
                source: "image://icon/audio-input-microphone|microphone-sensitivity-high"
                anchors.verticalCenter: parent.verticalCenter
            }

            Text {
                text: "Assist Settings"
                color: root.text
                font.family: root.look.font
                font.pixelSize: 44 * root.unit
                font.bold: true
            }
        }

        Rectangle {
            id: statusCard

            objectName: "status"
            anchors.top: header.bottom
            anchors.topMargin: 20 * root.unit
            width: parent.width
            height: 168 * root.unit
            radius: 20 * root.unit
            color: root.card

            Grid {
                anchors.fill: parent
                anchors.margins: 24 * root.unit
                columns: 4
                rowSpacing: 16 * root.unit

                Repeater {
                    model: root.settings.status.length

                    Column {
                        id: fact

                        required property int index
                        readonly property var item: root.settings.status[fact.index]

                        width: (statusCard.width - 48 * root.unit) / 4

                        Text {
                            text: fact.item.label
                            color: root.secondary
                            font.family: root.look.font
                            font.pixelSize: 22 * root.unit
                        }

                        Text {
                            width: parent.width - 16 * root.unit
                            text: (fact.item.good ? "✓ " : "! ") + fact.item.value
                            color: fact.item.good ? root.text : "#ffd27a"
                            font.family: root.look.font
                            font.pixelSize: 28 * root.unit
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        ListView {
            id: sectionList

            objectName: "sections"
            anchors.top: statusCard.bottom
            anchors.topMargin: 28 * root.unit
            anchors.bottom: hintBar.top
            anchors.bottomMargin: 16 * root.unit
            width: 440 * root.unit
            spacing: 8 * root.unit
            interactive: false
            model: root.settings.sections.length
            currentIndex: root.settings.section

            delegate: Card {
                id: sectionCard

                required property int index
                readonly property var item: root.settings.sections[sectionCard.index]

                objectName: "section" + sectionCard.index
                x: 12 * root.unit
                width: ListView.view.width - 24 * root.unit
                height: 84 * root.unit
                focused: root.area === "sections" && ListView.isCurrentItem
                color: sectionCard.focused ? root.cardFocus
                     : ListView.isCurrentItem ? "#263142" : "transparent"

                Row {
                    anchors.left: parent.left
                    anchors.leftMargin: 32 * root.unit
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 20 * root.unit

                    Image {
                        width: 48 * root.unit
                        height: width
                        sourceSize: Qt.size(width, height)
                        source: "image://icon/" + sectionCard.item.icon
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    Text {
                        text: sectionCard.item.title
                        color: root.text
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
        }

        ListView {
            id: rowList

            objectName: "rows"
            anchors.top: sectionList.top
            anchors.bottom: message.top
            anchors.bottomMargin: 8 * root.unit
            anchors.left: sectionList.right
            anchors.leftMargin: 20 * root.unit
            width: (safe.width - sectionList.width - 20 * root.unit) * (preview.visible ? 0.64 : 1)
            topMargin: 8 * root.unit
            bottomMargin: 8 * root.unit
            spacing: 12 * root.unit
            interactive: false
            clip: true
            // A count, not the list: a changed value keeps the delegates and the focus.
            model: root.settings.rows.length
            currentIndex: root.settings.row
            highlight: Item {}
            highlightMoveDuration: root.settings.fade
            preferredHighlightBegin: 16 * root.unit
            preferredHighlightEnd: height - 120 * root.unit
            highlightRangeMode: ListView.ApplyRange

            delegate: Card {
                id: rowCard

                required property int index
                readonly property var item: root.settings.rows[rowCard.index]

                objectName: "row" + rowCard.index
                width: ListView.view.width - 32 * root.unit
                x: 16 * root.unit
                height: 104 * root.unit
                focused: root.area === "rows" && ListView.isCurrentItem

                Column {
                    anchors.left: parent.left
                    anchors.leftMargin: 36 * root.unit
                    anchors.right: valueArea.left
                    anchors.rightMargin: 24 * root.unit
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4 * root.unit

                    Text {
                        width: parent.width
                        text: rowCard.item.label
                        color: rowCard.item.kind === "danger" ? root.danger : root.text
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        elide: Text.ElideRight
                    }

                    Text {
                        width: parent.width
                        text: rowCard.item.help
                        color: root.secondary
                        font.family: root.look.font
                        font.pixelSize: 22 * root.unit
                        elide: Text.ElideRight
                    }
                }

                Column {
                    id: valueArea

                    anchors.right: parent.right
                    anchors.rightMargin: 28 * root.unit
                    anchors.verticalCenter: parent.verticalCenter
                    width: 280 * root.unit
                    spacing: 10 * root.unit

                    Text {
                        width: parent.width
                        horizontalAlignment: Text.AlignRight
                        text: rowCard.focused && rowCard.item.kind === "choice"
                              ? "‹  " + rowCard.item.value + "  ›" : rowCard.item.value
                        color: root.text
                        font.family: root.look.font
                        font.pixelSize: 30 * root.unit
                        font.bold: rowCard.focused
                        elide: Text.ElideLeft
                    }

                    // A number's place between its smallest and largest value.
                    Rectangle {
                        objectName: "slider"
                        width: parent.width
                        height: 10 * root.unit
                        radius: height / 2
                        color: "#3a4658"
                        visible: rowCard.item.fraction >= 0

                        Rectangle {
                            width: parent.width * Math.max(0, rowCard.item.fraction)
                            height: parent.height
                            radius: height / 2
                            color: root.look.accent
                        }
                    }

                    // The microphone's level while it is tested.
                    Rectangle {
                        objectName: "meter"
                        width: parent.width
                        height: 16 * root.unit
                        radius: height / 2
                        color: "#3a4658"
                        visible: rowCard.item.kind === "hold" && root.settings.testing

                        Rectangle {
                            width: parent.width * root.settings.level
                            height: parent.height
                            radius: height / 2
                            color: "#6be08a"
                        }
                    }
                }
            }
        }

        // How the overlay will look, as the settings of this section change.
        Rectangle {
            id: preview

            readonly property var look: root.settings.preview
            readonly property real lines: height / 1080

            objectName: "preview"
            visible: preview.look.visible
            anchors.left: rowList.right
            anchors.leftMargin: 24 * root.unit
            anchors.right: parent.right
            anchors.top: rowList.top
            height: width * 9 / 16
            radius: 16 * root.unit
            color: "#05070a"
            border.width: 2 * root.unit
            border.color: "#3a4658"
            clip: true

            Repeater {
                model: 4

                Rectangle {
                    id: edge

                    required property int index
                    readonly property bool across: edge.index % 2 === 0
                    readonly property real thickness: 0.035 * preview.height * Math.max(0.2, preview.look.intensity) * 2

                    x: edge.index === 1 ? preview.width - edge.width : 0
                    y: edge.index === 2 ? preview.height - edge.height : 0
                    width: edge.across ? preview.width : edge.thickness
                    height: edge.across ? edge.thickness : preview.height
                    opacity: preview.look.intensity
                    gradient: Gradient {
                        orientation: edge.across ? Gradient.Horizontal : Gradient.Vertical
                        GradientStop { position: 0; color: preview.look.colors[edge.index % preview.look.colors.length] }
                        GradientStop { position: 1; color: preview.look.colors[(edge.index + 1) % preview.look.colors.length] }
                    }

                    SequentialAnimation on opacity {
                        running: preview.look.looping
                        loops: Animation.Infinite
                        NumberAnimation { to: 0.4; duration: 1600 }
                        NumberAnimation { to: 1; duration: 1600 }
                    }
                }
            }

            // The edge margin: captions stay inside it.
            Rectangle {
                anchors.fill: parent
                anchors.margins: preview.look.overscan * preview.height
                color: "transparent"
                border.width: 1
                border.color: "#7f8ba0"
            }

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: preview.look.overscan * preview.height + 40 * preview.lines
                text: "Turn on the lights"
                color: "white"
                font.family: root.look.font
                font.pixelSize: 44 * preview.lines * preview.look.textScale
            }
        }

        Text {
            id: message

            objectName: "message"
            anchors.bottom: hintBar.top
            anchors.bottomMargin: 12 * root.unit
            anchors.left: rowList.left
            anchors.leftMargin: 12 * root.unit
            anchors.right: parent.right
            text: root.settings.busy ? root.settings.message + " …" : root.settings.message
            color: root.text
            font.family: root.look.font
            font.pixelSize: 28 * root.unit
            elide: Text.ElideRight
            height: 40 * root.unit
        }

        Rectangle {
            id: hintBar

            anchors.bottom: parent.bottom
            width: parent.width
            height: 72 * root.unit
            radius: 20 * root.unit
            color: root.card

            Text {
                objectName: "hint"
                anchors.fill: parent
                anchors.leftMargin: 32 * root.unit
                anchors.rightMargin: 32 * root.unit
                verticalAlignment: Text.AlignVCenter
                text: root.settings.hint
                color: root.text
                font.family: root.look.font
                font.pixelSize: 28 * root.unit
                elide: Text.ElideRight
            }
        }
    }

    // A sub-page over the window: a list to choose from, a text to type or a question.
    Rectangle {
        anchors.fill: parent
        color: "#cc05070a"
        visible: root.area === "choices" || root.area === "editor" || root.area === "confirm"

        Rectangle {
            id: page

            objectName: "page"
            anchors.centerIn: parent
            width: 1000 * root.unit
            height: pageColumn.height + 96 * root.unit
            radius: 28 * root.unit
            color: "#161d27"
            border.width: 2 * root.unit
            border.color: "#3a4658"

            Column {
                id: pageColumn

                x: 48 * root.unit
                y: 48 * root.unit
                width: parent.width - 96 * root.unit
                spacing: 24 * root.unit

                Text {
                    text: root.settings.pageTitle
                    color: root.text
                    font.family: root.look.font
                    font.pixelSize: 40 * root.unit
                    font.bold: true
                }

                ListView {
                    id: choiceList

                    objectName: "choices"
                    width: parent.width
                    height: Math.min(count, 6) * 108 * root.unit
                    visible: root.area === "choices"
                    spacing: 12 * root.unit
                    interactive: false
                    clip: true
                    model: root.settings.choices.length
                    currentIndex: root.settings.choice
                    highlight: Item {}
                    highlightMoveDuration: root.settings.fade

                    delegate: Card {
                        id: choiceCard

                        required property int index
                        readonly property var item: root.settings.choices[choiceCard.index]

                        objectName: "choice" + choiceCard.index
                        x: 12 * root.unit
                        width: ListView.view.width - 24 * root.unit
                        height: 96 * root.unit
                        focused: ListView.isCurrentItem

                        Text {
                            anchors.left: parent.left
                            anchors.leftMargin: 36 * root.unit
                            anchors.verticalCenter: parent.verticalCenter
                            text: (choiceCard.item.selected ? "✓  " : "") + choiceCard.item.label
                            color: root.text
                            font.family: root.look.font
                            font.pixelSize: 30 * root.unit
                        }

                        Text {
                            anchors.right: parent.right
                            anchors.rightMargin: 32 * root.unit
                            anchors.verticalCenter: parent.verticalCenter
                            text: "default"
                            visible: choiceCard.item.isDefault
                            color: root.secondary
                            font.family: root.look.font
                            font.pixelSize: 22 * root.unit
                        }
                    }
                }

                Rectangle {
                    width: parent.width
                    height: 96 * root.unit
                    visible: root.area === "editor"
                    radius: 16 * root.unit
                    color: root.cardFocus
                    border.width: 4 * root.unit
                    border.color: root.text

                    TextInput {
                        id: entry

                        objectName: "settingsEntry"
                        anchors.fill: parent
                        anchors.leftMargin: 28 * root.unit
                        anchors.rightMargin: 28 * root.unit
                        verticalAlignment: TextInput.AlignVCenter
                        echoMode: root.settings.editSecret ? TextInput.Password : TextInput.Normal
                        inputMethodHints: root.settings.editHints
                        color: root.text
                        selectionColor: root.look.accent
                        font.family: root.look.font
                        font.pixelSize: 32 * root.unit
                        clip: true

                        onAccepted: root.settings.submit(entry.text)
                        Keys.onPressed: event => {
                            event.accepted = root.settings.press(event.key, event.isAutoRepeat);
                        }
                    }
                }

                Text {
                    width: parent.width
                    visible: root.area === "confirm"
                    text: root.settings.confirmText
                    color: root.text
                    font.family: root.look.font
                    font.pixelSize: 30 * root.unit
                    wrapMode: Text.WordWrap
                }

                Row {
                    visible: root.area === "confirm"
                    spacing: 32 * root.unit

                    Card {
                        objectName: "confirmCancel"
                        width: 300 * root.unit
                        height: 96 * root.unit
                        focused: !root.settings.confirmYes

                        Text {
                            anchors.centerIn: parent
                            text: "Cancel"
                            color: root.text
                            font.family: root.look.font
                            font.pixelSize: 30 * root.unit
                        }
                    }

                    Card {
                        objectName: "confirmYes"
                        width: 300 * root.unit
                        height: 96 * root.unit
                        focused: root.settings.confirmYes

                        Text {
                            anchors.centerIn: parent
                            text: "Confirm"
                            color: root.danger
                            font.family: root.look.font
                            font.pixelSize: 30 * root.unit
                        }
                    }
                }
            }
        }
    }
}
