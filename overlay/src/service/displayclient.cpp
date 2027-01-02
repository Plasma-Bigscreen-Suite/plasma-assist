#include "service/displayclient.h"

#include <QDBusConnectionInterface>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>
#include <QDBusUnixFileDescriptor>
#include <QJsonDocument>
#include <QJsonObject>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

namespace
{
// A service that takes longer than this does not show anything in time either.
constexpr int CallTimeoutMs = 2000;

// The picture in memory that cannot change any more, as the service insists. One that could not be
// written is refused there, like any other bad image.
QVariant sealed(const QImage &picture)
{
    const int memory = ::memfd_create("plasma-assist", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    [[maybe_unused]] const auto written = ::write(memory, picture.constBits(), size_t(picture.sizeInBytes()));
    ::fcntl(memory, F_ADD_SEALS, F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_WRITE);
    QDBusUnixFileDescriptor descriptor;
    descriptor.giveFileDescriptor(memory);
    return QVariant::fromValue(descriptor);
}

QString json(const QJsonObject &object)
{
    return QString::fromUtf8(QJsonDocument(object).toJson(QJsonDocument::Compact));
}

QJsonObject lifetime()
{
    return {{QStringLiteral("ttl_ms"), DisplayClient::TimeToLiveMs}};
}
}

DisplayClient::DisplayClient(const QDBusConnection &bus, QObject *parent)
    : QObject(parent)
    , m_bus(bus)
{
    const QString service = QLatin1String(Service);
    const QString path = QLatin1String(Path);
    auto *watcher = new QDBusServiceWatcher(service, bus, QDBusServiceWatcher::WatchForRegistration | QDBusServiceWatcher::WatchForUnregistration, this);
    connect(watcher, &QDBusServiceWatcher::serviceRegistered, this, &DisplayClient::onRegistered);
    connect(watcher, &QDBusServiceWatcher::serviceUnregistered, this, &DisplayClient::onUnregistered);
    m_bus.connect(service, path, QStringLiteral("org.freedesktop.DBus.Properties"), QStringLiteral("PropertiesChanged"), this,
                  SLOT(onPropertiesChanged(QString, QVariantMap, QStringList)));
    m_bus.connect(service, path, QLatin1String(Overlays), QStringLiteral("Dropped"), this, SLOT(onDropped(QString, QString)));
    if (m_bus.interface()->isServiceRegistered(service)) {
        onRegistered();
    }
}

void DisplayClient::onRegistered()
{
    fetch(Interface);
    fetch(Overlays);
}

void DisplayClient::onUnregistered()
{
    m_available = false;
    settle(false, std::nullopt);
}

void DisplayClient::fetch(const char *interface)
{
    QDBusMessage message = QDBusMessage::createMethodCall(QLatin1String(Service), QLatin1String(Path), QStringLiteral("org.freedesktop.DBus.Properties"),
                                                          QStringLiteral("GetAll"));
    message.setAutoStartService(false);
    message << QLatin1String(interface);
    auto *pending = new QDBusPendingCallWatcher(m_bus.asyncCall(message), this);
    connect(pending, &QDBusPendingCallWatcher::finished, this, [this](QDBusPendingCallWatcher *watcher) {
        watcher->deleteLater();
        // Nothing when it failed: the service went away again, or is from before overlays.
        apply(QDBusPendingReply<QVariantMap>(*watcher).value());
    });
}

void DisplayClient::onPropertiesChanged(const QString &interface, const QVariantMap &changed, const QStringList &invalidated)
{
    Q_UNUSED(invalidated)
    if (interface == QLatin1String(Interface) || interface == QLatin1String(Overlays)) {
        apply(changed);
    }
}

void DisplayClient::onDropped(const QString &id, const QString &reason)
{
    Q_EMIT dropped(id, reason);
}

void DisplayClient::apply(const QVariantMap &properties)
{
    // No two properties of the two interfaces share a name.
    const bool inUse = properties.value(QStringLiteral("InUse"), m_inUse).toBool();
    m_available = properties.value(QStringLiteral("Available"), m_available).toBool();
    m_info = properties.value(QStringLiteral("Info"), m_info).toString();
    settle(inUse, m_available ? FilmInfo::fromJson(m_info) : std::nullopt);
}

void DisplayClient::settle(bool inUse, const std::optional<FilmInfo> &film)
{
    if (inUse == m_inUse && film == m_film) {
        return;
    }
    if (film && !m_film) {
        m_bus.registerService(QLatin1String(OwnName));
    }
    m_inUse = inUse;
    m_film = film;
    Q_EMIT changed();
}

QDBusPendingCall DisplayClient::call(const QString &member, const QVariantList &arguments)
{
    QDBusMessage message = QDBusMessage::createMethodCall(QLatin1String(Service), QLatin1String(Path), QLatin1String(Overlays), member);
    message.setAutoStartService(false);
    message.setArguments(arguments);
    return m_bus.asyncCall(message, CallTimeoutMs);
}

QDBusPendingCall DisplayClient::submit(const QString &id, const QImage &picture, QPoint at)
{
    QJsonObject parameters = lifetime();
    parameters.insert(QStringLiteral("width"), picture.width());
    parameters.insert(QStringLiteral("height"), picture.height());
    parameters.insert(QStringLiteral("x"), at.x());
    parameters.insert(QStringLiteral("y"), at.y());
    return call(QStringLiteral("Submit"), {id, sealed(picture), json(parameters)});
}

QDBusPendingCall DisplayClient::update(const QString &id, const QImage &picture)
{
    return call(QStringLiteral("Update"), {id, sealed(picture), json(lifetime())});
}

QDBusPendingCall DisplayClient::touch(const QString &id)
{
    return call(QStringLiteral("Touch"), {id, json(lifetime())});
}

void DisplayClient::clear(const QString &id)
{
    call(QStringLiteral("Clear"), {id});
}
