// The overlay inside the picture of a film, against a fake org.bigscreen.ExclusiveDisplay on the
// test's session bus. Run with the software renderer, and with OpenGL at two scales (the scale is the
// window's own, QT_SCALE_FACTOR): what the player gets equals a grab of the real window.
#include "core/appearance.h"
#include "core/assistmodel.h"
#include "fakedisplay.h"
#include "service/app.h"
#include "service/displayclient.h"
#include "service/filmview.h"

#include <QElapsedTimer>
#include <QGuiApplication>
#include <QScreen>
#include <QTest>
#include <cmath>
#include <cstdio>

namespace
{
QStringList warnings;

void collect(QtMsgType type, const QMessageLogContext &, const QString &message)
{
    if (type == QtInfoMsg) {
        std::fprintf(stderr, "%s\n", qPrintable(message));
    } else if (type != QtDebugMsg && !message.contains(QLatin1String("is not a wayland window"))) {
        warnings.append(message);
    }
}

const QString Views = QStringLiteral("qrc:/plasma-assist/qml/");
const QString Submit = QStringLiteral("Submit");
const QString Update = QStringLiteral("Update");
const QString Panel = QStringLiteral("panel");
const QString Dot = QStringLiteral("dot");

Appearance still()
{
    Appearance look;
    look.motion = QStringLiteral("none");
    return look;
}

// The whole program but for its command line: the desktop's windows, and the film.
struct Program {
    AssistModel model;
    AppearanceObject appearance;
    OverlayViews views;
    DisplayClient display;
    Stage stage;

    explicit Program(const Appearance &look = still(), const QString &root = Views, QSize screen = QSize(1920, 1080))
        : appearance(look)
        , views(&model, &appearance, true)
        , display(QDBusConnection::sessionBus())
        , stage(&views, &display, &model, look, true, root)
    {
        QString errors;
        if (!views.load(&errors)) {
            qFatal("%s", qPrintable(errors));
        }
        views.follow(screen);
    }

    bool onDesktop() { return views.main().isVisible() || views.dot().isVisible(); }

    void listen()
    {
        model.setState(QStringLiteral("listening"));
        model.setLevel(0.6);
        model.setTranscript(QStringLiteral("what is the weather like"), false);
    }

    void answer()
    {
        model.setState(QStringLiteral("listening"));
        model.setTranscript(QStringLiteral("what is the weather"), true);
        model.setState(QStringLiteral("responding"));
        model.setResponse(QStringLiteral("It is 4 degrees and cloudy, with a light breeze from the west."));
    }
};

struct Difference {
    int largest = 0; // of a channel
    int pixels = 0; // that differ at all
    int clearly = 0; // by more than 2
    QRect where; // of those
};

Difference difference(const QImage &one, const QImage &other)
{
    Difference found;
    for (int y = 0; y < one.height(); ++y) {
        const uchar *a = one.constScanLine(y);
        const uchar *b = other.constScanLine(y);
        for (int x = 0; x < one.width(); ++x) {
            int here = 0;
            for (int c = 4 * x; c < 4 * x + 4; ++c) {
                here = std::max(here, std::abs(a[c] - b[c]));
            }
            found.largest = std::max(found.largest, here);
            found.pixels += here > 0;
            if (here > 2) {
                ++found.clearly;
                found.where |= QRect(x, y, 1, 1);
            }
        }
    }
    return found;
}
}

class TestFilmView : public QObject
{
    Q_OBJECT

    qreal m_scale = 1;

private Q_SLOTS:
    void initTestCase()
    {
        // The renderer the run is meant for, not one fallen back to.
        QQuickWindow window;
        QCOMPARE(QQuickWindow::sceneGraphBackend() == QLatin1String("software"), !qEnvironmentVariableIsSet("ASSIST_TEST_OPENGL"));
        window.resize(100, 100);
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        m_scale = window.devicePixelRatio();
        qInstallMessageHandler(collect);
    }

    void init() { warnings.clear(); }

    void cleanup() { QVERIFY2(warnings.isEmpty(), qPrintable(warnings.join(QLatin1Char('\n')))); }

    void withoutTheServiceEverythingIsOnTheDesktop()
    {
        Program program;
        program.answer();
        QVERIFY(program.views.main().isVisible());
        program.model.setState(QStringLiteral("idle"));
        QTRY_VERIFY(!program.onDesktop());
    }

    void sameLookAsTheWindow_data()
    {
        QTest::addColumn<QString>("scene");
        for (const char *scene : {"listening", "answering", "failed", "error", "awaiting", "long", "dot"}) {
            QTest::newRow(scene) << QString::fromLatin1(scene);
        }
    }

    void sameLookAsTheWindow()
    {
        QFETCH(QString, scene);
        // The window's own scale, and a size it leaves nothing to round of.
        const qreal scale = m_scale;
        const QSize pixels = scale == 1.0 ? QSize(1920, 1080) : (QSizeF(1600, 900) * scale).toSize();
        const QSize logical(qRound(pixels.width() / scale), qRound(pixels.height() / scale));
        FakeDisplay fake(pixels, scale);
        Program program(still(), Views, logical);
        if (scene == QLatin1String("listening")) {
            program.listen();
        } else if (scene == QLatin1String("dot")) {
            program.model.setStreaming(true);
        } else {
            program.answer();
        }
        if (scene == QLatin1String("failed")) {
            program.model.setPlayback(scene);
        } else if (scene == QLatin1String("error")) {
            program.model.setState(scene);
        } else if (scene == QLatin1String("awaiting")) {
            program.model.setAwaitingReply(true);
            program.model.setState(QStringLiteral("idle"));
        } else if (scene == QLatin1String("long")) {
            program.model.setResponse(QString(QStringLiteral("All of the lights are on now. ")).repeated(40));
            program.model.setExpandable(true);
        }
        QQuickView &window = scene == QLatin1String("dot") ? program.views.dot() : program.views.main();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        QTest::qWait(100);
        const QImage grabbed = window.grabWindow().convertToFormat(QImage::Format_RGBA8888_Premultiplied);
        QImage desktop(pixels, QImage::Format_RGBA8888_Premultiplied);
        desktop.fill(Qt::transparent);
        QPoint at;
        if (scene == QLatin1String("dot")) {
            const int margin = qRound(program.appearance.margin() * scale);
            at = QPoint(pixels.width() - margin - grabbed.width(), pixels.height() - margin - grabbed.height());
        }
        for (int y = 0; y < std::min(grabbed.height(), pixels.height()); ++y) {
            std::copy_n(grabbed.constScanLine(y), 4 * std::min(grabbed.width(), pixels.width()), desktop.scanLine(y + at.y()) + 4 * at.x());
        }

        fake.begin();
        const int images = scene == QLatin1String("dot") ? 1 : 5;
        QTRY_COMPARE(fake.images.size(), images);
        QVERIFY(!program.onDesktop());
        QTest::qWait(200);
        QCOMPARE(fake.images.size(), images);
        const QImage film = fake.composed(pixels);
        const Difference found = difference(desktop, film);
        qInfo("%s at %g, %s: largest difference %d/255, %d of %d pixels differ (%d by more than 2: %d,%d %dx%d; window %dx%d)", qPrintable(scene), scale,
              qPrintable(QQuickWindow::sceneGraphBackend().isEmpty() ? QStringLiteral("OpenGL") : QQuickWindow::sceneGraphBackend()), found.largest,
              found.pixels, pixels.width() * pixels.height(), found.clearly, found.where.x(), found.where.y(), found.where.width(), found.where.height(),
              grabbed.width(), grabbed.height());
        const QString directory = qEnvironmentVariable("ASSIST_SCREENSHOTS");
        if (!directory.isEmpty()) {
            desktop.save(QStringLiteral("%1/%2-%3-desktop.png").arg(directory, scene).arg(scale));
            film.save(QStringLiteral("%1/%2-%3-film.png").arg(directory, scene).arg(scale));
        }
        // A picture drawn into a texture is upside down there, so a pixel whose middle is exactly on an
        // edge may fall on the other side of it: one in a hundred thousand, no more.
        QVERIFY(found.clearly <= pixels.width() * pixels.height() / 100000);
        // Something is there to compare.
        const QImage picture = fake.images.value(images == 1 ? Dot : Panel).picture;
        QVERIFY(qAlpha(picture.pixel(picture.width() / 2, picture.height() / 2)) > 200);
        QVERIFY2(fake.faults.isEmpty(), qPrintable(fake.faults.join(QLatin1Char('\n'))));
    }

    void onlyWhatChangedIsSentAndNoFasterThanAllowed()
    {
        FakeDisplay fake(QSize(1920, 1080), 1.0, 10);
        fake.begin();
        Program program;
        QTRY_VERIFY(program.display.film());
        QTest::qWait(150);
        QVERIFY(fake.calls.isEmpty()); // nothing to see
        program.listen();
        QTRY_COMPARE(fake.images.size(), 5);
        QTest::qWait(300);
        // Nothing changes: nothing is sent.
        fake.calls.clear();
        QTest::qWait(400);
        QCOMPARE(fake.calls.size(), 0);
        // The level, more often than an image may change: bars and glow follow, at the film's pace.
        QElapsedTimer clock;
        clock.start();
        for (int i = 0; i < 100; ++i) {
            program.model.setLevel((i * 7 % 80) / 100.0); // louder, and the panel grows
            QTest::qWait(10);
        }
        const int updates = fake.count(Update, Panel);
        const qint64 most = clock.elapsed() / 100 + 2;
        QVERIFY2(updates >= most / 3 && updates <= most, qPrintable(QStringLiteral("%1 of %2").arg(updates).arg(most)));
        QCOMPARE(fake.count(Submit, Panel), 0);
        QTest::qWait(150);
        fake.calls.clear();
        // Words in the panel leave the glow alone.
        program.model.setTranscript(QStringLiteral("what is the weather"), false);
        QTRY_VERIFY(!fake.calls.isEmpty());
        QTest::qWait(150);
        for (const FakeDisplay::Call &call : std::as_const(fake.calls)) {
            QCOMPARE(call.id, Panel);
        }
        QVERIFY(fake.faults.isEmpty());
    }

    void thePanelSlidesInAndLeavesAndEverythingIsCleared()
    {
        FakeDisplay fake;
        fake.begin();
        Appearance look;
        look.intensity = 1;
        Program program(look);
        QTRY_VERIFY(program.display.film());
        program.answer();
        QTRY_COMPARE(fake.images.size(), 5);
        const int rest = 1920 - program.appearance.margin() - program.appearance.panelWidth() - 1;
        QTRY_COMPARE(fake.images.value(Panel).at.x(), rest);
        const auto sliding = [&fake, rest] {
            return std::count_if(fake.calls.cbegin(), fake.calls.cend(), [rest](const FakeDisplay::Call &call) {
                return call.id == Panel && call.place.x() > rest;
            });
        };
        QVERIFY(sliding() > 0);
        // The glow drifts on.
        const int updates = fake.count(Update, QStringLiteral("glow-0"));
        if (QQuickWindow::sceneGraphBackend() != QLatin1String("software")) { // it has no shaders
            QTRY_VERIFY(fake.count(Update, QStringLiteral("glow-0")) > updates);
        }
        fake.calls.clear();
        program.model.setState(QStringLiteral("idle"));
        QTRY_VERIFY(fake.images.isEmpty());
        QVERIFY(sliding() > 0); // on its way out
        QTest::qWait(150);
        QVERIFY(fake.images.isEmpty());
        // Shown again before it had gone: it stays.
        program.model.setState(QStringLiteral("wake"));
        QTRY_COMPARE(fake.images.size(), 5);
        program.model.setState(QStringLiteral("idle"));
        program.model.setState(QStringLiteral("wake"));
        QTest::qWait(program.appearance.exitDuration() + 100);
        QCOMPARE(fake.images.size(), 5);
        QVERIFY2(fake.faults.isEmpty(), qPrintable(fake.faults.join(QLatin1Char('\n'))));
    }

    void aFastFilmMovesLess()
    {
        FakeDisplay fake(QSize(1920, 1080), 1.0, 10, QStringLiteral("reduced"));
        fake.begin();
        Program program{Appearance()};
        QTRY_VERIFY(program.display.film());
        program.answer();
        QTRY_COMPARE(fake.images.size(), 5);
        // It fades in where it stays, and the glow does not drift.
        QCOMPARE(fake.images.value(Panel).at.x(), 1920 - program.appearance.margin() - program.appearance.panelWidth() - 1);
        QTest::qWait(500);
        fake.calls.clear();
        QTest::qWait(300);
        QCOMPARE(fake.calls.size(), 0);
    }

    void theDisplayComesBackDuringATurn()
    {
        FakeDisplay fake;
        Program program;
        program.answer();
        QVERIFY(program.views.main().isVisible());
        fake.starting();
        QTRY_VERIFY(!program.onDesktop());
        QVERIFY(fake.images.isEmpty());
        fake.begin();
        QTRY_COMPARE(fake.images.size(), 5);
        QVERIFY(!program.onDesktop());
        fake.end();
        QTRY_VERIFY(program.views.main().isVisible());
        QCOMPARE(program.views.main().rootObject()->findChild<QQuickItem *>(QStringLiteral("responseText"))->property("text").toString(),
                 program.model.response());
        QVERIFY(fake.images.isEmpty());
        // And between turns, the dot.
        program.model.setStreaming(true);
        program.model.setState(QStringLiteral("idle"));
        QTRY_VERIFY(program.views.dot().isVisible() && !program.views.main().isVisible());
        fake.begin();
        QTRY_COMPARE(fake.images.keys(), QStringList{Dot});
        QVERIFY(!program.onDesktop());
        program.model.setStreaming(false);
        QTRY_VERIFY(fake.images.isEmpty());
        fake.end();
        QTRY_VERIFY(!program.display.inUse());
        QVERIFY(!program.onDesktop());
    }

    // The panel is where it belongs at once, as the turn began long before.
    void aFilmThatBeginsDuringATurn()
    {
        FakeDisplay fake;
        Program program{Appearance()};
        program.answer();
        QTest::qWait(400);
        fake.begin();
        QTRY_COMPARE(fake.images.size(), 5);
        const QPoint first = fake.images.value(Panel).at;
        QCOMPARE(first.x(), 1920 - program.appearance.margin() - program.appearance.panelWidth() - 1);
        QTest::qWait(400);
        QCOMPARE(fake.images.value(Panel).at, first);
    }

    void theDesktopWaitsForItsScreen()
    {
        Program program;
        program.answer();
        program.views.leaveDesktop();
        program.views.returnToDesktop(QSize());
        QVERIFY(!program.onDesktop());
        program.views.returnToDesktop(QSize(1280, 720));
        QVERIFY(program.views.main().isVisible());
        QCOMPARE(program.views.main().size(), QSize(1280, 720));
        QCOMPARE(program.appearance.margin(), 36);
        // It is there already.
        program.views.returnToDesktop(QSize(1920, 1080));
        QCOMPARE(program.views.main().size(), QSize(1280, 720));
    }

    void anotherPictureIsLaidOutAfresh()
    {
        FakeDisplay fake;
        fake.begin();
        Program program;
        program.answer();
        QTRY_COMPARE(fake.images.size(), 5);
        fake.setInfo(FakeDisplay::info(QSize(1280, 720), 1.0, 24, QStringLiteral("full")));
        QTRY_COMPARE(fake.images.value(QStringLiteral("glow-0")).picture.width(), 1280);
        QTRY_COMPARE(fake.images.size(), 5);
    }

    void imagesAreRenewedAndSentAgainWhenTheyExpired()
    {
        FakeDisplay fake;
        fake.begin();
        Program program;
        program.answer();
        QTRY_COMPARE(fake.images.size(), 5);
        QTest::qWait(200);
        fake.calls.clear();
        QTRY_COMPARE_WITH_TIMEOUT(fake.count(QStringLiteral("Touch")), 5, DisplayClient::TimeToLiveMs / 2 + 1000);
        QCOMPARE(fake.calls.size(), 5);
        fake.drop(Panel, QStringLiteral("expired"));
        QTRY_VERIFY(fake.images.contains(Panel));
        // Gone unnoticed: the next renewal finds out.
        fake.images.remove(Panel);
        QTRY_VERIFY_WITH_TIMEOUT(fake.images.contains(Panel), DisplayClient::TimeToLiveMs / 2 + 1000);
        fake.drop(QStringLiteral("never-shown"), QStringLiteral("player"));
        QTest::qWait(100);
        QCOMPARE(fake.images.size(), 5);
    }

    void refusedImagesAreNotTriedAgainUntilTheNextTurn_data()
    {
        QTest::addColumn<QString>("how");
        QTest::newRow("error") << QStringLiteral("Limit");
        QTest::newRow("dropped") << QStringLiteral("dropped");
        QTest::newRow("no answer") << QStringLiteral("silent");
    }

    void refusedImagesAreNotTriedAgainUntilTheNextTurn()
    {
        QFETCH(QString, how);
        FakeDisplay fake;
        fake.begin();
        Program program;
        QTRY_VERIFY(program.display.film());
        if (how == QLatin1String("dropped")) {
            program.answer();
            QTRY_COMPARE(fake.images.size(), 5);
            fake.drop(Panel, QStringLiteral("player"));
        } else {
            fake.silent = how == QLatin1String("silent");
            fake.error = how;
            program.answer();
        }
        QTRY_VERIFY_WITH_TIMEOUT(!warnings.isEmpty(), 5000);
        QVERIFY(warnings.first().contains(QLatin1String("the film does not show the assistant")));
        fake.silent = false;
        fake.error.clear();
        QTest::qWait(150);
        program.model.setResponse(QStringLiteral("Something else"));
        QTest::qWait(150);
        QVERIFY(fake.images.isEmpty());
        QVERIFY(!program.onDesktop()); // it is not visible anyway
        program.model.setState(QStringLiteral("idle"));
        program.model.setState(QStringLiteral("listening"));
        QTRY_COMPARE(fake.images.size(), 5);
        QCOMPARE(warnings.size(), 1);
        warnings.clear();
    }

    void viewsThatCannotBeDrawnShowNothing()
    {
        FakeDisplay fake;
        fake.begin();
        Program program(still(), QStringLiteral("qrc:/nowhere/"));
        program.answer();
        QTRY_VERIFY(program.display.film());
        QTRY_VERIFY(!warnings.isEmpty());
        QVERIFY(warnings.first().contains(QLatin1String("no picture of Overlay.qml can be drawn")));
        QVERIFY(!program.onDesktop());
        fake.end();
        QTRY_VERIFY(program.views.main().isVisible());
        QVERIFY(fake.calls.isEmpty());
        warnings.clear();
    }
};

QTEST_MAIN(TestFilmView)
#include "tst_filmview.moc"
