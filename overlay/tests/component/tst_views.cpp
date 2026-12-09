// The views under the offscreen platform, driven through the model. Any QML warning fails.
#include "core/appearance.h"
#include "core/assistmodel.h"
#include "service/app.h"

#include <QGuiApplication>
#include <QQuickItem>
#include <QTest>

namespace
{
QStringList warnings;

void collect(QtMsgType type, const QMessageLogContext &, const QString &message)
{
    if (type != QtDebugMsg && type != QtInfoMsg && !message.contains(QLatin1String("is not a wayland window"))) {
        warnings.append(message);
    }
}
}

class TestViews : public QObject
{
    Q_OBJECT

    struct Fixture {
        AssistModel model;
        AppearanceObject appearance;
        OverlayViews views;

        explicit Fixture(const Appearance &look = Appearance(), bool shader = true)
            : appearance(look)
            , views(&model, &appearance, shader)
        {
            QString errors;
            if (!views.load(&errors)) {
                qFatal("%s", qPrintable(errors));
            }
        }

        QQuickItem *item(const char *name)
        {
            QQuickItem *root = views.main().rootObject();
            QQuickItem *found = root->objectName() == QLatin1String(name) ? root : root->findChild<QQuickItem *>(QLatin1String(name));
            if (!found) {
                found = views.dot().rootObject()->objectName() == QLatin1String(name) ? views.dot().rootObject() : nullptr;
            }
            return found;
        }
    };

private Q_SLOTS:
    void initTestCase() { qInstallMessageHandler(collect); }

    void init() { warnings.clear(); }

    void cleanup() { QVERIFY2(warnings.isEmpty(), qPrintable(warnings.join(QLatin1Char('\n')))); }

    void itemsPerState()
    {
        Fixture f;
        f.views.follow(QSize(1920, 1080));
        QVERIFY(!f.views.main().isVisible());
        f.model.setState(QStringLiteral("listening"));
        QVERIFY(f.views.main().isVisible());
        QVERIFY(f.item("waveform")->isVisible());
        QVERIFY(!f.item("captions")->isVisible());
        QVERIFY(!f.item("response")->isVisible());
        QVERIFY(f.item("glow")->isVisible() != f.item("glowFallback")->isVisible());
        f.model.setTranscript(QStringLiteral("turn on"), false);
        QVERIFY(f.item("captions")->isVisible());
        f.model.setState(QStringLiteral("processing"));
        QVERIFY(!f.item("waveform")->isVisible());
        f.model.setResponse(QStringLiteral("Turned on the lights"));
        QVERIFY(f.item("response")->isVisible());
        QVERIFY(!f.item("captions")->isVisible());
        QCOMPARE(f.item("responseText")->property("text").toString(), QStringLiteral("Turned on the lights"));
        QVERIFY(!f.item("playbackStatus")->isVisible());
        const qreal spoken = f.item("response")->height();
        f.model.setPlayback(QStringLiteral("failed"));
        QVERIFY(f.item("playbackStatus")->isVisible());
        QVERIFY(f.item("response")->height() > spoken);
        // The answer stays to be read.
        QCOMPARE(f.item("responseText")->property("text").toString(), QStringLiteral("Turned on the lights"));
        f.model.setState(QStringLiteral("idle"));
        QVERIFY(!f.views.main().isVisible());
    }

    void aHeldTurnSaysSoUntilWordsCome()
    {
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        f.model.setMode(QStringLiteral("hold"));
        f.model.setState(QStringLiteral("wake"));
        QQuickItem *prompt = f.item("holdPrompt");
        QVERIFY(prompt->isVisible());
        QCOMPARE(prompt->property("text").toString(), QStringLiteral("Listening while you hold\u2026"));
        f.model.setTranscript(QStringLiteral("turn on"), false);
        QVERIFY(!prompt->isVisible());
        QVERIFY(f.item("captions")->isVisible());
        f.model.setTranscript(QString(), false);
        QVERIFY(prompt->isVisible());
        f.model.setState(QStringLiteral("processing"));
        QVERIFY(!prompt->isVisible());
        // An ordinary turn shows no prompt.
        f.model.setMode(QStringLiteral("listen"));
        f.model.setState(QStringLiteral("listening"));
        QVERIFY(!prompt->isVisible());
        // With motion it fades in.
        Fixture moving;
        moving.model.setMode(QStringLiteral("hold"));
        moving.model.setState(QStringLiteral("listening"));
        QVERIFY(moving.item("holdPrompt")->opacity() < 1.0);
        QTRY_COMPARE(moving.item("holdPrompt")->opacity(), 1.0);
    }

    void aQuestionAskedBackSaysThatAPressAnswersIt()
    {
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        f.views.follow(QSize(1920, 1080));
        f.model.setState(QStringLiteral("responding"));
        f.model.setTranscript(QStringLiteral("turn on the light"), true);
        f.model.setResponse(QStringLiteral("Which room?"));
        f.model.setAwaitingReply(true);
        f.model.setState(QStringLiteral("idle"));
        QVERIFY(f.views.main().isVisible());
        QQuickItem *prompt = f.item("holdPrompt");
        QQuickItem *response = f.item("response");
        QVERIFY(prompt->isVisible());
        QCOMPARE(prompt->property("text").toString(), QStringLiteral("Tap to answer \u00b7 Back to dismiss"));
        QVERIFY(response->isVisible());
        QVERIFY(!f.item("captions")->isVisible());
        // Above the question, not over it.
        QVERIFY(prompt->y() + prompt->height() <= response->y());
        f.model.setAwaitingReply(false);
        QVERIFY(!prompt->isVisible());
        QVERIFY(!f.views.main().isVisible());
    }

    void provisionalCaptionsAreItalic()
    {
        Fixture f;
        f.model.setState(QStringLiteral("listening"));
        f.model.setTranscript(QStringLiteral("turn on"), false);
        QQuickItem *text = f.item("captions");
        QVERIFY(text->property("font").value<QFont>().italic());
        QCOMPARE(text->opacity(), 0.6);
        f.model.setTranscript(QStringLiteral("turn on the lights"), true);
        QVERIFY(!text->property("font").value<QFont>().italic());
    }

    void scaledFor4k()
    {
        Fixture f;
        f.views.follow(QSize(3840, 2160));
        QCOMPARE(f.item("captions")->property("font").value<QFont>().pixelSize(), 88);
        QCOMPARE(f.item("responseText")->property("font").value<QFont>().pixelSize(), 80);
        QCOMPARE(f.views.dot().size(), QSize(96, 96));
    }

    void noMotionMeansNoAnimation()
    {
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        // Behaviours with no duration: every change lands at once.
        f.model.setState(QStringLiteral("listening"));
        f.model.setTranscript(QStringLiteral("turn on"), true);
        for (const char *name : {"glow", "glowFallback", "waveform", "captions"}) {
            QCOMPARE(f.item(name)->opacity(), 1.0);
        }
        // With motion they take their time.
        Fixture moving;
        moving.model.setState(QStringLiteral("listening"));
        QVERIFY(moving.item("glowFallback")->opacity() < 1.0);
        QTRY_COMPARE(moving.item("glowFallback")->opacity(), 1.0);
        QObject *drift = f.views.main().rootObject()->findChild<QObject *>(QStringLiteral("drift"));
        QVERIFY(drift);
        f.model.setState(QStringLiteral("processing"));
        QVERIFY(!drift->property("running").toBool());
    }

    void withoutTheShaderTheGradientIsUsed()
    {
        Fixture f(Appearance(), false);
        f.model.setState(QStringLiteral("responding"));
        QVERIFY(!f.item("glow")->isVisible());
        QVERIFY(f.item("glowFallback")->isVisible());
    }

    void errorTurnsTheGlowRed()
    {
        Fixture f;
        f.model.setState(QStringLiteral("error"));
        QCOMPARE(f.item("glow")->property("c0").value<QColor>(), QColor(QStringLiteral("#ff5a4f")));
        QCOMPARE(f.item("glowFallback")->property("outer").value<QColor>(), QColor(QStringLiteral("#ff5a4f")));
    }

    void dotWhileStreamingAndIdle()
    {
        Fixture f;
        f.views.follow(QSize(1920, 1080));
        QVERIFY(!f.views.dot().isVisible());
        f.model.setStreaming(true);
        QVERIFY(f.views.dot().isVisible());
        QVERIFY(!f.views.main().isVisible());
        f.model.setState(QStringLiteral("listening"));
        QVERIFY(!f.views.dot().isVisible());
        QVERIFY(f.views.main().isVisible());
    }

    void loadErrorsAreReported()
    {
        AssistModel model;
        AppearanceObject appearance{Appearance()};
        OverlayViews views(&model, &appearance, true, QStringLiteral("qrc:/nowhere/"));
        QString errors;
        QVERIFY(!views.load(&errors));
        QVERIFY(errors.contains(QLatin1String("Overlay.qml")));
        QVERIFY(errors.contains(QLatin1String("MicDot.qml")));
        // The program says so and exits 1.
        QCOMPARE(runOverlay(*qGuiApp, {QStringLiteral("x"), QStringLiteral("--self-test")}, QStringLiteral("qrc:/nowhere/")), 1);
        warnings.clear();
    }
};

QTEST_MAIN(TestViews)
#include "tst_views.moc"
