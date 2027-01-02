#include "core/assistmodel.h"

#include <QStringList>
#include <algorithm>

namespace
{
const QStringList States = {
    QStringLiteral("idle"),       QStringLiteral("wake"),      QStringLiteral("listening"), QStringLiteral("processing"),
    QStringLiteral("responding"), QStringLiteral("executing"), QStringLiteral("error"),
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
    const bool wasHeld = held();
    const QString wasPrompt = prompt();
    // A typed request from a phone has nothing to listen to and never passes through "wake": it
    // starts with "processing", also over the last answer. Within a turn that follows only hearing().
    const bool typed = next == QLatin1String("processing") && !hearing();
    const bool newTurn = next == QLatin1String("wake") || m_state == QLatin1String("idle") || typed;
    m_state = next;
    if (newTurn) {
        // Nothing of the last turn stays on screen.
        setTranscript(QString(), false);
        setResponse(QString());
        setPlayback(QString());
        if (!m_question.isEmpty()) {
            m_question.clear();
            Q_EMIT questionChanged();
        }
        showOrigin();
    }
    Q_EMIT stateChanged();
    Q_EMIT glowLevelChanged();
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
    if (wasHeld != held()) {
        Q_EMIT heldChanged();
    }
    if (wasPrompt != prompt()) {
        Q_EMIT promptChanged();
    }
}

bool AssistModel::held() const
{
    return m_mode == QLatin1String("hold") && (m_state == QLatin1String("wake") || m_state == QLatin1String("listening"));
}

QString AssistModel::prompt() const
{
    if (held()) {
        return QStringLiteral("Listening while you hold\u2026");
    }
    return m_awaitingReply && m_state == QLatin1String("idle") ? QStringLiteral("Tap to answer \u00b7 Back to dismiss") : QString();
}

void AssistModel::setAwaitingReply(bool awaiting)
{
    if (awaiting == m_awaitingReply) {
        return;
    }
    const bool wasVisible = visible();
    const bool wasDot = dotVisible();
    const QString wasPrompt = prompt();
    m_awaitingReply = awaiting;
    if (awaiting) {
        // The question stays on the screen; what was said before it goes.
        setTranscript(QString(), false);
    }
    Q_EMIT awaitingReplyChanged();
    if (wasVisible != visible()) {
        Q_EMIT visibleChanged();
    }
    if (wasDot != dotVisible()) {
        Q_EMIT dotVisibleChanged();
    }
    if (wasPrompt != prompt()) {
        Q_EMIT promptChanged();
    }
}

void AssistModel::setMode(const QString &mode)
{
    const QString next = mode == QLatin1String("listen") || mode == QLatin1String("hold") ? mode : QString();
    if (next == m_mode) {
        return;
    }
    const bool wasHeld = held();
    const QString wasPrompt = prompt();
    m_mode = next;
    Q_EMIT modeChanged();
    if (wasHeld != held()) {
        Q_EMIT heldChanged();
    }
    if (wasPrompt != prompt()) {
        Q_EMIT promptChanged();
    }
}

qreal AssistModel::glowLevel() const
{
    if (m_state == QLatin1String("listening")) {
        return m_level;
    }
    if (m_state == QLatin1String("responding") || m_state == QLatin1String("executing")) {
        return 0.6;
    }
    if (m_state == QLatin1String("error")) {
        return 1.0;
    }
    if (m_state == QLatin1String("processing")) {
        return 0.35;
    }
    return m_state == QLatin1String("wake") ? 0.2 : 0.0;
}

void AssistModel::setLevel(qreal level)
{
    const qreal next = listening() ? std::clamp(level, qreal(0), qreal(1)) : qreal(0);
    if (next == m_level) {
        return;
    }
    m_level = next;
    Q_EMIT levelChanged();
    Q_EMIT glowLevelChanged();
}

void AssistModel::setTranscript(const QString &text, bool final)
{
    if (final && text != m_question) {
        m_question = text;
        Q_EMIT questionChanged();
    }
    if (text == m_transcript && final == m_transcriptFinal) {
        return;
    }
    m_transcript = text;
    m_transcriptFinal = final;
    Q_EMIT transcriptChanged();
}

template <typename Change> void AssistModel::changingVisibility(Change change)
{
    const bool wasVisible = visible();
    const bool wasDot = dotVisible();
    change();
    if (wasVisible != visible()) {
        Q_EMIT visibleChanged();
    }
    if (wasDot != dotVisible()) {
        Q_EMIT dotVisibleChanged();
    }
}

void AssistModel::setPresented(bool presented)
{
    if (presented == m_presented) {
        return;
    }
    changingVisibility([&] {
        m_presented = presented;
    });
    Q_EMIT presentedChanged();
}

void AssistModel::setExpanded(const QString &experience)
{
    if (experience == m_expanded) {
        return;
    }
    changingVisibility([&] {
        m_expanded = experience;
    });
    Q_EMIT expandedChanged();
}

void AssistModel::setExpandable(bool expandable)
{
    if (expandable == m_expandable) {
        return;
    }
    m_expandable = expandable;
    Q_EMIT expandableChanged();
}

void AssistModel::setOrigin(const QString &label)
{
    m_origin = label;
    // The service empties it just before the panel leaves: only the next turn takes the name away.
    if (!label.isEmpty()) {
        showOrigin();
    }
}

void AssistModel::showOrigin()
{
    const QString next = m_origin.isEmpty() ? QString() : tr("from %1").arg(m_origin);
    if (next == m_from) {
        return;
    }
    m_from = next;
    Q_EMIT fromChanged();
}

QString AssistModel::expandHint() const
{
    return m_expandable ? tr("Expand for more") : QString();
}

void AssistModel::setResponse(const QString &text)
{
    if (text == m_response) {
        return;
    }
    m_response = text;
    Q_EMIT responseChanged();
}

void AssistModel::setPlayback(const QString &status)
{
    const QString next = status == QLatin1String("failed") ? tr("Couldn't play the answer") : QString();
    if (next == m_playbackStatus) {
        return;
    }
    m_playbackStatus = next;
    Q_EMIT playbackStatusChanged();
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
        setMode(QString());
        setAwaitingReply(false);
        setPresented(false);
        setExpanded(QString());
        setExpandable(false);
        setStreaming(false);
        m_origin.clear();
        showOrigin();
        setTranscript(QString(), false);
        setResponse(QString());
        setPlayback(QString());
        if (!m_question.isEmpty()) {
            m_question.clear();
            Q_EMIT questionChanged();
        }
    }
    if (connected == m_connected) {
        return;
    }
    m_connected = connected;
    Q_EMIT connectedChanged();
}
