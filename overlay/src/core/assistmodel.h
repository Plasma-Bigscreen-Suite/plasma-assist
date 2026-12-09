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

public:
    explicit AssistModel(QObject *parent = nullptr);

    QString state() const { return m_state; }
    // Shown during a turn, and while a question asked back waits for a press.
    bool visible() const { return m_state != QLatin1String("idle") || m_awaitingReply; }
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
};
