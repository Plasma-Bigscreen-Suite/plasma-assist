// The settings window's D-Bus client against a fake org.bigscreen.Assist (both interfaces) on the
// test's own session bus (the tests run under dbus-run-session). The fake has its own connection,
// so it can come and go; it can also own org.bigscreen.Bridge.
#include "core/settingsmodel.h"
#include "settings/settingsapp.h"
#include "settings/settingsclient.h"

#include <QDBusAbstractAdaptor>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QGuiApplication>
#include <QJsonDocument>
#include <QSignalSpy>
#include <QTest>
#include <QTimer>

namespace
{
using namespace Qt::StringLiterals;

const QString Ok = uR"({"ok": true, "result": {}})"_s;
}

// What the fake service records and answers; its two interfaces are adaptors on one object.
class Fake : public QObject
{
    Q_OBJECT

public:
    QStringList calls;
    QString settings = QString::fromUtf8(QJsonDocument(demoSettings()).toJson(QJsonDocument::Compact));
    bool broken = false;

    QString answer(const QString &call, const QString &result, const QDBusMessage &message)
    {
        calls.append(call);
        if (broken) {
            message.setDelayedReply(true);
            QDBusConnection(u"fake-assist"_s).send(message.createErrorReply(u"org.bigscreen.Assist.Error.Internal"_s, u"broken"_s));
            return QString();
        }
        return result;
    }
};

class FakeAssist : public QDBusAbstractAdaptor
{
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.bigscreen.Assist")

public:
    explicit FakeAssist(Fake *fake)
        : QDBusAbstractAdaptor(fake)
        , m_fake(fake)
    {
    }

public Q_SLOTS:
    QString Execute(const QString &request, const QDBusMessage &message) { return m_fake->answer(u"Execute "_s + request, Ok, message); }

Q_SIGNALS:
    void StateChanged();
    void Level(double value);

private:
    Fake *m_fake;
};

class FakeLocal : public QDBusAbstractAdaptor
{
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.bigscreen.Assist.Local")

public:
    explicit FakeLocal(Fake *fake)
        : QDBusAbstractAdaptor(fake)
        , m_fake(fake)
    {
    }

public Q_SLOTS:
    QString GetSettings(const QDBusMessage &m) { return m_fake->answer(u"GetSettings"_s, m_fake->settings, m); }
    QString Configure(const QString &values, const QDBusMessage &m) { return m_fake->answer(u"Configure "_s + values, u"not JSON"_s, m); }
    QString Reset(const QString &names, const QDBusMessage &m) { return m_fake->answer(u"Reset "_s + names, Ok, m); }
    QString TestConnection(const QString &url, const QString &token, const QDBusMessage &m)
    {
        return m_fake->answer(u"TestConnection %1 %2"_s.arg(url, token), Ok, m);
    }
    QString SaveCredentials(const QString &url, const QString &token, const QDBusMessage &m)
    {
        return m_fake->answer(u"SaveCredentials %1 %2"_s.arg(url, token), Ok, m);
    }
    QString ForgetHomeAssistant(const QDBusMessage &m) { return m_fake->answer(u"ForgetHomeAssistant"_s, Ok, m); }
    QString Pipelines(const QDBusMessage &m) { return m_fake->answer(u"Pipelines"_s, uR"({"ok": true, "result": {"pipelines": [], "preferred": null}})"_s, m); }
    QString Microphones(const QDBusMessage &m) { return m_fake->answer(u"Microphones"_s, uR"({"ok": true, "result": {"microphones": []}})"_s, m); }
    QString TestMicrophone(bool on, const QDBusMessage &m) { return m_fake->answer(u"TestMicrophone %1"_s.arg(on ? 1 : 0), Ok, m); }

Q_SIGNALS:
    void Raise();

private:
    Fake *m_fake;
};

class TestSettingsClient : public QObject
{
    Q_OBJECT

    QDBusConnection m_fakeBus = QDBusConnection(QString());
    Fake *m_fake = nullptr;
    FakeAssist *m_assist = nullptr;
    FakeLocal *m_local = nullptr;

    void appear()
    {
        m_fakeBus = QDBusConnection::connectToBus(QDBusConnection::SessionBus, u"fake-assist"_s);
        QVERIFY(m_fakeBus.isConnected());
        m_fake = new Fake;
        m_assist = new FakeAssist(m_fake);
        m_local = new FakeLocal(m_fake);
        QVERIFY(m_fakeBus.registerObject(QLatin1String(SettingsClient::Path), m_fake, QDBusConnection::ExportAdaptors));
        QVERIFY(m_fakeBus.registerService(QLatin1String(SettingsClient::Service)));
    }

    void vanish()
    {
        m_fakeBus.unregisterService(QLatin1String(SettingsClient::Service));
        m_fakeBus.unregisterService(QLatin1String(SettingsClient::Bridge));
        m_fakeBus.unregisterObject(QLatin1String(SettingsClient::Path));
        QDBusConnection::disconnectFromBus(u"fake-assist"_s);
        delete m_fake;
        m_fake = nullptr;
        m_assist = nullptr;
        m_local = nullptr;
    }

    QString status(SettingsModel &model, int line) { return model.status().value(line).toMap().value(u"value"_s).toString(); }

private Q_SLOTS:
    void cleanup()
    {
        if (m_fake) {
            vanish();
        }
    }

    void theServiceAndTheBridgeComeAndGo()
    {
        SettingsModel model;
        SettingsClient client(QDBusConnection::sessionBus(), &model);
        QVERIFY(!model.serviceRunning());
        QCOMPARE(status(model, 2), u"Not running"_s);
        appear();
        QTRY_VERIFY(model.serviceRunning());
        // Read at once: the settings and the microphones.
        QTRY_COMPARE(status(model, 3), u"Connected"_s);
        QTRY_VERIFY(m_fake->calls.contains(u"Microphones"_s));
        QVERIFY(m_fake->calls.contains(u"Pipelines"_s)); // connected: its pipelines
        QVERIFY(m_fakeBus.registerService(QLatin1String(SettingsClient::Bridge)));
        QTRY_COMPARE(status(model, 2), u"Running"_s);
        QVERIFY(m_fakeBus.unregisterService(QLatin1String(SettingsClient::Bridge)));
        QTRY_COMPARE(status(model, 2), u"Not running"_s);
        vanish();
        QTRY_VERIFY(!model.serviceRunning());
        QCOMPARE(model.message(), u"The assistant is not running"_s);
    }

    void requestsGoToTheirInterfaceAndAnswersComeBack()
    {
        appear();
        QVERIFY(m_fakeBus.registerService(QLatin1String(SettingsClient::Bridge)));
        SettingsModel model;
        model.setSendDelay(0);
        SettingsClient client(QDBusConnection::sessionBus(), &model);
        QVERIFY(model.serviceRunning());
        QCOMPARE(status(model, 2), u"Running"_s);
        QTRY_COMPARE(status(model, 3), u"Connected"_s);
        // Execute to org.bigscreen.Assist, the rest to Local.
        model.key(Qt::Key_Down);
        model.key(Qt::Key_Down);
        model.key(Qt::Key_Right); // Microphone
        model.key(Qt::Key_Right); // mute
        QTRY_VERIFY(m_fake->calls.filter(u"set_muted"_s).size() == 1);
        model.key(Qt::Key_Down);
        model.key(Qt::Key_Down);
        model.key(Qt::Key_Return); // the microphone test, held
        QTRY_VERIFY(m_fake->calls.contains(u"TestMicrophone 1"_s));
        // The level is shown while it runs.
        Q_EMIT m_assist->Level(0.4);
        QTRY_COMPARE(model.level(), 0.4);
        model.release(Qt::Key_Return);
        QTRY_VERIFY(m_fake->calls.contains(u"TestMicrophone 0"_s));
        // Configure's answer is not JSON: the window says the assistant did not answer.
        model.key(Qt::Key_Up);
        model.key(Qt::Key_Left);
        QTRY_VERIFY(m_fake->calls.contains(uR"(Configure {"microphone":null})"_s));
        QTRY_COMPARE(model.message(), u"The assistant did not answer"_s);
        // StateChanged: the settings are read again.
        const qsizetype reads = m_fake->calls.count(u"GetSettings"_s);
        Q_EMIT m_assist->StateChanged();
        QTRY_VERIFY(m_fake->calls.count(u"GetSettings"_s) > reads);
        // An error reply: said in plain words.
        m_fake->broken = true;
        model.key(Qt::Key_Escape);
        model.key(Qt::Key_Up);
        model.key(Qt::Key_Up);
        model.key(Qt::Key_Right); // Home Assistant
        model.key(Qt::Key_Down);
        model.key(Qt::Key_Down);
        model.key(Qt::Key_Return); // Test connection
        QVERIFY(model.busy());
        QTRY_VERIFY(!model.busy());
        QCOMPARE(model.message(), u"The assistant did not answer"_s);
    }

    void raiseIsPassedOn()
    {
        appear();
        SettingsModel model;
        SettingsClient client(QDBusConnection::sessionBus(), &model);
        QSignalSpy raised(&client, &SettingsClient::raiseRequested);
        Q_EMIT m_local->Raise();
        QTRY_COMPARE(raised.count(), 1);
    }

    void theProgramRunsUntilAskedToEnd()
    {
        appear();
        // Raised while it runs, then ended as SIGTERM would.
        QTimer::singleShot(500, m_local, &FakeLocal::Raise);
        QTimer::singleShot(1500, qGuiApp, &QGuiApplication::quit);
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s}), 0);
        QVERIFY(m_fake->calls.contains(u"GetSettings"_s));
    }
};

QTEST_MAIN(TestSettingsClient)
#include "tst_settingsclient.moc"
