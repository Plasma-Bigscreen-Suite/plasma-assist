// What is heard while the person speaks: a local recogniser's guesses, in italics and dimmed.
import QtQuick

Text {
    id: captions

    required property var assist
    required property var appearance

    text: captions.assist.transcript
    textFormat: Text.PlainText
    color: "white"
    font.pixelSize: captions.appearance.questionPixelSize
    font.italic: !captions.assist.transcriptFinal
    opacity: captions.assist.transcriptFinal ? 1 : 0.75
    wrapMode: Text.WordWrap
    maximumLineCount: 3
    elide: Text.ElideLeft

    Behavior on opacity {
        NumberAnimation { duration: captions.appearance.fade }
    }
}
