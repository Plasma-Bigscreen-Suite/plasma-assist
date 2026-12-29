#include "service/assistclient.h"

#include "core/assistmodel.h"

#include <QDBusConnectionInterface>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>

AssistClient::AssistClient(const QDBusConnection &bus, AssistModel *model, QObject *parent)
    : QObject(parent)
    , m_bus(bus)
    , m_model(model)
    , m_watcher(new QDBusServiceWatcher(this))
{
    m_watcher->setConnection(bus);
    m_watcher->setWatchMode(QDBusServiceWatcher::WatchForRegistration | QDBusServiceWatcher::WatchForUnregistration);
    m_watcher->addWatchedService(QLatin1String(Service));
    const QString service = QLatin1String(Service);
    const QString path = QLatin1String(Path);
    const QString interface = QLatin1String(Interface);
    connect(m_watcher, &QDBusServiceWatcher::serviceRegistered, this, &AssistClient::onRegistered);
    connect(m_watcher, &QDBusServiceWatcher::serviceUnregistered, this, &AssistClient::onUnregistered);
    m_bus.connect(service, path, QStringLiteral("org.freedesktop.DBus.Properties"), QStringLiteral("PropertiesChanged"), this,
                  SLOT(onPropertiesChanged(QString, QVariantMap, QStringList)));
    m_bus.connect(service, path, interface, QStringLiteral("Level"), this, SLOT(onLevel(double)));
    m_bus.connect(service, path, interface, QStringLiteral("Transcript"), this, SLOT(onTranscript(QString, bool)));
    m_bus.connect(service, path, interface, QStringLiteral("Response"), this, SLOT(onResponse(QString)));
    m_bus.connect(service, path, interface, QStringLiteral("Playback"), this, SLOT(onPlayback(QString)));
    if (m_bus.interface()->isServiceRegistered(service)) {
        onRegistered();
    }
}

void AssistClient::onRegistered()
{
    QDBusMessage call = QDBusMessage::createMethodCall(QLatin1String(Service), QLatin1String(Path), QStringLiteral("org.freedesktop.DBus.Properties"),
                                                       QStringLiteral("GetAll"));
    call << QLatin1String(Interface);
    auto *pending = new QDBusPendingCallWatcher(m_bus.asyncCall(call), this);
    connect(pending, &QDBusPendingCallWatcher::finished, this, [this](QDBusPendingCallWatcher *watcher) {
        watcher->deleteLater();
        const QDBusPendingReply<QVariantMap> reply = *watcher;
        if (reply.isError()) {
            return; // it went away again; the watcher says so
        }
        m_model->setConnected(true);
        apply(reply.value());
    });
}

void AssistClient::onUnregistered()
{
    m_model->setConnected(false);
}

void AssistClient::onPropertiesChanged(const QString &interface, const QVariantMap &changed, const QStringList &invalidated)
{
    Q_UNUSED(invalidated)
    if (interface == QLatin1String(Interface)) {
        apply(changed);
    }
}

void AssistClient::apply(const QVariantMap &properties)
{
    // Values of another D-Bus type than the contract's are ignored, not converted.
    // Before State, so a new turn is shown held from its first frame.
    const QVariant mode = properties.value(QStringLiteral("Mode"));
    if (mode.typeId() == QMetaType::QString) {
        m_model->setMode(mode.toString());
    }
    // Before State too, so a question asked back stays on the screen as the turn goes idle.
    const QVariant awaiting = properties.value(QStringLiteral("AwaitingReply"));
    if (awaiting.typeId() == QMetaType::Bool) {
        m_model->setAwaitingReply(awaiting.toBool());
    }
    // Before State as well, so an exchange that stays on screen as the turn ends is never hidden
    // for a moment, and a card that opens hides the panel at once.
    const QVariant presented = properties.value(QStringLiteral("Presented"));
    if (presented.typeId() == QMetaType::Bool) {
        m_model->setPresented(presented.toBool());
    }
    const QVariant expanded = properties.value(QStringLiteral("Expanded"));
    if (expanded.typeId() == QMetaType::QString) {
        m_model->setExpanded(expanded.toString());
    }
    const QVariant expandable = properties.value(QStringLiteral("Expandable"));
    if (expandable.typeId() == QMetaType::Bool) {
        m_model->setExpandable(expandable.toBool());
    }
    const QVariant state = properties.value(QStringLiteral("State"));
    if (state.typeId() == QMetaType::QString) {
        m_model->setState(state.toString());
    }
    // After State: the name of a turn that ended stays while the panel leaves.
    const QVariant origin = properties.value(QStringLiteral("Origin"));
    if (origin.typeId() == QMetaType::QString) {
        m_model->setOrigin(origin.toString());
    }
    const QVariant streaming = properties.value(QStringLiteral("Streaming"));
    if (streaming.typeId() == QMetaType::Bool) {
        m_model->setStreaming(streaming.toBool());
    }
}

void AssistClient::onLevel(double level)
{
    m_model->setLevel(level);
}

void AssistClient::onTranscript(const QString &text, bool final)
{
    m_model->setTranscript(text, final);
}

void AssistClient::onResponse(const QString &text)
{
    m_model->setResponse(text);
}

void AssistClient::onPlayback(const QString &status)
{
    m_model->setPlayback(status);
}
