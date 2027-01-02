#pragma once

#include "core/film.h"

#include <QDBusConnection>
#include <QDBusPendingCall>
#include <QImage>
#include <QObject>
#include <QStringList>
#include <QVariantMap>
#include <optional>

// Follows org.bigscreen.ExclusiveDisplay: whether a film has the television to itself, and whether
// it takes images to show over its picture, which are sent through here. Nobody owning the name
// means that the display is free; the service is never started from here.
class DisplayClient : public QObject
{
    Q_OBJECT

public:
    static constexpr const char *Service = "org.bigscreen.ExclusiveDisplay";
    static constexpr const char *Path = "/org/bigscreen/ExclusiveDisplay";
    static constexpr const char *Interface = "org.bigscreen.ExclusiveDisplay";
    static constexpr const char *Overlays = "org.bigscreen.ExclusiveDisplay.Overlays";
    // By this name the service puts the assistant's images over every other program's. Taken with
    // the first film.
    static constexpr const char *OwnName = "org.bigscreen.Assist.Overlay";
    // How long an image stays that is neither changed nor renewed.
    static constexpr int TimeToLiveMs = 10000;

    explicit DisplayClient(const QDBusConnection &bus, QObject *parent = nullptr);

    // The desktop is not visible, or about to go or come back.
    bool inUse() const { return m_inUse; }
    // The film that takes images now, if one does.
    const std::optional<FilmInfo> &film() const { return m_film; }

    // `picture` as OffscreenView::read gives it, its top left corner at `at`.
    QDBusPendingCall submit(const QString &id, const QImage &picture, QPoint at);
    QDBusPendingCall update(const QString &id, const QImage &picture);
    QDBusPendingCall touch(const QString &id);
    void clear(const QString &id);

Q_SIGNALS:
    void changed();
    // The service took the image away.
    void dropped(const QString &id, const QString &reason);

private Q_SLOTS:
    void onRegistered();
    void onUnregistered();
    void onPropertiesChanged(const QString &interface, const QVariantMap &changed, const QStringList &invalidated);
    void onDropped(const QString &id, const QString &reason);

private:
    void fetch(const char *interface);
    void apply(const QVariantMap &properties);
    void settle(bool inUse, const std::optional<FilmInfo> &film);
    QDBusPendingCall call(const QString &member, const QVariantList &arguments);

    QDBusConnection m_bus;
    bool m_inUse = false;
    bool m_available = false;
    QString m_info;
    std::optional<FilmInfo> m_film;
};
