// The D-Bus client against a fake org.bigscreen.Assist on the test's own session bus (the tests
// run under dbus-run-session). The fake has its own connection, so it can come and go.
#include "core/assistmodel.h"
#include "service/assistclient.h"

#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusVariant>
#include <QSignalSpy>
#include <QTest>

class FakeAssist : public QObject
{
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.bigscreen.Assist")
    Q_PROPERTY(uint Protocol READ protocol)
    Q_PROPERTY(QString Version READ version)
    Q_PROPERTY(QString State READ state)
    Q_PROPERTY(bool Streaming READ streaming)
    Q_PROPERTY(QString Mode READ mode)
    Q_PROPERTY(QString Origin READ origin)

public:
    QString m_state = QStringLiteral("listening");
    bool m_streaming = true;

    uint protocol() const { return 1; }
    QString version() const { return QStringLiteral("1.2.3"); }
    QString state() const { return m_state; }
    bool streaming() const { return m_streaming; }
    QString mode() const { return QStringLiteral("hold"); }
    QString origin() const { return QStringLiteral("Pixel 8"); }

Q_SIGNALS:
    void Level(double value);
    void Transcript(const QString &text, bool final);
    void Response(const QString &text);
    void Playback(const QString &status);
};

class TestAssistClient : public QObject
{
    Q_OBJECT

    QDBusConnection m_fakeBus = QDBusConnection(QString());
    FakeAssist *m_fake = nullptr;

    void appear()
    {
        m_fakeBus = QDBusConnection::connectToBus(QDBusConnection::SessionBus, QStringLiteral("fake-assist"));
        QVERIFY(m_fakeBus.isConnected());
        m_fake = new FakeAssist;
        QVERIFY(m_fakeBus.registerObject(QLatin1String(AssistClient::Path), m_fake, QDBusConnection::ExportAllProperties | QDBusConnection::ExportAllSignals));
        QVERIFY(m_fakeBus.registerService(QLatin1String(AssistClient::Service)));
    }

    void vanish()
    {
        m_fakeBus.unregisterService(QLatin1String(AssistClient::Service));
        m_fakeBus.unregisterObject(QLatin1String(AssistClient::Path));
        QDBusConnection::disconnectFromBus(QStringLiteral("fake-assist"));
        delete m_fake;
        m_fake = nullptr;
    }

    void propertiesChanged(const QVariantMap &changed, const QString &interface = QStringLiteral("org.bigscreen.Assist"))
    {
        QDBusMessage signal = QDBusMessage::createSignal(QLatin1String(AssistClient::Path), QStringLiteral("org.freedesktop.DBus.Properties"),
                                                         QStringLiteral("PropertiesChanged"));
        signal << interface << changed << QStringList();
        QVERIFY(m_fakeBus.send(signal));
    }

private Q_SLOTS:
    void cleanup()
    {
        if (m_fake) {
            vanish();
        }
    }

    void initialPropertiesFillTheModel()
    {
        appear();
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTRY_VERIFY(model.connected());
        QCOMPARE(model.state(), QStringLiteral("listening"));
        QVERIFY(model.streaming());
        QCOMPARE(model.mode(), QStringLiteral("hold"));
        QVERIFY(model.held());
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
    }

    void aTurnAtTheTelevisionAfterAPhones()
    {
        appear();
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTRY_COMPARE(model.from(), QStringLiteral("from Pixel 8"));
        // The turn ends: the name leaves with the panel, not before it.
        propertiesChanged({{QStringLiteral("State"), QStringLiteral("idle")}, {QStringLiteral("Origin"), QString()}});
        QTRY_VERIFY(!model.visible());
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
        propertiesChanged({{QStringLiteral("State"), QStringLiteral("wake")}});
        QTRY_VERIFY(model.visible());
        QCOMPARE(model.from(), QString());
        // One change names the next phone and shows its turn.
        propertiesChanged({{QStringLiteral("State"), QStringLiteral("processing")}, {QStringLiteral("Origin"), QStringLiteral("Ana's phone")}});
        QTRY_COMPARE(model.from(), QStringLiteral("from Ana's phone"));
    }

    void serviceAppearsAfterTheClientAndGoesAway()
    {
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTest::qWait(50);
        QVERIFY(!model.connected());
        appear();
        QTRY_VERIFY(model.connected());
        QCOMPARE(model.state(), QStringLiteral("listening"));
        vanish();
        QTRY_VERIFY(!model.connected());
        QCOMPARE(model.state(), QStringLiteral("idle"));
        QVERIFY(!model.streaming());
    }

    void changesAndSignals()
    {
        appear();
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTRY_VERIFY(model.connected());
        Q_EMIT m_fake->Level(0.75);
        QTRY_COMPARE(model.level(), 0.75);
        Q_EMIT m_fake->Transcript(QStringLiteral("turn on"), false);
        QTRY_COMPARE(model.transcript(), QStringLiteral("turn on"));
        QVERIFY(!model.transcriptFinal());
        Q_EMIT m_fake->Transcript(QStringLiteral("turn on the lights"), true);
        QTRY_VERIFY(model.transcriptFinal());
        propertiesChanged({{QStringLiteral("State"), QStringLiteral("responding")},
                           {QStringLiteral("Streaming"), false},
                           {QStringLiteral("Mode"), QStringLiteral("listen")},
                           {QStringLiteral("AwaitingReply"), true}});
        QTRY_COMPARE(model.state(), QStringLiteral("responding"));
        QCOMPARE(model.mode(), QStringLiteral("listen"));
        QVERIFY(model.awaitingReply());
        QVERIFY(!model.streaming());
        Q_EMIT m_fake->Response(QStringLiteral("Turned on the lights"));
        QTRY_COMPARE(model.response(), QStringLiteral("Turned on the lights"));
        Q_EMIT m_fake->Playback(QStringLiteral("failed"));
        QTRY_COMPARE(model.playbackStatus(), QStringLiteral("Couldn't play the answer"));
        QCOMPARE(model.response(), QStringLiteral("Turned on the lights"));
        propertiesChanged({{QStringLiteral("Presented"), true}, {QStringLiteral("Expandable"), true}, {QStringLiteral("Expanded"), QStringLiteral("weather")}});
        QTRY_COMPARE(model.expanded(), QStringLiteral("weather"));
        QVERIFY(model.presented());
        QVERIFY(model.expandable());
        // The card closes and the turn ends in one change: the exchange stays on screen.
        QSignalSpy visible(&model, &AssistModel::visibleChanged);
        propertiesChanged({{QStringLiteral("Expanded"), QString()}, {QStringLiteral("State"), QStringLiteral("idle")}});
        QTRY_COMPARE(model.state(), QStringLiteral("idle"));
        QVERIFY(model.visible());
        QCOMPARE(visible.count(), 1);
    }

    void wrongTypesAndOtherInterfacesAreIgnored()
    {
        appear();
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTRY_VERIFY(model.connected());
        QSignalSpy spy(&model, &AssistModel::stateChanged);
        propertiesChanged({{QStringLiteral("State"), 7},
                           {QStringLiteral("Streaming"), QStringLiteral("yes")},
                           {QStringLiteral("Mode"), 3},
                           {QStringLiteral("AwaitingReply"), QStringLiteral("yes")},
                           {QStringLiteral("Presented"), QStringLiteral("yes")},
                           {QStringLiteral("Expanded"), true},
                           {QStringLiteral("Expandable"), 1},
                           {QStringLiteral("Origin"), 5}});
        propertiesChanged({{QStringLiteral("State"), QStringLiteral("error")}}, QStringLiteral("org.example.Other"));
        propertiesChanged({{QStringLiteral("State"), QStringLiteral("processing")}});
        QTRY_COMPARE(model.state(), QStringLiteral("processing"));
        QCOMPARE(spy.count(), 1);
        QVERIFY(model.streaming());
        QCOMPARE(model.mode(), QStringLiteral("hold"));
        QVERIFY(!model.awaitingReply());
        QVERIFY(!model.presented());
        QCOMPARE(model.expanded(), QString());
        QVERIFY(!model.expandable());
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
    }

    void serviceThatLeavesBeforeAnswering()
    {
        // GetAll fails when the name has no owner by the time it arrives: the model stays idle.
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QMetaObject::invokeMethod(&client, "onRegistered");
        QTest::qWait(200);
        QVERIFY(!model.connected());
    }
};

QTEST_GUILESS_MAIN(TestAssistClient)
#include "tst_assistclient.moc"
