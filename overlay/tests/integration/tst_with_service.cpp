// The overlay's client against the real Python service, which talks to the fake Home Assistant and
// records from the stub pw-record. Needs $ASSIST_PYTHON: a Python with the plasma_assist package
// and its test dependencies (skipped without it, except in CI, where that fails). Everything runs with a private HOME on the test's own session bus.
#include "core/assistmodel.h"
#include "service/assistclient.h"

#include <QDBusConnection>
#include <QDBusMessage>
#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QStringList>
#include <QTemporaryDir>
#include <QTest>

#include <csignal>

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
        QTRY_COMPARE_WITH_TIMEOUT(model.state(), QStringLiteral("idle"), 20000);
    }
};

QTEST_GUILESS_MAIN(TestWithService)
#include "tst_with_service.moc"
