// The built settings window, run as a process. --screenshot needs no display at all; the rest runs
// under the offscreen platform on the test's own session bus.
#include <QDir>
#include <QImage>
#include <QProcess>
#include <QTemporaryDir>
#include <QTest>

#include <csignal>

class TestSettingsProcess : public QObject
{
    Q_OBJECT

    // Under the offscreen platform, or with no display of any kind.
    static int run(const QStringList &arguments, QByteArray *out = nullptr, QByteArray *err = nullptr, bool display = true)
    {
        QProcess process;
        QProcessEnvironment environment = QProcessEnvironment::systemEnvironment();
        environment.insert(QStringLiteral("QT_QPA_PLATFORM"), QStringLiteral("offscreen"));
        for (const char *name : {"WAYLAND_DISPLAY", "DISPLAY", display ? "" : "QT_QPA_PLATFORM"}) {
            environment.remove(QLatin1String(name));
        }
        process.setProcessEnvironment(environment);
        process.start(QStringLiteral(ASSIST_SETTINGS_BINARY), arguments);
        if (!process.waitForFinished(60000)) {
            process.kill();
            return -1;
        }
        if (out) {
            *out = process.readAllStandardOutput();
        }
        if (err) {
            *err = process.readAllStandardError();
        }
        return process.exitStatus() == QProcess::NormalExit ? process.exitCode() : -2;
    }

private Q_SLOTS:
    void version()
    {
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--version")}, &out), 0);
        QCOMPARE(out.trimmed(), QByteArray(ASSIST_VERSION));
    }

    // Where there is no display Qt cannot start a window system and aborts: the version and a bad
    // command line are answered before it is started.
    void versionWithoutADisplay()
    {
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--version")}, &out, nullptr, false), 0);
        QCOMPARE(out.trimmed(), QByteArray(ASSIST_VERSION));
        QByteArray err;
        QCOMPARE(run({QStringLiteral("--fly")}, nullptr, &err, false), 2);
        QVERIFY2(err.contains("fly"), err.constData());
    }

    void selfTest()
    {
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--self-test")}, &out), 0);
        QVERIFY(out.contains("the view loads"));
    }

    void badArguments()
    {
        QByteArray err;
        QCOMPARE(run({QStringLiteral("--fly")}, nullptr, &err), 2);
        QVERIFY2(err.contains("fly"), err.constData());
        QCOMPARE(run({QStringLiteral("now")}, nullptr, &err), 2);
        QVERIFY2(err.contains("unexpected argument: now"), err.constData());
    }

    void screenshotsOfEveryPage()
    {
        QTemporaryDir directory;
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--screenshot"), directory.path()}, &out), 0);
        const QStringList files = QDir(directory.path()).entryList({QStringLiteral("*.png")}, QDir::Files, QDir::Name);
        QCOMPARE(files.size(), 15);
        QCOMPARE(files.first(), QStringLiteral("01-sections.png"));
        QCOMPARE(QImage(directory.filePath(files.last())).size(), QSize(1920, 1080));
        QCOMPARE(out.count('\n'), 15);
    }

    void sigtermExitsCleanly()
    {
        // No service on this bus: it shows that and waits.
        QProcess process;
        process.start(QStringLiteral(ASSIST_SETTINGS_BINARY), {});
        QVERIFY(process.waitForStarted());
        QTest::qWait(1500);
        QCOMPARE(process.state(), QProcess::Running);
        ::kill(pid_t(process.processId()), SIGTERM);
        QVERIFY(process.waitForFinished(10000));
        QCOMPARE(process.exitStatus(), QProcess::NormalExit);
        QCOMPARE(process.exitCode(), 0);
    }
};

QTEST_GUILESS_MAIN(TestSettingsProcess)
#include "tst_settings_process.moc"
