#pragma once

#include <QDBusConnection>
#include <QObject>
#include <QStringList>
#include <QVariantMap>

class AssistModel;
class QDBusServiceWatcher;

// Mirrors org.bigscreen.Assist into the model: its properties when it appears and as they change,
// its Level, Transcript, Response and Playback signals, and nothing (idle) when it goes away.
class AssistClient : public QObject
{
    Q_OBJECT

public:
    static constexpr const char *Service = "org.bigscreen.Assist";
    static constexpr const char *Path = "/org/bigscreen/Assist";
    static constexpr const char *Interface = "org.bigscreen.Assist";

    AssistClient(const QDBusConnection &bus, AssistModel *model, QObject *parent = nullptr);

private Q_SLOTS:
    void onRegistered();
    void onUnregistered();
    void onPropertiesChanged(const QString &interface, const QVariantMap &changed, const QStringList &invalidated);
    void onLevel(double level);
    void onTranscript(const QString &text, bool final);
    void onResponse(const QString &text);
    void onPlayback(const QString &status);

private:
    void apply(const QVariantMap &properties);

    QDBusConnection m_bus;
    AssistModel *m_model;
    QDBusServiceWatcher *m_watcher;
};
