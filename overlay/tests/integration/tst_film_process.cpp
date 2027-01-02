// The built program over a film: a fake org.bigscreen.ExclusiveDisplay on the test's session bus gets
// its images.
#include "fakedisplay.h"

#include <QProcess>
#include <QTest>

#include <csignal>

class TestFilmProcess : public QObject
{
    Q_OBJECT

private Q_SLOTS:
    void theScriptedTurnInTheFilm()
    {
        FakeDisplay fake(QSize(3840, 2160), 2.25);
        fake.begin();
        QProcess program;
        program.setProcessChannelMode(QProcess::MergedChannels);
        program.start(QStringLiteral(ASSIST_OVERLAY_BINARY), {QStringLiteral("--demo")});
        QVERIFY(program.waitForStarted());
        // The turn: the panel and the glow along the four edges.
        QTRY_COMPARE_WITH_TIMEOUT(fake.images.size(), 5, 20000);
        QCOMPARE(fake.images.value(QStringLiteral("glow-0")).picture.width(), 3840);
        QTRY_VERIFY(fake.count(QStringLiteral("Update")) > 10);
        // How fast it is here, at the size of a television.
        const int before = fake.count(QStringLiteral("Update"), QStringLiteral("glow-0"));
        QTest::qWait(2000);
        qInfo("%.1f pictures of the glow a second, of 24", (fake.count(QStringLiteral("Update"), QStringLiteral("glow-0")) - before) / 2.0);
        // The film ends during the turn, and another one begins.
        fake.end();
        QTest::qWait(300);
        const qsizetype calls = fake.calls.size();
        QVERIFY(fake.images.isEmpty());
        QTest::qWait(300);
        QCOMPARE(fake.calls.size(), calls);
        fake.begin();
        QTRY_COMPARE_WITH_TIMEOUT(fake.images.size(), 5, 20000);
        // The script ends its turn, and everything goes.
        QTRY_VERIFY_WITH_TIMEOUT(fake.images.isEmpty(), 20000);
        ::kill(pid_t(program.processId()), SIGTERM);
        QVERIFY(program.waitForFinished(10000));
        QCOMPARE(program.exitStatus(), QProcess::NormalExit);
        QCOMPARE(program.exitCode(), 0);
        QVERIFY2(fake.faults.isEmpty(), qPrintable(fake.faults.join(QLatin1Char('\n'))));
    }
};

QTEST_GUILESS_MAIN(TestFilmProcess)
#include "tst_film_process.moc"
