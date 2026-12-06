// The built program, run as a process under the offscreen platform.
#include <QProcess>
#include <QTest>

#include <csignal>

class TestProcess : public QObject
{
    Q_OBJECT

    // Under the offscreen platform, or with no display of any kind (as in the release build's
    // container, where the version is asked for).
    static QProcess *start(const QStringList &arguments, bool display = true)
    {
        auto *process = new QProcess;
        process->setProgram(QStringLiteral(ASSIST_OVERLAY_BINARY));
        process->setArguments(arguments);
        QProcessEnvironment environment = QProcessEnvironment::systemEnvironment();
        environment.insert(QStringLiteral("QT_QPA_PLATFORM"), QStringLiteral("offscreen"));
        for (const char *name : {"WAYLAND_DISPLAY", "DISPLAY", display ? "" : "QT_QPA_PLATFORM"}) {
            environment.remove(QLatin1String(name));
        }
        process->setProcessEnvironment(environment);
        process->start();
        return process;
    }

    static int run(const QStringList &arguments, QByteArray *out = nullptr, QByteArray *err = nullptr, bool display = true)
    {
        std::unique_ptr<QProcess> process(start(arguments, display));
        if (!process->waitForFinished(20000)) {
            process->kill();
            return -1;
        }
        if (out) {
            *out = process->readAllStandardOutput();
        }
        if (err) {
            *err = process->readAllStandardError();
        }
        return process->exitStatus() == QProcess::NormalExit ? process->exitCode() : -2;
    }

private Q_SLOTS:
    void selfTest()
    {
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--self-test")}, &out), 0);
        QVERIFY(out.contains("the views load"));
    }

    void demo() { QCOMPARE(run({QStringLiteral("--demo"), QStringLiteral("--exit-after-ms"), QStringLiteral("1500"), QStringLiteral("--motion=reduced")}), 0); }

    void demoLongerThanTheScript()
    {
        QCOMPARE(run({QStringLiteral("--demo"), QStringLiteral("--exit-after-ms=14000"), QStringLiteral("--colors=#000000,#ffffff")}), 0);
    }

    void badArguments_data()
    {
        QTest::addColumn<QStringList>("arguments");
        QTest::addColumn<QByteArray>("message");
        QTest::newRow("one colour") << QStringList{QStringLiteral("--colors"), QStringLiteral("red")} << QByteArray("2 to 6");
        QTest::newRow("unknown option") << QStringList{QStringLiteral("--fly")} << QByteArray("fly");
        QTest::newRow("positional") << QStringList{QStringLiteral("now")} << QByteArray("unexpected argument");
        QTest::newRow("exit time") << QStringList{QStringLiteral("--exit-after-ms=soon")} << QByteArray("whole number");
        QTest::newRow("negative exit time") << QStringList{QStringLiteral("--exit-after-ms=-5")} << QByteArray("whole number");
    }

    void badArguments()
    {
        QFETCH(QStringList, arguments);
        QFETCH(QByteArray, message);
        QByteArray err;
        QCOMPARE(run(arguments, nullptr, &err), 2);
        QVERIFY2(err.contains(message), err.constData());
    }

    void version()
    {
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--version")}, &out), 0);
        QCOMPARE(out.trimmed(), QByteArray(ASSIST_VERSION));
    }

    // The release build asks for the version where there is no display; Qt cannot start a window
    // system there and aborts, so the answer has to come before it is started. A bad command line
    // is answered there too.
    void versionWithoutADisplay()
    {
        QByteArray out;
        QCOMPARE(run({QStringLiteral("--version")}, &out, nullptr, false), 0);
        QCOMPARE(out.trimmed(), QByteArray(ASSIST_VERSION));
        QByteArray err;
        QCOMPARE(run({QStringLiteral("--fly")}, nullptr, &err, false), 2);
        QVERIFY2(err.contains("fly"), err.constData());
    }

    void sigtermExitsCleanly()
    {
        // Without --demo it follows the service (absent here) and waits.
        std::unique_ptr<QProcess> process(start({}));
        QVERIFY(process->waitForStarted());
        QTest::qWait(1500);
        QCOMPARE(process->state(), QProcess::Running);
        ::kill(pid_t(process->processId()), SIGTERM);
        QVERIFY(process->waitForFinished(10000));
        QCOMPARE(process->exitStatus(), QProcess::NormalExit);
        QCOMPARE(process->exitCode(), 0);
    }
};

QTEST_GUILESS_MAIN(TestProcess)
#include "tst_process.moc"
