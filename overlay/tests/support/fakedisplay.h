#pragma once

#include <QDBusConnection>
#include <QDBusConnectionInterface>
#include <QDBusError>
#include <QDBusMessage>
#include <QDBusUnixFileDescriptor>
#include <QDBusVariant>
#include <QDBusVirtualObject>
#include <QElapsedTimer>
#include <QHash>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainter>
#include <QRect>
#include <QStringList>
#include <QVariantMap>
#include <algorithm>
#include <fcntl.h>
#include <unistd.h>
#include <utility>

// org.bigscreen.ExclusiveDisplay on a connection of its own to the test's session bus, as far as an
// application uses it: the state, and the images over the film, kept as the player would show them.
class FakeDisplay : public QDBusVirtualObject
{
    Q_OBJECT

public:
    static constexpr const char *Service = "org.bigscreen.ExclusiveDisplay";
    static constexpr const char *Path = "/org/bigscreen/ExclusiveDisplay";
    static constexpr const char *Overlays = "org.bigscreen.ExclusiveDisplay.Overlays";

    struct Image {
        QImage picture;
        QPoint at;
        int ttl = 0;
    };
    struct Call {
        QString method;
        QString id;
        QString caller;
        QRect place; // of the picture, if it has one
        qint64 when = 0; // ms
    };

    QHash<QString, Image> images;
    QList<Call> calls;
    QString error; // the name of the error every picture is refused with
    QString errorOnce; // the same, for the next one or renewal only
    bool silent = false; // no method is answered
    bool overlays = true; // false: a service from before images
    QStringList faults; // what the real service would refuse

    explicit FakeDisplay(QSize screen = QSize(1920, 1080), qreal scale = 1.0, int updateHz = 24, const QString &motion = QStringLiteral("full"))
        : m_bus(QDBusConnection::connectToBus(QDBusConnection::SessionBus, QStringLiteral("fake-display")))
        , m_info(info(screen, scale, updateHz, motion))
    {
        m_clock.start();
        m_bus.registerVirtualObject(QLatin1String(Path), this);
        m_bus.registerService(QLatin1String(Service));
    }

    ~FakeDisplay() override
    {
        leave();
        m_bus.unregisterObject(QLatin1String(Path));
        QDBusConnection::disconnectFromBus(QStringLiteral("fake-display"));
    }

    static QString info(QSize screen, qreal scale, int updateHz, const QString &motion)
    {
        const QJsonObject object{
            {QStringLiteral("width"), screen.width()},
            {QStringLiteral("height"), screen.height()},
            {QStringLiteral("scale"), scale},
            {QStringLiteral("safe"), QJsonArray{0, 0, screen.width(), screen.height()}},
            {QStringLiteral("refresh_hz"), 23.976},
            {QStringLiteral("max_update_hz"), updateHz},
            {QStringLiteral("motion"), motion},
            {QStringLiteral("video"), true},
            {QStringLiteral("white_nits"), 440},
            {QStringLiteral("audio_mode"), QStringLiteral("pcm")},
            {QStringLiteral("format"), QStringLiteral("rgba8888-premultiplied-srgb")},
            {QStringLiteral("limits"), QJsonObject{{QStringLiteral("overlays"), 6}, {QStringLiteral("pixels"), 4000000}}},
        };
        return QString::fromUtf8(QJsonDocument(object).toJson(QJsonDocument::Compact));
    }

    void leave() { m_bus.unregisterService(QLatin1String(Service)); }

    // As the service does it: each interface tells its own changes.
    void begin() { set(true, true); }
    void starting() { set(true, false); }
    void end()
    {
        set(true, false); // returning
        set(false, false);
    }
    void set(bool inUse, bool available)
    {
        m_inUse = inUse;
        tell(QLatin1String(Service), {{QStringLiteral("InUse"), inUse}});
        const bool was = std::exchange(m_available, available);
        if (was && !available) {
            const QStringList ids = images.keys();
            for (const QString &id : ids) {
                drop(id, QStringLiteral("display"));
            }
        }
        tell(QLatin1String(Overlays), {{QStringLiteral("Available"), available}, {QStringLiteral("Info"), available ? m_info : QStringLiteral("{}")}});
    }
    void setInfo(const QString &info)
    {
        m_info = info;
        tell(QLatin1String(Overlays), {{QStringLiteral("Info"), info}});
    }

    void drop(const QString &id, const QString &reason)
    {
        images.remove(id);
        QDBusMessage signal = QDBusMessage::createTargetedSignal(m_caller, QLatin1String(Path), QLatin1String(Overlays), QStringLiteral("Dropped"));
        signal << id << reason;
        m_bus.send(signal);
    }

    // Everything over the film, on a transparent picture of its size. No two images overlap.
    QImage composed(QSize screen)
    {
        QImage all(screen, QImage::Format_RGBA8888_Premultiplied);
        all.fill(Qt::transparent);
        QPainter painter(&all);
        for (const Image &image : std::as_const(images)) {
            painter.drawImage(image.at, image.picture);
        }
        return all;
    }

    int count(const QString &method, const QString &id = QString()) const
    {
        return int(std::count_if(calls.begin(), calls.end(), [&](const Call &call) {
            return call.method == method && (id.isEmpty() || call.id == id);
        }));
    }

    QString introspect(const QString &) const override { return QString(); }

    bool handleMessage(const QDBusMessage &message, const QDBusConnection &bus) override
    {
        if (silent) {
            message.setDelayedReply(true);
            return true;
        }
        const QList<QVariant> arguments = message.arguments();
        const QString id = arguments.value(0).toString();
        if (message.member() == QLatin1String("GetAll")) {
            if (id == QLatin1String(Overlays) && !overlays) {
                return bus.send(message.createErrorReply(QDBusError::UnknownInterface, QStringLiteral("none")));
            }
            const QVariantMap base{{QStringLiteral("InUse"), m_inUse}, {QStringLiteral("State"), m_inUse ? QStringLiteral("active") : QStringLiteral("free")}};
            const QVariantMap film{{QStringLiteral("Available"), m_available}, {QStringLiteral("Info"), m_available ? m_info : QStringLiteral("{}")}};
            return bus.send(message.createReply(QVariant(id == QLatin1String(Overlays) ? film : base)));
        }
        if (message.member() == QLatin1String("Get")) { // the assistant's service asks for one at a time
            const QString name = arguments.value(1).toString();
            const QVariant value = name == QLatin1String("InUse") ? QVariant(m_inUse) : QVariant(m_info);
            return bus.send(message.createReply(QVariant::fromValue(QDBusVariant(value))));
        }
        m_caller = message.service();
        const QString owner = bus.interface()->serviceOwner(QStringLiteral("org.bigscreen.Assist.Overlay")).value();
        if (owner != m_caller) {
            faults.append(QStringLiteral("not called by the owner of the name"));
        }
        calls.append({message.member(), id, m_caller, QRect(), m_clock.elapsed()});
        if (message.member() == QLatin1String("Clear")) {
            if (id.isEmpty()) {
                images.clear();
            } else {
                images.remove(id);
            }
            return bus.send(message.createReply());
        }
        const QString refusal = errorOnce.isEmpty() ? error : std::exchange(errorOnce, QString());
        if (!refusal.isEmpty()) {
            images.remove(id);
            return bus.send(message.createErrorReply(QLatin1String(Service) + QStringLiteral(".Error.") + refusal, QStringLiteral("refused")));
        }
        const QJsonObject parameters = QJsonDocument::fromJson(arguments.last().toString().toUtf8()).object();
        if (message.member() == QLatin1String("Submit")) {
            images[id].at = QPoint(parameters.value(QLatin1String("x")).toInt(), parameters.value(QLatin1String("y")).toInt());
            images[id].picture = QImage(parameters.value(QLatin1String("width")).toInt(), parameters.value(QLatin1String("height")).toInt(),
                                        QImage::Format_RGBA8888_Premultiplied);
        } else if (!images.contains(id)) {
            return bus.send(message.createErrorReply(QLatin1String(Service) + QStringLiteral(".Error.NotFound"), id));
        }
        Image &image = images[id];
        image.ttl = parameters.value(QLatin1String("ttl_ms")).toInt();
        if (message.member() != QLatin1String("Touch")) {
            calls.last().place = QRect(image.at, image.picture.size());
            read(arguments.at(1).value<QDBusUnixFileDescriptor>().fileDescriptor(), image.picture);
            check();
        }
        return bus.send(message.createReply(QStringLiteral(R"({"serial": 1})")));
    }

private:
    void tell(const QString &interface, const QVariantMap &changed)
    {
        QDBusMessage signal
            = QDBusMessage::createSignal(QLatin1String(Path), QStringLiteral("org.freedesktop.DBus.Properties"), QStringLiteral("PropertiesChanged"));
        signal << interface << changed << QStringList();
        m_bus.send(signal);
    }

    void read(int descriptor, QImage &picture)
    {
        constexpr int seals = F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_WRITE;
        if ((::fcntl(descriptor, F_GET_SEALS) & seals) != seals) {
            faults.append(QStringLiteral("not sealed"));
        }
        if (::pread(descriptor, picture.bits(), size_t(picture.sizeInBytes()), 0) != picture.sizeInBytes()) {
            faults.append(QStringLiteral("too small"));
        }
    }

    void check()
    {
        qint64 pixels = 0;
        for (const Image &image : std::as_const(images)) {
            pixels += qint64(image.picture.width()) * image.picture.height();
        }
        if (images.size() > 6 || pixels > 4000000) {
            faults.append(QStringLiteral("over the limit: %1 images, %2 pixels").arg(images.size()).arg(pixels));
        }
    }

    QDBusConnection m_bus;
    QString m_info;
    QString m_caller;
    QElapsedTimer m_clock;
    bool m_inUse = false;
    bool m_available = false;
};
