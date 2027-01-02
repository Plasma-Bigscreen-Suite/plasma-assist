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
#include <QQuickItem>
#include <QQuickView>
#include <QSignalSpy>
#include <QTest>
#include <QTimer>

namespace
{
using namespace Qt::StringLiterals;

const QString Ok = uR"({"ok": true, "result": {}})"_s;

// The demo's settings after an update run that did not install a release.
QString refused()
{
    QJsonObject reply = demoSettings();
    QJsonObject result = reply[u"result"_s].toObject();
    QJsonObject updates = result[u"updates"_s].toObject();
    updates[u"checked"_s] = u"2026-12-07T04:41:00+00:00"_s;
    updates[u"problem"_s] = QJsonObject{{u"version"_s, u"0.12.0"_s}, {u"kind"_s, u"programs"_s}, {u"details"_s, u"install cmake"_s}};
    result[u"updates"_s] = updates;
    reply[u"result"_s] = result;
    return QString::fromUtf8(QJsonDocument(reply).toJson(QJsonDocument::Compact));
}

// The texts and the pictures' sources under an item.
QStringList shownIn(QQuickItem *root)
{
    QStringList list;
    QList<QQuickItem *> all{root};
    while (!all.isEmpty()) {
        QQuickItem *item = all.takeFirst();
        all.append(item->childItems());
        if (item->isVisible()) {
            list.append(item->property("text").toString() + item->property("source").toUrl().toString());
        }
    }
    return list;
}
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
    QString UpdateNow(const QDBusMessage &m) { return m_fake->answer(u"UpdateNow"_s, Ok, m); }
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

    // Nothing else tells when a run that installed nothing has ended.
    void afterUpdateNowTheRecordIsReadUntilTheRunHasEnded()
    {
        appear();
        SettingsModel model;
        SettingsClient client(QDBusConnection::sessionBus(), &model);
        client.setWatchInterval(50);
        QTRY_COMPARE(status(model, 3), u"Connected"_s);
        for (int i = 0; i < 5; ++i) {
            model.key(Qt::Key_Down);
        }
        model.key(Qt::Key_Right);
        for (int i = 0; i < 4; ++i) {
            model.key(Qt::Key_Down);
        }
        QTest::qWait(200);
        const qsizetype reads = m_fake->calls.count(u"GetSettings"_s);
        QTest::qWait(200);
        QCOMPARE(m_fake->calls.count(u"GetSettings"_s), reads); // not before
        model.key(Qt::Key_Return);
        QTRY_VERIFY(m_fake->calls.contains(u"UpdateNow"_s));
        QTRY_VERIFY(m_fake->calls.count(u"GetSettings"_s) > reads + 3);
        QCOMPARE(model.rows().size(), 6);
        m_fake->settings = refused();
        QTRY_COMPARE(model.rows().size(), 7);
        QCOMPARE(model.rows().first().toMap().value(u"label"_s).toString(),
                 u"Update to 0.12.0 was not installed: its on-screen program cannot run on this TV"_s);
        QTest::qWait(200);
        const qsizetype after = m_fake->calls.count(u"GetSettings"_s);
        QTest::qWait(200);
        QCOMPARE(m_fake->calls.count(u"GetSettings"_s), after); // and not after
        // While the update restarts the service nothing is asked, which would start it.
        model.key(Qt::Key_Return);
        QTRY_COMPARE(m_fake->calls.count(u"UpdateNow"_s), 2);
        vanish();
        QTRY_VERIFY(!model.serviceRunning());
        QTest::qWait(200);
        QCOMPARE(model.message(), u"The assistant is not running"_s);
    }

    void theProgramShowsTheWarning()
    {
        appear();
        m_fake->settings = refused();
        QStringList opened;
        QStringList updates;
        QTimer::singleShot(1500, qGuiApp, [&] {
            QQuickView *view = nullptr;
            for (QWindow *window : QGuiApplication::topLevelWindows()) {
                view = view ? view : qobject_cast<QQuickView *>(window);
            }
            if (view) {
                opened = shownIn(view->rootObject());
                for (const Qt::Key key : {Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Return}) {
                    QTest::keyClick(view, key);
                }
                QTest::qWait(300);
                updates = shownIn(view->rootObject());
            }
            QGuiApplication::quit();
        });
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s}), 0);
        // The symbol as soon as it opens; the words in the section it is on.
        QCOMPARE(opened.filter(u"dialog-warning"_s).size(), 1);
        QCOMPARE(updates.filter(u"dialog-warning"_s).size(), 2);
        QVERIFY(updates.contains(u"Update to 0.12.0 was not installed: its on-screen program cannot run on this TV"_s));
        QVERIFY(updates.contains(u"Install cmake"_s));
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
