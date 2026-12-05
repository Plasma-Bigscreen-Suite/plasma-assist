// What was heard: provisional guesses in italics and dimmed, the final transcript plain.
import QtQuick

Text {
    id: captions

    required property var assist
    required property var appearance

    text: captions.assist.transcript
    color: "white"
    style: Text.Outline
    styleColor: "#99000000"
    font.pixelSize: captions.appearance.captionPixelSize
    font.italic: !captions.assist.transcriptFinal
    opacity: captions.assist.transcriptFinal ? 1 : 0.6
    horizontalAlignment: Text.AlignHCenter
    wrapMode: Text.WordWrap
    maximumLineCount: 2
    elide: Text.ElideLeft

    Behavior on opacity {
        NumberAnimation { duration: captions.appearance.fade }
    }
}
