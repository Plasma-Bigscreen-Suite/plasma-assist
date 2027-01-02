#pragma once

#include <QObject>
#include <QString>

// What the overlay shows, mirrored from org.bigscreen.Assist. The views only bind to it.
class AssistModel : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString state READ state NOTIFY stateChanged)
    Q_PROPERTY(bool visible READ visible NOTIFY visibleChanged)
    Q_PROPERTY(bool listening READ listening NOTIFY listeningChanged)
    Q_PROPERTY(qreal level READ level NOTIFY levelChanged)
    Q_PROPERTY(qreal glowLevel READ glowLevel NOTIFY glowLevelChanged)
    Q_PROPERTY(QString transcript READ transcript NOTIFY transcriptChanged)
    Q_PROPERTY(bool transcriptFinal READ transcriptFinal NOTIFY transcriptChanged)
    Q_PROPERTY(QString response READ response NOTIFY responseChanged)
    Q_PROPERTY(bool streaming READ streaming NOTIFY streamingChanged)
    Q_PROPERTY(bool dotVisible READ dotVisible NOTIFY dotVisibleChanged)
    Q_PROPERTY(bool connected READ connected NOTIFY connectedChanged)
    Q_PROPERTY(QString mode READ mode NOTIFY modeChanged)
    Q_PROPERTY(bool held READ held NOTIFY heldChanged)
    Q_PROPERTY(QString prompt READ prompt NOTIFY promptChanged)
    Q_PROPERTY(bool awaitingReply READ awaitingReply NOTIFY awaitingReplyChanged)
    Q_PROPERTY(QString playbackStatus READ playbackStatus NOTIFY playbackStatusChanged)
    Q_PROPERTY(bool hearing READ hearing NOTIFY stateChanged)
    Q_PROPERTY(QString question READ question NOTIFY questionChanged)
    Q_PROPERTY(bool presented READ presented NOTIFY presentedChanged)
    Q_PROPERTY(QString expanded READ expanded NOTIFY expandedChanged)
    Q_PROPERTY(bool expandable READ expandable NOTIFY expandableChanged)
    Q_PROPERTY(QString expandHint READ expandHint NOTIFY expandableChanged)
    Q_PROPERTY(QString from READ from NOTIFY fromChanged)

public:
    explicit AssistModel(QObject *parent = nullptr);

    QString state() const { return m_state; }
    // Shown during a turn, while a question asked back waits for a press, and while the service
    // says that something of it is on screen (Presented: an answer brought back by Back); not
    // while its card is open on Glance, which shows the answer in full instead.
    bool visible() const { return (m_state != QLatin1String("idle") || m_awaitingReply || m_presented) && m_expanded.isEmpty(); }
    bool listening() const { return m_state == QLatin1String("listening"); }
    qreal level() const { return m_level; }
    // How strongly the edge glows: with the voice while listening, steady while answering.
    qreal glowLevel() const;
    QString transcript() const { return m_transcript; }
    bool transcriptFinal() const { return m_transcriptFinal; }
    QString response() const { return m_response; }
    bool streaming() const { return m_streaming; }
    // The small microphone dot: audio is leaving the device while the main surface is not shown.
    bool dotVisible() const { return m_streaming && !visible(); }
    bool connected() const { return m_connected; }
    // How the turn listens: "listen", "hold" (push-to-talk) or "" when idle.
    QString mode() const { return m_mode; }
    // Push-to-talk, and still taking audio: the button is held.
    bool held() const;
    // What the screen says while the button is held, before any words are heard, or while a
    // question asked back waits for a press.
    QString prompt() const;
    bool awaitingReply() const { return m_awaitingReply; }
    // A short line under the answer when it could not be spoken; empty otherwise.
    QString playbackStatus() const { return m_playbackStatus; }
    // The turn takes in what is said (waiting for Home Assistant, or listening).
    bool hearing() const { return m_state == QLatin1String("wake") || m_state == QLatin1String("listening"); }
    // What the person asked: the last final transcript, kept apart from the live captions and
    // never overwritten by the answer streaming in. A new turn clears it.
    QString question() const { return m_question; }
    bool presented() const { return m_presented; }
    // The Glance experience of the card the assistant opened, or "".
    QString expanded() const { return m_expanded; }
    bool expandable() const { return m_expandable; }
    // Says that the answer has more to show, while it has.
    QString expandHint() const;
    // Which phone the turn on screen came from; "" for a turn started at the television. It stays
    // while the panel leaves, like the question and the answer.
    QString from() const { return m_from; }

public Q_SLOTS:
    void setState(const QString &state);
    void setLevel(qreal level);
    void setTranscript(const QString &text, bool final);
    void setResponse(const QString &text);
    void setStreaming(bool streaming);
    void setConnected(bool connected);
    void setMode(const QString &mode);
    void setAwaitingReply(bool awaiting);
    // The service's Playback signal: "failed" when the answer could not be spoken.
    void setPlayback(const QString &status);
    void setPresented(bool presented);
    void setExpanded(const QString &experience);
    void setExpandable(bool expandable);
    // The service's Origin: the name of the phone whose turn is on screen, or "".
    void setOrigin(const QString &label);

Q_SIGNALS:
    void stateChanged();
    void visibleChanged();
    void listeningChanged();
    void levelChanged();
    void glowLevelChanged();
    void transcriptChanged();
    void responseChanged();
    void streamingChanged();
    void dotVisibleChanged();
    void connectedChanged();
    void modeChanged();
    void heldChanged();
    void promptChanged();
    void awaitingReplyChanged();
    void playbackStatusChanged();
    void questionChanged();
    void presentedChanged();
    void expandedChanged();
    void expandableChanged();
    void fromChanged();

private:
    QString m_state = QStringLiteral("idle");
    qreal m_level = 0;
    QString m_transcript;
    bool m_transcriptFinal = false;
    QString m_response;
    bool m_streaming = false;
    bool m_connected = false;
    QString m_mode;
    bool m_awaitingReply = false;
    QString m_playbackStatus;
    QString m_question;
    bool m_presented = false;
    QString m_expanded;
    bool m_expandable = false;
    QString m_origin;
    QString m_from;

    void showOrigin();
    // Emits visibleChanged and dotVisibleChanged for whatever `change` does to them.
    template <typename Change> void changingVisibility(Change change);
};
