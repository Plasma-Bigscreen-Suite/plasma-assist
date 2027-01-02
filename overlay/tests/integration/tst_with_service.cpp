// The overlay's client against the real Python service, which talks to the fake Home Assistant and
// records from the stub pw-record. Needs $ASSIST_PYTHON: a Python with the plasma_assist package
// and its test dependencies (skipped without it, except in CI, where that fails). Everything runs with a private HOME on the test's own session bus.
#include "core/assistmodel.h"
#include "service/assistclient.h"

#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusUnixFileDescriptor>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QStringList>
#include <QTemporaryDir>
#include <QTest>

#include <csignal>
#include <sys/socket.h>
#include <unistd.h>

namespace
{
// The settings windows running now: processes of the built program.
QList<qint64> settingsWindows()
{
    QList<qint64> found;
    const QString program = QFileInfo(QStringLiteral(ASSIST_SETTINGS_BINARY)).canonicalFilePath();
    for (const QString &entry : QDir(QStringLiteral("/proc")).entryList(QDir::Dirs)) {
        bool number = false;
        const qint64 pid = entry.toLongLong(&number);
        if (number && QFileInfo(QStringLiteral("/proc/%1/exe").arg(entry)).canonicalFilePath() == program) {
            found.append(pid);
        }
    }
    return found;
}

QDBusMessage openSettings()
{
    return QDBusConnection::sessionBus().call(QDBusMessage::createMethodCall(QLatin1String(AssistClient::Service), QLatin1String(AssistClient::Path),
                                                                             QStringLiteral("org.bigscreen.Assist.Local"), QStringLiteral("OpenSettings")));
}
}

namespace
{
const QString Source = QStringLiteral(ASSIST_SOURCE_DIR);
const QByteArray Token = "eyJhbGciOiJIUzI1NiJ9." + QByteArray(100, 'q');
}

class TestWithService : public QObject
{
    Q_OBJECT

    QTemporaryDir m_home;
    QProcessEnvironment m_environment;
    std::unique_ptr<QProcess> m_fake;
    std::unique_ptr<QProcess> m_service;

    void stop(std::unique_ptr<QProcess> &process)
    {
        if (process && process->state() != QProcess::NotRunning) {
            ::kill(pid_t(process->processId()), SIGTERM);
            if (!process->waitForFinished(15000)) {
                process->kill();
                process->waitForFinished();
            }
        }
        process.reset();
    }

private Q_SLOTS:
    void initTestCase()
    {
        const QString python = qEnvironmentVariable("ASSIST_PYTHON");
        if (python.isEmpty() && qEnvironmentVariableIsSet("CI")) {
            QFAIL("ASSIST_PYTHON is not set: in CI this test must run");
        }
        if (python.isEmpty()) {
            QSKIP("ASSIST_PYTHON is not set");
        }
        QVERIFY(m_home.isValid());
        const QString home = m_home.path();
        QDir().mkpath(home + QStringLiteral("/runtime"));
        QFile::setPermissions(home + QStringLiteral("/runtime"), QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner);
        m_environment = QProcessEnvironment::systemEnvironment();
        m_environment.insert(QStringLiteral("HOME"), home);
        m_environment.insert(QStringLiteral("XDG_CONFIG_HOME"), home + QStringLiteral("/config"));
        m_environment.insert(QStringLiteral("XDG_DATA_HOME"), home + QStringLiteral("/data"));
        m_environment.insert(QStringLiteral("XDG_RUNTIME_DIR"), home + QStringLiteral("/runtime"));
        m_environment.insert(QStringLiteral("XDG_CACHE_HOME"), home + QStringLiteral("/cache"));
        m_environment.insert(QStringLiteral("XDG_STATE_HOME"), home + QStringLiteral("/state"));
        m_environment.insert(QStringLiteral("PATH"), Source + QStringLiteral("/tests/fixtures/bin:") + m_environment.value(QStringLiteral("PATH")));
        m_environment.insert(QStringLiteral("PYTHONPATH"), Source + QStringLiteral("/src:") + Source);
        m_environment.insert(QStringLiteral("STUB_AUDIO"), Source + QStringLiteral("/tests/fixtures/audio/command.wav"));
        m_environment.insert(QStringLiteral("STUB_PW_STATE"), home + QStringLiteral("/pipewire.json"));
        // The real settings window, which the service starts (offscreen, as this test runs).
        m_environment.insert(QStringLiteral("PLASMA_ASSIST_SETTINGS"), QStringLiteral(ASSIST_SETTINGS_BINARY));
        QFile state(home + QStringLiteral("/pipewire.json"));
        QVERIFY(state.open(QIODevice::WriteOnly));
        state.write(R"({"volumes": {}, "nodes": [], "sources": ["@DEFAULT_AUDIO_SOURCE@"]})");
        state.close();

        // The fake Home Assistant, as a program.
        QFile scenario(home + QStringLiteral("/scenario.json"));
        QVERIFY(scenario.open(QIODevice::WriteOnly));
        scenario.write(QJsonDocument(QJsonObject{{QStringLiteral("token"), QString::fromLatin1(Token)}, {QStringLiteral("vad_bytes"), 16000}}).toJson());
        scenario.close();
        m_fake = std::make_unique<QProcess>();
        m_fake->setWorkingDirectory(Source);
        m_fake->setProcessEnvironment(m_environment);
        m_fake->start(python, {QStringLiteral("-m"), QStringLiteral("tests.fake_ha"), scenario.fileName()});
        QVERIFY(m_fake->waitForReadyRead(20000));
        const QByteArray port = m_fake->readLine().trimmed().split(' ').value(1);
        QVERIFY(!port.isEmpty());

        // Its address and token, private to the owner as the service insists.
        const QString config = home + QStringLiteral("/config/plasma-assist");
        QDir().mkpath(config);
        QFile::setPermissions(config, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner);
        QFile credentials(config + QStringLiteral("/credentials.json"));
        QVERIFY(credentials.open(QIODevice::WriteOnly));
        QVERIFY(credentials.setPermissions(QFile::ReadOwner | QFile::WriteOwner));
        credentials.write("{\"url\": \"http://127.0.0.1:" + port + "\", \"token\": \"" + Token + "\"}");
        credentials.close();

        m_service = std::make_unique<QProcess>();
        m_service->setWorkingDirectory(home);
        m_service->setProcessEnvironment(m_environment);
        m_service->setProcessChannelMode(QProcess::ForwardedErrorChannel);
        m_service->start(python, {QStringLiteral("-m"), QStringLiteral("plasma_assist.cli"), QStringLiteral("voice")});
        QVERIFY(m_service->waitForStarted());
    }

    void cleanupTestCase()
    {
        stop(m_service);
        stop(m_fake);
    }

    void aTurnAsTheOverlaySeesIt()
    {
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTRY_VERIFY_WITH_TIMEOUT(model.connected(), 20000);

        // Home Assistant connects in the background: activate until it is accepted.
        QStringList states;
        connect(&model, &AssistModel::stateChanged, this, [&] {
            states.append(model.state());
        });
        QString reply;
        for (int attempt = 0; attempt < 100; ++attempt) {
            QDBusMessage call = QDBusMessage::createMethodCall(QLatin1String(AssistClient::Service), QLatin1String(AssistClient::Path),
                                                               QLatin1String(AssistClient::Interface), QStringLiteral("Execute"));
            call << QStringLiteral(R"({"id": "overlay-test-%1", "command": "activate", "source": "cli"})").arg(attempt);
            reply = QDBusConnection::sessionBus().call(call).arguments().value(0).toString();
            if (reply.contains(QLatin1String("\"ok\": true"))) {
                break;
            }
            QTest::qWait(200);
        }
        QVERIFY2(reply.contains(QLatin1String("\"ok\": true")), qPrintable(reply));
        QTRY_VERIFY_WITH_TIMEOUT(states.contains(QStringLiteral("listening")), 10000);
        QTRY_COMPARE_WITH_TIMEOUT(model.response(), QStringLiteral("Turned on the lights"), 10000);
        QCOMPARE(model.transcript(), QStringLiteral("turn on the lights"));
        QVERIFY(model.transcriptFinal());
        QCOMPARE(model.question(), QStringLiteral("turn on the lights"));
        QVERIFY(model.presented());
        QVERIFY(model.visible());
        QTRY_COMPARE_WITH_TIMEOUT(model.state(), QStringLiteral("idle"), 20000);
        QTRY_VERIFY_WITH_TIMEOUT(!model.presented(), 5000);
        QVERIFY(!model.visible());

        // Back while the assistant is on screen takes it away; with nothing on screen, nothing.
        const auto execute = [](const QString &command, int number) {
            QDBusMessage call = QDBusMessage::createMethodCall(QLatin1String(AssistClient::Service), QLatin1String(AssistClient::Path),
                                                               QLatin1String(AssistClient::Interface), QStringLiteral("Execute"));
            call << QStringLiteral(R"({"id": "overlay-back-%1", "command": "%2"})").arg(number).arg(command);
            return QDBusConnection::sessionBus().call(call).arguments().value(0).toString();
        };
        QVERIFY(execute(QStringLiteral("back"), 1).contains(QLatin1String(R"("action": "none")")));
        QVERIFY(execute(QStringLiteral("activate"), 2).contains(QLatin1String("\"ok\": true")));
        QTRY_VERIFY_WITH_TIMEOUT(model.visible(), 10000);
        QVERIFY(execute(QStringLiteral("back"), 3).contains(QLatin1String(R"("action": "dismissed")")));
        QTRY_VERIFY_WITH_TIMEOUT(!model.visible(), 5000);
        QCOMPARE(model.state(), QStringLiteral("idle"));
    }

    void aTurnFromAPhoneSaysWhichPhone()
    {
        AssistModel model;
        AssistClient client(QDBusConnection::sessionBus(), &model);
        QTRY_VERIFY_WITH_TIMEOUT(model.connected(), 20000);
        QCOMPARE(model.from(), QString());

        // Couchloom Cast is another program on the bus: the service takes turns only from the owner of its name.
        QDBusConnection cast = QDBusConnection::connectToBus(QDBusConnection::SessionBus, QStringLiteral("cast"));
        QVERIFY(cast.registerService(QStringLiteral("org.bigscreen.Cast")));
        const auto open = [&cast](const QByteArray &request, int *end) {
            int ends[2];
            if (::socketpair(AF_UNIX, SOCK_STREAM, 0, ends) != 0) {
                return QStringLiteral("no socket");
            }
            *end = ends[0];
            QDBusMessage call = QDBusMessage::createMethodCall(QLatin1String(AssistClient::Service), QLatin1String(AssistClient::Path),
                                                               QStringLiteral("org.bigscreen.Assist.Input"), QStringLiteral("Open"));
            call << QString::fromUtf8(request) << QVariant::fromValue(QDBusUnixFileDescriptor(ends[1]));
            ::close(ends[1]); // the message has its own copy
            const QDBusMessage reply = cast.call(call);
            return reply.type() == QDBusMessage::ReplyMessage ? reply.arguments().value(0).toString() : reply.errorMessage();
        };

        // A typed request: nothing listens, and what was typed is the question.
        int end = -1;
        QString reply = open(R"({"id": "phone-1", "input": "text", "text": "turn on the lights", "destination": "tv", "label": "Pixel 8"})", &end);
        QVERIFY2(reply.contains(QLatin1String("\"ok\": true")), qPrintable(reply));
        QTRY_COMPARE_WITH_TIMEOUT(model.from(), QStringLiteral("from Pixel 8"), 10000);
        QTRY_COMPARE_WITH_TIMEOUT(model.question(), QStringLiteral("turn on the lights"), 10000);
        QTRY_COMPARE_WITH_TIMEOUT(model.response(), QStringLiteral("Turned on the lights"), 10000);
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
        QTRY_COMPARE_WITH_TIMEOUT(model.state(), QStringLiteral("idle"), 20000);
        QTRY_VERIFY_WITH_TIMEOUT(!model.presented(), 5000);
        ::close(end);

        // A spoken one, taken away with Back on the television's remote.
        reply = open(R"({"id": "phone-2", "input": "audio", "mode": "hold", "destination": "tv", "label": "Living room tablet"})", &end);
        QVERIFY2(reply.contains(QLatin1String("\"ok\": true")), qPrintable(reply));
        QTRY_COMPARE_WITH_TIMEOUT(model.state(), QStringLiteral("listening"), 10000);
        QCOMPARE(model.from(), QStringLiteral("from Living room tablet"));
        QCOMPARE(model.question(), QString());
        QDBusMessage back = QDBusMessage::createMethodCall(QLatin1String(AssistClient::Service), QLatin1String(AssistClient::Path),
                                                           QLatin1String(AssistClient::Interface), QStringLiteral("Execute"));
        back << QStringLiteral(R"({"id": "phone-back", "command": "back"})");
        QVERIFY(QDBusConnection::sessionBus().call(back).arguments().value(0).toString().contains(QLatin1String(R"("action": "dismissed")")));
        QTRY_VERIFY_WITH_TIMEOUT(!model.visible(), 5000);
        QCOMPARE(model.state(), QStringLiteral("idle"));
        ::close(end);

        // The next turn starts at the television: no phone is named.
        QDBusMessage activate = QDBusMessage::createMethodCall(QLatin1String(AssistClient::Service), QLatin1String(AssistClient::Path),
                                                               QLatin1String(AssistClient::Interface), QStringLiteral("Execute"));
        activate << QStringLiteral(R"({"id": "after-phone", "command": "activate"})");
        QVERIFY(QDBusConnection::sessionBus().call(activate).arguments().value(0).toString().contains(QLatin1String("\"ok\": true")));
        QTRY_VERIFY_WITH_TIMEOUT(model.visible(), 10000);
        QCOMPARE(model.from(), QString());
        QTRY_COMPARE_WITH_TIMEOUT(model.state(), QStringLiteral("idle"), 20000);
        QTRY_VERIFY_WITH_TIMEOUT(!model.presented(), 5000);
        QDBusConnection::disconnectFromBus(QStringLiteral("cast"));
    }

    // Last: it stops the service.
    void theSettingsWindowOpensOnceAndClosesWithTheService()
    {
        QVERIFY(settingsWindows().isEmpty());
        QDBusMessage reply = openSettings();
        QVERIFY2(reply.type() == QDBusMessage::ReplyMessage, qPrintable(reply.errorMessage()));
        QTRY_COMPARE_WITH_TIMEOUT(settingsWindows().size(), 1, 20000);
        const qint64 window = settingsWindows().first();
        // It reads the settings through Local and stays up.
        QTest::qWait(1500);
        // Asked again: the same window is raised.
        reply = openSettings();
        QVERIFY2(reply.type() == QDBusMessage::ReplyMessage, qPrintable(reply.errorMessage()));
        QTest::qWait(1000);
        QCOMPARE(settingsWindows(), QList<qint64>{window});
        // The service stops: the window goes with it, through its normal exit.
        stop(m_service);
        QTRY_VERIFY_WITH_TIMEOUT(settingsWindows().isEmpty(), 15000);
    }
};

QTEST_GUILESS_MAIN(TestWithService)
#include "tst_with_service.moc"
