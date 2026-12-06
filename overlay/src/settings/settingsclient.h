#pragma once

#include <QDBusConnection>
#include <QObject>
#include <QVariantList>

class SettingsModel;
class QDBusServiceWatcher;

// Carries the settings model's requests to org.bigscreen.Assist (Execute) and
// org.bigscreen.Assist.Local (everything else) and brings the answers back; follows the service's
// StateChanged, Level and Raise signals, whether the service runs and whether the bridge is on the
// bus. The window talks to nothing else.
class SettingsClient : public QObject
{
    Q_OBJECT

public:
    static constexpr const char *Service = "org.bigscreen.Assist";
    static constexpr const char *Path = "/org/bigscreen/Assist";
    static constexpr const char *Local = "org.bigscreen.Assist.Local";
    static constexpr const char *Bridge = "org.bigscreen.Bridge";
    // Saving credentials logs in to Home Assistant first, which may take a while.
    static constexpr int TimeoutMs = 30000;

    SettingsClient(const QDBusConnection &bus, SettingsModel *model, QObject *parent = nullptr);

    void call(const QString &method, const QVariantList &arguments);

Q_SIGNALS:
    void raiseRequested();

private Q_SLOTS:
    void onStateChanged();
    void onLevel(double level);
    void onRaise();

private:
    QDBusConnection m_bus;
    SettingsModel *m_model;
    QDBusServiceWatcher *m_service;
    QDBusServiceWatcher *m_bridge;
};
