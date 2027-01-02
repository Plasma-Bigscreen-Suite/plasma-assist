#include "core/film.h"

#include <QRegion>
#include <QTest>

class TestFilm : public QObject
{
    Q_OBJECT

private Q_SLOTS:
    void info()
    {
        const auto film = FilmInfo::fromJson(QStringLiteral(
            R"({"width": 3840, "height": 2160, "scale": 2.25, "safe": [0, 0, 3840, 2160], "refresh_hz": 23.976, "max_update_hz": 24, "motion": "full", "format": "rgba8888-premultiplied-srgb"})"));
        QVERIFY(film);
        QCOMPARE(film->area, QRect(0, 0, 3840, 2160));
        QCOMPARE(film->logicalSize(), QSize(1707, 960)); // as the desktop calls it
        QCOMPARE(film->updateHz, 24);
        QCOMPARE(film->motion, QStringLiteral("full"));
    }

    void theSeenPart()
    {
        const QString json
            = QStringLiteral(R"({"width": 1920, "height": 1080, "scale": 1, "max_update_hz": 10, "format": "rgba8888-premultiplied-srgb", "safe": %1})");
        QCOMPARE(FilmInfo::fromJson(json.arg(QStringLiteral("[20, 10, 1880, 1060]")))->area, QRect(20, 10, 1880, 1060));
        QCOMPARE(FilmInfo::fromJson(json.arg(QStringLiteral("[20, 10, 4000, 4000]")))->area, QRect(20, 10, 1900, 1070));
        QCOMPARE(FilmInfo::fromJson(json.arg(QStringLiteral("null")))->area, QRect(0, 0, 1920, 1080));
    }

    void unusable_data()
    {
        QTest::addColumn<QString>("json");
        const QString json = QStringLiteral(R"({"width": %1, "height": 1080, "scale": %2, "max_update_hz": %3, "format": "%4"})");
        const QString format = QStringLiteral("rgba8888-premultiplied-srgb");
        QTest::newRow("no film") << QStringLiteral("{}");
        QTest::newRow("no JSON") << QStringLiteral("film");
        QTest::newRow("no width") << json.arg(0).arg(1).arg(24).arg(format);
        QTest::newRow("too wide") << json.arg(100000).arg(1).arg(24).arg(format);
        QTest::newRow("no scale") << json.arg(1920).arg(0).arg(24).arg(format);
        QTest::newRow("huge scale") << json.arg(1920).arg(50).arg(24).arg(format);
        QTest::newRow("no rate") << json.arg(1920).arg(1).arg(0).arg(format);
        QTest::newRow("another format") << json.arg(1920).arg(1).arg(24).arg(QStringLiteral("bgra"));
    }

    void unusable()
    {
        QFETCH(QString, json);
        QVERIFY(!FilmInfo::fromJson(json));
    }

    void motion()
    {
        const QString full = QStringLiteral("full"), reduced = QStringLiteral("reduced"), none = QStringLiteral("none");
        QCOMPARE(lesserMotion(full, full), full);
        QCOMPARE(lesserMotion(full, reduced), reduced);
        QCOMPARE(lesserMotion(none, reduced), none);
        QCOMPARE(lesserMotion(reduced, none), none);
        QCOMPARE(lesserMotion(reduced, QStringLiteral("frantic")), reduced);
    }

    void stripsAlongEveryEdge()
    {
        const QSize size(3840, 2160);
        const QList<QRect> strips = edgeStrips(size, 61);
        QCOMPARE(strips.size(), 4);
        QRegion all;
        qint64 pixels = 0;
        for (const QRect &strip : strips) {
            all += strip;
            pixels += qint64(strip.width()) * strip.height();
        }
        // The whole band, and no pixel of it twice.
        QCOMPARE(all, QRegion(QRect(QPoint(), size)) - QRegion(QRect(61, 61, 3840 - 122, 2160 - 122)));
        QCOMPARE(pixels, qint64(3840) * 2160 - qint64(3840 - 122) * (2160 - 122));
        QVERIFY(pixels < 1000000);
        // However thick or thin.
        QCOMPARE(edgeStrips(QSize(100, 50), 400).first().height(), 25);
        QCOMPARE(edgeStrips(QSize(100, 50), 0).first().height(), 1);
    }
};

QTEST_GUILESS_MAIN(TestFilm)
#include "tst_film.moc"
