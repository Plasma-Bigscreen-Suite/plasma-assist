#include "core/appearance.h"

#include <QSignalSpy>
#include <QTest>

class TestAppearance : public QObject
{
    Q_OBJECT

    static Appearance parse(const QStringList &arguments)
    {
        QString error;
        const auto appearance = Appearance::fromArguments(arguments, &error);
        if (!appearance) {
            qFatal("unexpected error: %s", qPrintable(error));
        }
        return *appearance;
    }

    static QString refusal(const QStringList &arguments)
    {
        QString error;
        const auto appearance = Appearance::fromArguments(arguments, &error);
        return appearance ? QString() : error;
    }

private Q_SLOTS:
    void defaultsWithoutArguments()
    {
        const Appearance appearance = parse({QStringLiteral("plasma-assist-overlay"), QStringLiteral("--demo")});
        QCOMPARE(appearance.colors.size(), 4);
        QCOMPARE(appearance.colors.first(), QColor(QStringLiteral("#3d7bff")));
        QCOMPARE(appearance.intensity, 0.8);
        QCOMPARE(appearance.textScale, 1.0);
        QCOMPARE(appearance.overscan, 0.05);
        QCOMPARE(appearance.motion, QStringLiteral("full"));
        QVERIFY(appearance.looping());
    }

    void everyOption()
    {
        const Appearance appearance = parse({
            QStringLiteral("--colors"),
            QStringLiteral("#102030,#405060,#708090"),
            QStringLiteral("--intensity=0.5"),
            QStringLiteral("--text-scale"),
            QStringLiteral("1.5"),
            QStringLiteral("--overscan"),
            QStringLiteral("0.1"),
            QStringLiteral("--motion"),
            QStringLiteral("reduced"),
        });
        QCOMPARE(appearance.colors, (QList<QColor>{QColor(0x10, 0x20, 0x30), QColor(0x40, 0x50, 0x60), QColor(0x70, 0x80, 0x90)}));
        QCOMPARE(appearance.intensity, 0.5);
        QCOMPARE(appearance.textScale, 1.5);
        QCOMPARE(appearance.overscan, 0.1);
        QVERIFY(!appearance.looping());
    }

    void clamps()
    {
        const Appearance high = parse({QStringLiteral("--intensity=9"), QStringLiteral("--text-scale=9"), QStringLiteral("--overscan=9")});
        QCOMPARE(high.intensity, 1.0);
        QCOMPARE(high.textScale, 2.0);
        QCOMPARE(high.overscan, 0.15);
        const Appearance low = parse({QStringLiteral("--intensity=-1"), QStringLiteral("--text-scale=0"), QStringLiteral("--overscan=-1")});
        QCOMPARE(low.intensity, 0.0);
        QCOMPARE(low.textScale, 0.5);
        QCOMPARE(low.overscan, 0.0);
    }

    void refusals_data()
    {
        QTest::addColumn<QStringList>("arguments");
        QTest::addColumn<QString>("message");
        QTest::newRow("one colour") << QStringList{QStringLiteral("--colors"), QStringLiteral("red")} << "2 to 6";
        QTest::newRow("seven colours") << QStringList{QStringLiteral("--colors=#000000,#000000,#000000,#000000,#000000,#000000,#000000")} << "2 to 6";
        QTest::newRow("a name") << QStringList{QStringLiteral("--colors=red,#000000")} << "not a colour";
        QTest::newRow("not a number") << QStringList{QStringLiteral("--intensity=loud")} << "number";
        QTest::newRow("infinite") << QStringList{QStringLiteral("--text-scale=inf")} << "number";
        QTest::newRow("motion") << QStringList{QStringLiteral("--motion=wild")} << "full, reduced or none";
        QTest::newRow("no value") << QStringList{QStringLiteral("--overscan")} << "missing";
    }

    void refusals()
    {
        QFETCH(QStringList, arguments);
        QFETCH(QString, message);
        QVERIFY2(refusal(arguments).contains(message), qPrintable(refusal(arguments)));
    }

    void sizes()
    {
        const Appearance appearance;
        QCOMPARE(Appearance::scaleFor(QSize(3840, 2160)), 2.0);
        QCOMPARE(Appearance::scaleFor(QSize(1920, 1080)), 1.0);
        QCOMPARE(appearance.marginFor(QSize(1920, 1080)), 54);
        QCOMPARE(appearance.marginFor(QSize(3840, 2160)), 108);
    }

    void thePanelLeavesTheCentreThirdClear_data()
    {
        QTest::addColumn<QSize>("screen");
        QTest::addColumn<qreal>("overscan");
        QTest::addColumn<int>("width");
        QTest::newRow("1080p") << QSize(1920, 1080) << 0.05 << 576;
        QTest::newRow("720p") << QSize(1280, 720) << 0.05 << 384;
        QTest::newRow("4k") << QSize(3840, 2160) << 0.05 << 1152;
        // A wide overscan margin makes the panel narrower, not the centre smaller.
        QTest::newRow("1080p, widest margin") << QSize(1920, 1080) << 0.15 << 478;
        QTest::newRow("720p, widest margin") << QSize(1280, 720) << 0.15 << 318;
    }

    void thePanelLeavesTheCentreThirdClear()
    {
        QFETCH(QSize, screen);
        QFETCH(qreal, overscan);
        QFETCH(int, width);
        Appearance appearance;
        appearance.overscan = overscan;
        QCOMPARE(appearance.panelWidthFor(screen), width);
        const int left = screen.width() - appearance.marginFor(screen) - width;
        QVERIFY(left >= screen.width() * 2 / 3);
    }

    void durations()
    {
        Appearance appearance;
        QCOMPARE(appearance.durationFor(220), 220);
        appearance.motion = QStringLiteral("reduced");
        QCOMPARE(appearance.durationFor(220), 110);
        appearance.motion = QStringLiteral("none");
        QCOMPARE(appearance.durationFor(220), 0);
    }

    void thePanelSlidesOnlyWithFullMotion()
    {
        Appearance appearance;
        QVERIFY(appearance.slides());
        AppearanceObject full(appearance);
        QCOMPARE(full.slide(), 320);
        QCOMPARE(full.exitDuration(), 320);
        appearance.motion = QStringLiteral("reduced");
        AppearanceObject reduced(appearance);
        QVERIFY(!reduced.slides());
        QCOMPARE(reduced.slide(), 0);
        // It fades instead, briefly.
        QCOMPARE(reduced.exitDuration(), 110);
        appearance.motion = QStringLiteral("none");
        QCOMPARE(AppearanceObject(appearance).exitDuration(), 0);
    }

    void objectForTheViews()
    {
        Appearance appearance;
        appearance.colors = {QColor(Qt::red), QColor(Qt::blue)};
        appearance.textScale = 1.0;
        appearance.motion = QStringLiteral("reduced");
        AppearanceObject object(appearance);
        QCOMPARE(object.colors(), (QVariantList{QColor(Qt::red), QColor(Qt::blue), QColor(Qt::red), QColor(Qt::blue)}));
        QCOMPARE(object.intensity(), 0.8);
        QVERIFY(!object.looping());
        QCOMPARE(object.fade(), 110);
        QCOMPARE(object.duration(1000), 500);
        QCOMPARE(object.scale(), 1.0);
        QCOMPARE(object.margin(), 54);
        QSignalSpy spy(&object, &AppearanceObject::screenChanged);
        object.setScreen(QSize(3840, 2160));
        object.setScreen(QSize(3840, 2160));
        object.setScreen(QSize());
        QCOMPARE(spy.count(), 1);
        QCOMPARE(object.scale(), 2.0);
        QCOMPARE(object.captionPixelSize(), 88.0);
        QCOMPARE(object.responsePixelSize(), 80.0);
        QCOMPARE(object.questionPixelSize(), 60.0);
        QCOMPARE(object.panelWidth(), 1152);
        QCOMPARE(object.glowThickness(), 0.035 * 2160 * 0.8);
    }
};

QTEST_GUILESS_MAIN(TestAppearance)
#include "tst_appearance.moc"
