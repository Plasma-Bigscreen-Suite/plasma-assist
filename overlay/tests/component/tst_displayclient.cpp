// The client of org.bigscreen.ExclusiveDisplay against a fake service on the test's session bus.
#include "fakedisplay.h"
#include "service/displayclient.h"

#include <QSignalSpy>
#include <QTest>

class TestDisplayClient : public QObject
{
    Q_OBJECT

    static QDBusConnection bus() { return QDBusConnection::sessionBus(); }

private Q_SLOTS:
    void withoutTheServiceTheDisplayIsFree()
    {
        DisplayClient client(bus());
        QSignalSpy changed(&client, &DisplayClient::changed);
        QTest::qWait(100);
        QVERIFY(!client.inUse());
        QVERIFY(!client.film());
        QCOMPARE(changed.count(), 0);
        QVERIFY(!bus().interface()->isServiceRegistered(QLatin1String(DisplayClient::OwnName)));
    }

    void followsAFilm()
    {
        DisplayClient client(bus());
        FakeDisplay fake;
        QTest::qWait(50);
        QVERIFY(!client.inUse());
        fake.starting();
        QTRY_VERIFY(client.inUse());
        QVERIFY(!client.film());
        fake.begin();
        QTRY_VERIFY(client.film());
        QCOMPARE(client.film()->area, QRect(0, 0, 1920, 1080));
        QCOMPARE(bus().interface()->serviceOwner(QLatin1String(DisplayClient::OwnName)).value(), bus().baseService());
        // What does not matter here changes nothing.
        QSignalSpy changed(&client, &DisplayClient::changed);
        fake.setInfo(FakeDisplay::info(QSize(1920, 1080), 1, 24, QStringLiteral("full")).replace(QStringLiteral("pcm"), QStringLiteral("passthrough")));
        QTest::qWait(50);
        QCOMPARE(changed.count(), 0);
        fake.setInfo(FakeDisplay::info(QSize(3840, 2160), 2, 10, QStringLiteral("reduced")));
        QTRY_COMPARE(changed.count(), 1);
        QCOMPARE(client.film()->updateHz, 10);
        fake.end();
        QTRY_VERIFY(!client.inUse());
        QVERIFY(!client.film());
    }

    void aFilmThatPlaysAlready()
    {
        FakeDisplay fake;
        fake.begin();
        DisplayClient client(bus());
        QTRY_VERIFY(client.film() && client.inUse());
        // The service goes: so does what it said.
        fake.leave();
        QTRY_VERIFY(!client.inUse() && !client.film());
    }

    void aServiceWithoutOverlays()
    {
        FakeDisplay fake;
        fake.overlays = false;
        fake.starting();
        DisplayClient client(bus());
        QTRY_VERIFY(client.inUse());
        QTest::qWait(50);
        QVERIFY(!client.film());
    }

    void otherInterfacesAreIgnored()
    {
        FakeDisplay fake;
        DisplayClient client(bus());
        QMetaObject::invokeMethod(&client, "onPropertiesChanged", Q_ARG(QString, QStringLiteral("org.example.Other")),
                                  Q_ARG(QVariantMap, (QVariantMap{{QStringLiteral("InUse"), true}})), Q_ARG(QStringList, QStringList()));
        QVERIFY(!client.inUse());
    }

    void images()
    {
        FakeDisplay fake;
        fake.begin();
        DisplayClient client(bus());
        QTRY_VERIFY(client.film());
        QImage picture(30, 20, QImage::Format_RGBA8888_Premultiplied);
        picture.fill(QColor(10, 20, 30));
        QDBusPendingCall call = client.submit(QStringLiteral("one"), picture, QPoint(7, -3));
        QTRY_VERIFY(call.isFinished());
        QVERIFY2(!call.isError(), qPrintable(call.error().message()));
        QCOMPARE(fake.images.value(QStringLiteral("one")).picture, picture);
        QCOMPARE(fake.images.value(QStringLiteral("one")).at, QPoint(7, -3));
        QCOMPARE(fake.images.value(QStringLiteral("one")).ttl, DisplayClient::TimeToLiveMs);
        picture.fill(Qt::red);
        client.update(QStringLiteral("one"), picture);
        QTRY_COMPARE(fake.images.value(QStringLiteral("one")).picture, picture);
        client.touch(QStringLiteral("one"));
        QTRY_COMPARE(fake.count(QStringLiteral("Touch")), 1);
        QSignalSpy dropped(&client, &DisplayClient::dropped);
        fake.drop(QStringLiteral("one"), QStringLiteral("expired"));
        QTRY_COMPARE(dropped.count(), 1);
        QCOMPARE(dropped.first(), (QVariantList{QStringLiteral("one"), QStringLiteral("expired")}));
        client.submit(QStringLiteral("two"), picture, QPoint());
        client.clear(QString());
        QTRY_COMPARE(fake.count(QStringLiteral("Clear")), 1);
        QVERIFY(fake.images.isEmpty());
        QVERIFY2(fake.faults.isEmpty(), qPrintable(fake.faults.join(QLatin1Char('\n'))));
    }
};

QTEST_GUILESS_MAIN(TestDisplayClient)
#include "tst_displayclient.moc"
