// The views under the offscreen platform, driven through the model. Any QML warning fails.
#include "core/appearance.h"
#include "core/assistmodel.h"
#include "service/app.h"

#include <QGuiApplication>
#include <QPainter>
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

    // A turn answered: the question asked, the answer read.
    static void answered(AssistModel &model)
    {
        model.setState(QStringLiteral("listening"));
        model.setTranscript(QStringLiteral("what is the weather"), true);
        model.setState(QStringLiteral("responding"));
        model.setResponse(QStringLiteral("It is 4 degrees and cloudy."));
    }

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

        // Lay the panel out now (a Column places its children when it is polished).
        void layOut() { item("content")->ensurePolished(); }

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
        QVERIFY(f.item("panel")->isVisible());
        QVERIFY(f.item("waveform")->isVisible());
        QVERIFY(!f.item("captions")->isVisible());
        QVERIFY(!f.item("question")->isVisible());
        QVERIFY(!f.item("response")->isVisible());
        QVERIFY(f.item("glow")->isVisible() != f.item("glowFallback")->isVisible());
        // Live captions while the person speaks; the final transcript becomes the question.
        f.model.setTranscript(QStringLiteral("turn on"), false);
        QVERIFY(f.item("captions")->isVisible());
        QVERIFY(!f.item("question")->isVisible());
        f.model.setTranscript(QStringLiteral("turn on the lights"), true);
        QVERIFY(!f.item("captions")->isVisible());
        QVERIFY(f.item("question")->isVisible());
        f.model.setState(QStringLiteral("processing"));
        QVERIFY(!f.item("waveform")->isVisible());
        f.model.setResponse(QStringLiteral("Turned on the lights"));
        QVERIFY(f.item("response")->isVisible());
        QVERIFY(f.item("question")->isVisible());
        QCOMPARE(f.item("question")->property("text").toString(), QStringLiteral("turn on the lights"));
        QCOMPARE(f.item("responseText")->property("text").toString(), QStringLiteral("Turned on the lights"));
        QVERIFY(!f.item("playbackStatus")->isVisible());
        f.layOut();
        const qreal spoken = f.item("panel")->height();
        f.model.setPlayback(QStringLiteral("failed"));
        QVERIFY(f.item("playbackStatus")->isVisible());
        f.layOut();
        QVERIFY(f.item("panel")->height() > spoken);
        // The answer stays to be read.
        QCOMPARE(f.item("responseText")->property("text").toString(), QStringLiteral("Turned on the lights"));
        QVERIFY(!f.item("expandHint")->isVisible());
        f.model.setExpandable(true);
        QVERIFY(f.item("expandHint")->isVisible());
        f.model.setState(QStringLiteral("idle"));
        // The panel leaves first; then the surface goes.
        QVERIFY(f.views.main().isVisible());
        QTRY_VERIFY(!f.views.main().isVisible());
    }

    void thePanelSitsAtTheRightEdge_data()
    {
        QTest::addColumn<QSize>("screen");
        QTest::newRow("720p") << QSize(1280, 720);
        QTest::newRow("1080p") << QSize(1920, 1080);
    }

    void thePanelSitsAtTheRightEdge()
    {
        QFETCH(QSize, screen);
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        f.views.follow(screen);
        answered(f.model);
        f.layOut();
        QQuickItem *panel = f.item("panel");
        const int margin = f.appearance.margin();
        const QRectF box = panel->mapRectToScene(QRectF(0, 0, panel->width(), panel->height()));
        // Right-anchored inside the overscan-safe margin.
        QCOMPARE(qRound(box.right()), screen.width() - margin);
        QCOMPARE(qRound(box.bottom()), screen.height() - margin);
        QVERIFY(box.top() >= margin);
        // The centre third of the screen stays clear for an ordinary answer.
        QVERIFY(box.left() >= screen.width() * 2.0 / 3.0);
        // The question at the top, the answer beneath, both shown.
        QQuickItem *question = f.item("question");
        QQuickItem *answer = f.item("responseText");
        QVERIFY(question->isVisible() && answer->isVisible());
        const QRectF asked = question->mapRectToScene(QRectF(0, 0, question->width(), question->height()));
        const QRectF said = answer->mapRectToScene(QRectF(0, 0, answer->width(), answer->height()));
        QVERIFY(asked.bottom() <= said.top());
        QVERIFY(box.contains(asked) && box.contains(said));
        // Smaller and softer than the answer.
        QVERIFY(question->property("font").value<QFont>().pixelSize() < answer->property("font").value<QFont>().pixelSize());
        QVERIFY(question->property("color").value<QColor>().lightness() < answer->property("color").value<QColor>().lightness());
        // A long answer stays compact: six lines at most, elided.
        f.model.setResponse(QString(2000, QLatin1Char('x')).replace(QStringLiteral("xxxxxxx"), QStringLiteral("xxxxxx ")));
        QVERIFY(answer->property("truncated").toBool());
        f.layOut();
        const QRectF longBox = panel->mapRectToScene(QRectF(0, 0, panel->width(), panel->height()));
        QVERIFY(longBox.top() >= margin);
        QVERIFY(longBox.height() < screen.height() * 0.6);
    }

    void theQuestionSurvivesTheAnswerStreamingIn()
    {
        Fixture f;
        f.views.follow(QSize(1920, 1080));
        f.model.setState(QStringLiteral("listening"));
        f.model.setTranscript(QStringLiteral("what is the weather"), true);
        f.model.setState(QStringLiteral("responding"));
        QString streamed;
        for (const QString &piece : {QStringLiteral("It is "), QStringLiteral("4 degrees "), QStringLiteral("and cloudy.")}) {
            streamed += piece;
            f.model.setResponse(streamed);
            QCOMPARE(f.item("question")->property("text").toString(), QStringLiteral("what is the weather"));
            QCOMPARE(f.item("responseText")->property("text").toString(), streamed);
            QVERIFY(f.item("question")->isVisible());
        }
        // A new turn clears both.
        f.model.setState(QStringLiteral("wake"));
        QVERIFY(!f.item("question")->isVisible());
        QVERIFY(!f.item("response")->isVisible());
    }

    void thePanelSlidesInWithFullMotionAndFadesOtherwise()
    {
        Fixture moving;
        moving.views.follow(QSize(1920, 1080));
        QQuickItem *panel = moving.item("panel");
        const qreal rest = 1920 - moving.appearance.margin() - panel->width();
        // Off the screen, past its right edge, while nothing is shown.
        QTRY_COMPARE(panel->x(), 1920.0);
        moving.model.setState(QStringLiteral("listening"));
        QVERIFY(panel->x() > rest);
        QTRY_COMPARE(panel->x(), rest);
        // And leaves through the same edge.
        moving.model.setState(QStringLiteral("idle"));
        QTRY_COMPARE(panel->x(), 1920.0);

        Appearance reduced;
        reduced.motion = QStringLiteral("reduced");
        Fixture fading(reduced);
        fading.views.follow(QSize(1920, 1080));
        QQuickItem *still = fading.item("panel");
        const qreal at = 1920 - fading.appearance.margin() - still->width();
        QCOMPARE(still->x(), at);
        fading.model.setState(QStringLiteral("listening"));
        QCOMPARE(still->x(), at);
        QVERIFY(still->opacity() < 1.0);
        QTRY_COMPARE(still->opacity(), 1.0);
        fading.model.setState(QStringLiteral("idle"));
        QCOMPARE(still->x(), at);
        QTRY_COMPARE(still->opacity(), 0.0);
        QTRY_VERIFY(!fading.views.main().isVisible());
    }

    void anExchangeBroughtBackStaysAndAnOpenCardHidesIt()
    {
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        f.views.follow(QSize(1920, 1080));
        answered(f.model);
        f.model.setPresented(true);
        f.model.setExpanded(QStringLiteral("weather"));
        QTRY_VERIFY(!f.views.main().isVisible());
        f.model.setState(QStringLiteral("idle"));
        // Back closed the card: the same question and answer come back.
        f.model.setExpanded(QString());
        QVERIFY(f.views.main().isVisible());
        QCOMPARE(f.item("question")->property("text").toString(), QStringLiteral("what is the weather"));
        QCOMPARE(f.item("responseText")->property("text").toString(), QStringLiteral("It is 4 degrees and cloudy."));
        f.model.setPresented(false);
        QTRY_VERIFY(!f.views.main().isVisible());
    }

    void aPhonesTurnSaysWhereItCameFrom()
    {
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        f.views.follow(QSize(1920, 1080));
        QQuickItem *from = f.item("from");
        answered(f.model);
        f.layOut();
        const qreal without = f.item("panel")->height();
        QVERIFY(!from->isVisible());
        f.model.setState(QStringLiteral("idle"));

        // From the first frame, before anything is heard.
        f.model.setState(QStringLiteral("listening"));
        f.model.setOrigin(QStringLiteral("Pixel 8"));
        QVERIFY(from->isVisible());
        QCOMPARE(from->property("text").toString(), QStringLiteral("from Pixel 8"));
        answered(f.model);
        f.layOut();
        QVERIFY(f.item("panel")->height() > without);
        // The same words as the question in size and colour, between it and the answer.
        QQuickItem *question = f.item("question");
        QCOMPARE(from->property("font").value<QFont>().pixelSize(), question->property("font").value<QFont>().pixelSize());
        QCOMPARE(from->property("color").value<QColor>(), question->property("color").value<QColor>());
        QVERIFY(question->y() < from->y());
        QVERIFY(from->y() < f.item("response")->y());
        // The longest name stays on one line.
        f.model.setOrigin(QString(40, QLatin1Char('W')));
        QCOMPARE(from->property("lineCount").toInt(), 1);
        QVERIFY(from->property("truncated").toBool());

        // A turn at the television looks as it always did.
        f.model.setState(QStringLiteral("idle"));
        f.model.setOrigin(QString());
        answered(f.model);
        f.layOut();
        QVERIFY(!from->isVisible());
        QCOMPARE(f.item("panel")->height(), without);
    }

    void whatAPhoneSendsIsShownAsItIs()
    {
        Fixture f;
        f.views.follow(QSize(1920, 1080));
        const QString markup = QStringLiteral("<b>x</b><img src=\"http://127.0.0.1:9/x.png\">");
        f.model.setState(QStringLiteral("processing"));
        f.model.setOrigin(markup);
        f.model.setTranscript(markup, false);
        f.model.setTranscript(markup, true);
        f.model.setResponse(markup);
        // Text.PlainText: nothing is laid out as rich text and no picture is fetched.
        for (const char *name : {"captions", "from", "question", "responseText"}) {
            QCOMPARE(f.item(name)->property("textFormat").toInt(), int(Qt::PlainText));
        }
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
        QCOMPARE(prompt->property("text").toString(), QStringLiteral("Listening while you hold…"));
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
        QCOMPARE(prompt->property("text").toString(), QStringLiteral("Tap to answer · Back to dismiss"));
        QVERIFY(response->isVisible());
        QVERIFY(f.item("question")->isVisible());
        QVERIFY(!f.item("captions")->isVisible());
        // Under the question asked back, not over it.
        f.layOut();
        QVERIFY(response->y() + response->height() <= prompt->y());
        f.model.setAwaitingReply(false);
        QTRY_VERIFY(!f.views.main().isVisible());
    }

    // Offscreen pictures of the panel over a stand-in picture, at 720p and 1080p; saved to the
    // directory in ASSIST_SCREENSHOTS when it is set (docs/screenshots).
    void screenshots_data()
    {
        QTest::addColumn<QSize>("screen");
        QTest::addColumn<QString>("scene");
        for (const QSize &screen : {QSize(1280, 720), QSize(1920, 1080)}) {
            for (const char *scene : {"listening", "answering", "playback-failed"}) {
                QTest::addRow("%s-%dp", scene, screen.height()) << screen << QString::fromLatin1(scene);
            }
        }
    }

    void screenshots()
    {
        QFETCH(QSize, screen);
        QFETCH(QString, scene);
        Appearance still;
        still.motion = QStringLiteral("none");
        Fixture f(still);
        f.views.follow(screen);
        if (scene == QLatin1String("listening")) {
            f.model.setState(QStringLiteral("listening"));
            f.model.setLevel(0.6);
            f.model.setTranscript(QStringLiteral("what is the weather like"), false);
        } else {
            answered(f.model);
            if (scene == QLatin1String("playback-failed")) {
                f.model.setPlayback(QStringLiteral("failed"));
            } else {
                f.model.setExpandable(true);
            }
        }
        QVERIFY(f.views.main().isVisible());
        f.layOut();
        const QImage shot = f.views.main().grabWindow();
        QCOMPARE(shot.size(), screen);
        // The centre third is clear: nothing drawn there, the application shows through.
        const QRect centre(screen.width() / 3, screen.height() / 4, screen.width() / 3, screen.height() / 2);
        for (int y = centre.top(); y < centre.bottom(); y += 7) {
            for (int x = centre.left(); x < centre.right(); x += 7) {
                QCOMPARE(qAlpha(shot.pixel(x, y)), 0);
            }
        }
        // The panel is drawn at the right edge.
        QQuickItem *panel = f.item("panel");
        const QPointF inside = panel->mapToScene(QPointF(panel->width() / 2, 6));
        QVERIFY(qAlpha(shot.pixel(inside.toPoint())) > 200);
        const QString directory = qEnvironmentVariable("ASSIST_SCREENSHOTS");
        if (!directory.isEmpty()) {
            // Over a stand-in for the programme underneath, as on the television.
            QImage picture(screen, QImage::Format_ARGB32_Premultiplied);
            QPainter painter(&picture);
            QLinearGradient sky(0, 0, screen.width(), screen.height());
            sky.setColorAt(0, QColor(0x2b, 0x4d, 0x6e));
            sky.setColorAt(0.6, QColor(0x6f, 0x8f, 0x8a));
            sky.setColorAt(1, QColor(0xd9, 0xc6, 0x94));
            painter.fillRect(picture.rect(), sky);
            painter.drawImage(0, 0, shot);
            painter.end();
            QVERIFY(picture.save(QStringLiteral("%1/%2-%3p.png").arg(directory, scene).arg(screen.height())));
        }
    }

    void provisionalCaptionsAreItalic()
    {
        Fixture f;
        f.model.setState(QStringLiteral("listening"));
        f.model.setTranscript(QStringLiteral("turn on"), false);
        QQuickItem *text = f.item("captions");
        QVERIFY(text->property("font").value<QFont>().italic());
        QCOMPARE(text->opacity(), 0.75);
        f.model.setTranscript(QStringLiteral("turn on the lights"), true);
        QVERIFY(!text->property("font").value<QFont>().italic());
    }

    void scaledFor4k()
    {
        Fixture f;
        f.views.follow(QSize(3840, 2160));
        QCOMPARE(f.item("captions")->property("font").value<QFont>().pixelSize(), 60);
        QCOMPARE(f.item("question")->property("font").value<QFont>().pixelSize(), 60);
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
        for (const char *name : {"glow", "glowFallback", "waveform", "captions", "panel"}) {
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
        // Shown again before it had gone: it stays.
        f.model.setState(QStringLiteral("idle"));
        f.model.setState(QStringLiteral("wake"));
        QTest::qWait(f.appearance.exitDuration() + 50);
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
