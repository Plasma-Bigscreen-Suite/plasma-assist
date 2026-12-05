#include "core/assistmodel.h"

#include <QStringList>
#include <algorithm>

namespace
{
const QStringList States = {
    QStringLiteral("idle"),
    QStringLiteral("wake"),
    QStringLiteral("listening"),
    QStringLiteral("processing"),
    QStringLiteral("responding"),
    QStringLiteral("executing"),
    QStringLiteral("error"),
};
}

AssistModel::AssistModel(QObject *parent)
    : QObject(parent)
{
}

void AssistModel::setState(const QString &state)
{
    const QString next = States.contains(state) ? state : QStringLiteral("idle");
    if (next == m_state) {
        return;
    }
    const bool wasVisible = visible();
    const bool wasListening = listening();
    const bool wasDot = dotVisible();
    m_state = next;
    if (next == QLatin1String("wake")) {
        // A new turn: nothing of the last one stays on screen.
        setTranscript(QString(), false);
        setResponse(QString());
    }
    Q_EMIT stateChanged();
    if (wasVisible != visible()) {
        Q_EMIT visibleChanged();
    }
    if (wasListening != listening()) {
        Q_EMIT listeningChanged();
        if (!listening()) {
            setLevel(0);
        }
    }
    if (wasDot != dotVisible()) {
        Q_EMIT dotVisibleChanged();
    }
}

void AssistModel::setLevel(qreal level)
{
    const qreal next = listening() ? std::clamp(level, qreal(0), qreal(1)) : qreal(0);
    if (next == m_level) {
        return;
    }
    m_level = next;
    Q_EMIT levelChanged();
}

void AssistModel::setTranscript(const QString &text, bool final)
{
    if (text == m_transcript && final == m_transcriptFinal) {
        return;
    }
    m_transcript = text;
    m_transcriptFinal = final;
    Q_EMIT transcriptChanged();
}

void AssistModel::setResponse(const QString &text)
{
    if (text == m_response) {
        return;
    }
    m_response = text;
    Q_EMIT responseChanged();
}

void AssistModel::setStreaming(bool streaming)
{
    if (streaming == m_streaming) {
        return;
    }
    const bool wasDot = dotVisible();
    m_streaming = streaming;
    Q_EMIT streamingChanged();
    if (wasDot != dotVisible()) {
        Q_EMIT dotVisibleChanged();
    }
}

void AssistModel::setConnected(bool connected)
{
    if (!connected) {
        // The service went away: show nothing rather than a state nobody updates.
        setState(QStringLiteral("idle"));
        setStreaming(false);
        setTranscript(QString(), false);
        setResponse(QString());
    }
    if (connected == m_connected) {
        return;
    }
    m_connected = connected;
    Q_EMIT connectedChanged();
}
