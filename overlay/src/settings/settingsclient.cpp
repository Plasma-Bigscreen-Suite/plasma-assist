#include "settings/settingsclient.h"

#include "core/settingsmodel.h"

#include <QDBusConnectionInterface>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>
#include <QJsonDocument>
#include <QJsonObject>

SettingsClient::SettingsClient(const QDBusConnection &bus, SettingsModel *model, QObject *parent)
    : QObject(parent)
    , m_bus(bus)
    , m_model(model)
    , m_service(new QDBusServiceWatcher(QLatin1String(Service), bus, QDBusServiceWatcher::WatchForOwnerChange, this))
    , m_bridge(new QDBusServiceWatcher(QLatin1String(Bridge), bus, QDBusServiceWatcher::WatchForOwnerChange, this))
{
    const QString service = QLatin1String(Service);
    const QString path = QLatin1String(Path);
    m_watch.setInterval(5000);
    connect(&m_watch, &QTimer::timeout, this, [this] {
        if (m_model->serviceRunning()) { // asking would start it while the update restarts it
            onStateChanged();
        }
    });
    connect(model, &SettingsModel::request, this, &SettingsClient::call);
    connect(m_service, &QDBusServiceWatcher::serviceOwnerChanged, this, [this](const QString &, const QString &, const QString &owner) {
        m_model->setServiceRunning(!owner.isEmpty());
    });
    connect(m_bridge, &QDBusServiceWatcher::serviceOwnerChanged, this, [this](const QString &, const QString &, const QString &owner) {
        m_model->setBridgePresent(!owner.isEmpty());
    });
    m_bus.connect(service, path, service, QStringLiteral("StateChanged"), this, SLOT(onStateChanged()));
    m_bus.connect(service, path, service, QStringLiteral("Level"), this, SLOT(onLevel(double)));
    m_bus.connect(service, path, QLatin1String(Local), QStringLiteral("Raise"), this, SLOT(onRaise()));
    m_model->setBridgePresent(m_bus.interface()->isServiceRegistered(QLatin1String(Bridge)));
    m_model->setServiceRunning(m_bus.interface()->isServiceRegistered(service));
}

void SettingsClient::call(const QString &method, const QVariantList &arguments)
{
    const bool execute = method == QLatin1String("Execute");
    QDBusMessage message = QDBusMessage::createMethodCall(QLatin1String(Service), QLatin1String(Path), QLatin1String(execute ? Service : Local), method);
    message.setArguments(arguments);
    auto *pending = new QDBusPendingCallWatcher(m_bus.asyncCall(message, TimeoutMs), this);
    connect(pending, &QDBusPendingCallWatcher::finished, this, [this, method](QDBusPendingCallWatcher *watcher) {
        watcher->deleteLater();
        const QDBusPendingReply<QString> reply = *watcher;
        QJsonObject answer = reply.isError() ? QJsonObject() : QJsonDocument::fromJson(reply.value().toUtf8()).object();
        if (answer.isEmpty()) {
            answer = {{QStringLiteral("ok"), false},
                      {QStringLiteral("error"), QJsonObject{{QStringLiteral("message"), QStringLiteral("The assistant did not answer")}}}};
        }
        if (method == QLatin1String("UpdateNow") && answer.value(QLatin1String("ok")).toBool()) {
            m_watch.start();
        } else if (method == QLatin1String("GetSettings") && answer.value(QLatin1String("ok")).toBool()) {
            const QString checked = answer.value(QLatin1String("result"))[QLatin1String("updates")][QLatin1String("checked")].toString();
            if (checked != m_checked) {
                m_watch.stop();
            }
            m_checked = checked;
        }
        m_model->replied(method, answer);
    });
}

void SettingsClient::onStateChanged()
{
    call(QStringLiteral("GetSettings"), {});
}

void SettingsClient::onLevel(double level)
{
    m_model->setLevel(level);
}

void SettingsClient::onRaise()
{
    Q_EMIT raiseRequested();
}
