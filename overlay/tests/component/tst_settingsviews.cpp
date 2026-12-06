// The settings window under the offscreen platform, driven by key events only, as the remote sends
// them: every section, row and item gets the focus, every setting changes, and nothing but the
// keys is needed. Any QML warning fails. Also the look, the icons and the program's options.
#include "core/settingsmodel.h"
#include "settings/look.h"
#include "settings/settingsapp.h"

#include <QDir>
#include <QGuiApplication>
#include <QIcon>
#include <QImage>
#include <QJsonDocument>
#include <QPainter>
#include <QQuickItem>
#include <QQuickView>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>

namespace
{
using namespace Qt::StringLiterals;

QStringList warnings;

void collect(QtMsgType type, const QMessageLogContext &, const QString &message)
{
    if (type != QtDebugMsg && type != QtInfoMsg) {
        warnings.append(message);
    }
}

QQuickItem *find(QQuickItem *item, const QString &name)
{
    if (item->objectName() == name) {
        return item;
    }
    for (QQuickItem *child : item->childItems()) {
        if (QQuickItem *found = find(child, name)) {
            return found;
        }
    }
    return nullptr;
}

QJsonObject ok(const QJsonObject &result)
{
    return {{u"ok"_s, true}, {u"result"_s, result}};
}
}

class TestSettingsViews : public QObject
{
    Q_OBJECT

    struct Fixture {
        SettingsModel model;
        Look look;
        QQuickView view;
        QStringList sent;

        Fixture()
        {
            QObject::connect(&model, &SettingsModel::request, &model, [this](const QString &method, const QVariantList &arguments) {
                QStringList texts;
                for (const QVariant &each : arguments) {
                    texts.append(each.toString());
                }
                sent.append(method + u" "_s + texts.join(u" "_s));
            });
            model.setSendDelay(0);
            QString errors;
            if (!loadSettingsView(view, &model, &look, u"qrc:/plasma-assist/qml/"_s, &errors)) {
                qFatal("%s", qPrintable(errors));
            }
            model.replied(u"Pipelines"_s,
                          ok({{u"pipelines"_s, QJsonArray{QJsonObject{{u"id"_s, u"p1"_s}, {u"name"_s, u"Home"_s}}}}, {u"preferred"_s, u"p1"_s}}));
            model.replied(u"Microphones"_s, ok({{u"microphones"_s, QJsonArray{QJsonObject{{u"name"_s, u"usb"_s}, {u"description"_s, u"USB"_s}}}}}));
            model.setServiceRunning(true);
            model.replied(u"GetSettings"_s, demoSettings());
            sent.clear();
        }

        bool show()
        {
            view.resize(1920, 1080);
            view.show();
            view.requestActivate();
            return QTest::qWaitForWindowActive(&view);
        }

        QQuickItem *item(const QString &name) { return find(view.rootObject(), name); }

        bool focused(const QString &name)
        {
            QQuickItem *found = item(name);
            return found && found->property("focused").toBool();
        }

        void click(int key) { QTest::keyClick(&view, Qt::Key(key)); }

        // Sent since the last look, and forgotten.
        QStringList take()
        {
            QStringList list = sent;
            sent.clear();
            return list;
        }
    };

    // The focused delegate of a list lies wholly inside the list: scrolling followed the focus.
    static bool inView(QQuickItem *delegate, QQuickItem *list)
    {
        const QRectF box = delegate->mapRectToItem(list, QRectF(0, 0, delegate->width(), delegate->height()));
        // The focused one is 3 % larger.
        return box.top() >= -3 && box.bottom() <= list->height() + 3;
    }

    // Every item of the open sub-page gets the focus, top to bottom; the focus ends on the last.
    static void walkItems(Fixture &f)
    {
        while (f.model.item() > 0) {
            f.click(Qt::Key_Up);
        }
        const int count = int(f.model.items().size());
        QVERIFY(count >= 2);
        for (int i = 0; i < count; ++i) {
            const QString name = u"item%1"_s.arg(i);
            QTRY_VERIFY2(f.focused(name), qPrintable(name));
            QTRY_VERIFY2(inView(f.item(name), f.item(u"settingsItems"_s)), qPrintable(name));
            f.click(Qt::Key_Down);
        }
        QCOMPARE(f.model.item(), count - 1);
    }

    // Changes the focused row with keys only; what the model sent for it.
    static void change(Fixture &f, const QString &kind, const QString &row, QStringList *sent)
    {
        f.take();
        QQuickItem *entry = f.item(u"settingsEntry"_s);
        if (kind == QLatin1String("switch")) {
            f.click(Qt::Key_Return);
            f.click(Qt::Key_Return);
        } else if (kind == QLatin1String("number") || kind == QLatin1String("choice")) {
            f.click(Qt::Key_Right);
            QTRY_VERIFY_WITH_TIMEOUT(!f.sent.isEmpty(), 2000);
            f.click(Qt::Key_Left);
            // All values: each gets the focus; the one above the last is chosen.
            f.click(Qt::Key_Return);
            QCOMPARE(f.model.page(), u"choices"_s);
            walkItems(f);
            f.click(Qt::Key_Up);
            f.click(Qt::Key_Return);
        } else if (kind == QLatin1String("text") || kind == QLatin1String("secret")) {
            f.click(Qt::Key_Return);
            QTRY_VERIFY(entry->hasActiveFocus());
            QCOMPARE(entry->property("echoMode").toInt(), kind == QLatin1String("secret") ? 2 : 0);
            entry->setProperty("text", QString());
            for (const char letter : QByteArray("https://ha.testx")) {
                QTest::keyClick(&f.view, letter);
            }
            // Backspace is the text field's, not Back.
            f.click(Qt::Key_Backspace);
            QCOMPARE(f.model.page(), u"entry"_s);
            QCOMPARE(entry->property("text").toString(), u"https://ha.test"_s);
            f.click(Qt::Key_Return);
            QCOMPARE(f.model.page(), u"rows"_s);
        } else if (kind == QLatin1String("hold")) {
            QTest::keyPress(&f.view, Qt::Key_Return);
            QVERIFY(f.model.testing());
            f.model.setLevel(0.5);
            QTRY_VERIFY(find(f.item(row), u"meter"_s)->isVisible());
            QTest::keyRelease(&f.view, Qt::Key_Return);
            QVERIFY(!f.model.testing());
        } else if (kind == QLatin1String("danger")) {
            f.click(Qt::Key_Return);
            QCOMPARE(f.model.page(), u"confirm"_s);
            QTRY_VERIFY(f.focused(u"item0"_s));
            f.click(Qt::Key_Down);
            QTRY_VERIFY(f.focused(u"item1"_s));
            f.click(Qt::Key_Return);
        } else if (kind == QLatin1String("info")) {
            // Only shown: OK does nothing.
            f.click(Qt::Key_Return);
            QCOMPARE(f.model.page(), u"rows"_s);
            QVERIFY(f.take().isEmpty());
            return;
        } else {
            f.click(Qt::Key_Return);
        }
        QTRY_VERIFY_WITH_TIMEOUT(!f.sent.isEmpty(), 2000);
        *sent = f.take();
    }

private Q_SLOTS:
    void initTestCase() { qInstallMessageHandler(collect); }

    void init() { warnings.clear(); }

    void cleanup() { QVERIFY2(warnings.isEmpty(), qPrintable(warnings.join(QLatin1Char('\n')))); }

    void nothingIsCutOffAtAnyEdgeMargin_data()
    {
        QTest::addColumn<double>("overscan");
        QTest::newRow("no margin") << 0.0;
        QTest::newRow("default") << 0.05;
        QTest::newRow("largest margin") << 0.15;
    }

    // On every page, from no edge margin to the largest: no text is cut short (the hint bar and
    // the message line may be), the focused item (outline and larger size) is whole inside its
    // list, and the sections stay clear of the message line.
    void nothingIsCutOffAtAnyEdgeMargin()
    {
        QFETCH(double, overscan);
        Fixture f;
        QJsonObject reply = demoSettings();
        QJsonObject result = reply[u"result"_s].toObject();
        QJsonObject settings = result[u"settings"_s].toObject();
        settings[u"overscan"_s] = overscan;
        settings[u"motion"_s] = u"none"_s;
        result[u"settings"_s] = settings;
        reply[u"result"_s] = result;
        f.model.replied(u"GetSettings"_s, reply);
        QVERIFY(f.show());
        QQuickItem *root = f.view.rootObject();
        QQuickItem *sections = f.item(u"settingsSections"_s);
        QQuickItem *rows = f.item(u"settingsRows"_s);
        QQuickItem *items = f.item(u"settingsItems"_s);
        QQuickItem *message = f.item(u"settingsMessage"_s);
        QQuickItem *hint = f.item(u"settingsHint"_s);
        int checks = 0;
        const auto check = [&](const QString &where) {
            QTest::qWait(30);
            ++checks;
            const QList<QQuickItem *> all = root->findChildren<QQuickItem *>();
            for (QQuickItem *item : all) {
                if (!item->inherits("QQuickText") || !item->isVisible() || item == message || item->parentItem() == hint) {
                    continue;
                }
                QVERIFY2(!item->property("truncated").toBool(), qPrintable(where + u": "_s + item->property("text").toString()));
            }
            QVERIFY2(sections->mapRectToItem(root, QRectF(0, 0, sections->width(), sections->height())).bottom() <= message->y(), qPrintable(where));
            for (QQuickItem *list : {sections, rows, items}) {
                auto *current = list->property("currentItem").value<QQuickItem *>();
                if (!list->isVisible() || !current || !current->property("focused").toBool()) {
                    continue;
                }
                const QRectF shown = current->mapRectToItem(list, QRectF(0, 0, current->width(), current->height()));
                QVERIFY2(shown.left() >= -0.5 && shown.top() >= -0.5 && shown.right() <= list->width() + 0.5 && shown.bottom() <= list->height() + 0.5,
                         qPrintable(u"%1: focused item %2,%3 %4x%5 outside its list %6x%7"_s.arg(where)
                                        .arg(shown.x())
                                        .arg(shown.y())
                                        .arg(shown.width())
                                        .arg(shown.height())
                                        .arg(list->width())
                                        .arg(list->height())));
            }
        };
        for (int section = 0; section < f.model.sections().size(); ++section) {
            check(u"section %1"_s.arg(section));
            f.click(Qt::Key_Right);
            for (int row = 0; row < f.model.rows().size(); ++row) {
                const QVariantMap spec = f.model.rows().at(row).toMap();
                const QString key = spec.value(u"key"_s).toString();
                const QString kind = spec.value(u"kind"_s).toString();
                check(key);
                // Every page a row opens, and its items (the first ones and the last).
                if (kind == QLatin1String("stepper") || kind == QLatin1String("choice") || kind == QLatin1String("danger")) {
                    f.click(Qt::Key_Return);
                    const int count = int(f.model.items().size());
                    while (f.model.item() > 0) {
                        f.click(Qt::Key_Up);
                    }
                    for (int item = 0; item < count; ++item) {
                        if (item < 6 || item == count - 1) {
                            check(u"%1 item %2"_s.arg(key).arg(item));
                        }
                        f.click(Qt::Key_Down);
                    }
                    f.click(Qt::Key_Escape);
                } else if (kind == QLatin1String("text") || kind == QLatin1String("secret")) {
                    f.click(Qt::Key_Return);
                    QTRY_COMPARE(f.model.page(), u"entry"_s);
                    check(key + u" entry"_s);
                    f.click(Qt::Key_Escape);
                }
                QCOMPARE(f.model.page(), u"rows"_s);
                f.click(Qt::Key_Down);
            }
            f.click(Qt::Key_Escape);
            f.click(Qt::Key_Down);
        }
        QVERIFY(checks > 80);
        f.take();
    }

    void everyItemGetsTheFocusAndEverySettingChangesByKeysAlone()
    {
        Fixture f;
        QVERIFY(f.show());
        QSignalSpy closing(&f.model, &SettingsModel::closeRequested);
        // Opened: the first section has the focus.
        QVERIFY(f.focused(u"section0"_s));
        const QList<QVariantMap> layout = SettingsModel::layout();
        QStringList changed;
        for (int section = 0; section < f.model.sections().size(); ++section) {
            QTRY_VERIFY2(f.focused(u"section%1"_s.arg(section)), qPrintable(u"section %1"_s.arg(section)));
            f.click(Qt::Key_Right);
            QCOMPARE(f.model.page(), u"rows"_s);
            QVERIFY(!f.focused(u"section%1"_s.arg(section)));
            int row = 0;
            for (const QVariantMap &spec : layout) {
                if (spec.value(u"section"_s).toInt() != section) {
                    continue;
                }
                const QString name = u"row%1"_s.arg(row);
                const QString key = spec.value(u"key"_s).toString();
                QTRY_VERIFY2(f.focused(name), qPrintable(key));
                QTRY_VERIFY2(inView(f.item(name), f.item(u"settingsRows"_s)), qPrintable(key));
                QStringList sent;
                change(f, spec.value(u"kind"_s).toString(), name, &sent);
                if (QTest::currentTestFailed()) {
                    QFAIL(qPrintable(key));
                }
                QVERIFY2(!sent.isEmpty() || spec.value(u"kind"_s) == u"info"_s, qPrintable(key));
                // Back on the row it was on.
                QTRY_VERIFY2(f.focused(name), qPrintable(key + u" after the change"_s));
                changed.append(key);
                f.click(Qt::Key_Down);
                ++row;
            }
            f.click(Qt::Key_Escape);
            QCOMPARE(f.model.page(), u"sections"_s);
            f.click(Qt::Key_Down);
        }
        QCOMPARE(changed.size(), layout.size());
        f.click(Qt::Key_Escape);
        QCOMPARE(closing.count(), 1);
    }

    void backLeavesAListWithoutApplyingAndTheFocusReturns()
    {
        Fixture f;
        QVERIFY(f.show());
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Return);
        f.click(Qt::Key_Down);
        QTRY_VERIFY(f.focused(u"row1"_s));
        f.click(Qt::Key_Return);
        QVERIFY(f.item(u"settingsItems"_s)->isVisible());
        QVERIFY(!f.item(u"settingsRows"_s)->isVisible());
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Escape);
        QVERIFY(f.take().isEmpty());
        QTRY_VERIFY(f.focused(u"row1"_s));
        // The text entry too.
        f.click(Qt::Key_Escape);
        f.click(Qt::Key_Up);
        f.click(Qt::Key_Return);
        f.click(Qt::Key_Return);
        QCOMPARE(f.model.page(), u"entry"_s);
        QQuickItem *entry = f.item(u"settingsEntry"_s);
        QTRY_VERIFY(entry->hasActiveFocus());
        QCOMPARE(entry->property("text").toString(), u"https://homeassistant.local:8123"_s);
        f.click(Qt::Key_Escape);
        QCOMPARE(f.model.page(), u"rows"_s);
        QTRY_VERIFY(!entry->hasActiveFocus());
        QVERIFY(f.take().isEmpty());
        QTRY_VERIFY(f.focused(u"row0"_s));
        // Keys go to the window again.
        f.click(Qt::Key_Down);
        QTRY_VERIFY(f.focused(u"row1"_s));
    }

    void thePreviewFollowsTheLook()
    {
        Fixture f;
        QVERIFY(f.show());
        QVERIFY(!f.item(u"settingsPreview"_s)->isVisible());
        for (int i = 0; i < 4; ++i) {
            f.click(Qt::Key_Down);
        }
        QVERIFY(f.item(u"settingsPreview"_s)->isVisible());
        f.click(Qt::Key_Right);
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Right); // text size up: the window and the preview follow
        QCOMPARE(f.model.textScale(), 1.05);
        QTRY_VERIFY(f.sent.contains(u"Configure {\"text_scale\":1.05}"_s));
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Right);
        f.click(Qt::Key_Right); // motion: none
        QCOMPARE(f.model.motionMs(), 0);
        QTRY_COMPARE(f.item(u"row3"_s)->scale(), 1.03);
    }

    void screenshotsOfEveryPage()
    {
        Fixture f;
        QTemporaryDir directory;
        const QStringList written = screenshots(f.view, f.model, directory.path() + u"/shots"_s);
        QCOMPARE(written.size(), 14);
        for (const QString &file : written) {
            const QImage image(file);
            QCOMPARE(image.size(), QSize(1920, 1080));
        }
        // A folder that cannot be written to: nothing, and the caller says so.
        Fixture again;
        QFile blocker(directory.path() + u"/file"_s);
        QVERIFY(blocker.open(QIODevice::WriteOnly));
        blocker.close();
        QVERIFY(screenshots(again.view, again.model, blocker.fileName()).isEmpty());
    }

    void theProgramsOptions()
    {
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"--version"_s}), 0);
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"--self-test"_s}), 0);
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"--fly"_s}), 2);
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"window"_s}), 2);
        QTemporaryDir directory;
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"--screenshot"_s, directory.path()}), 0);
        QCOMPARE(QDir(directory.path()).entryList(QDir::Files).size(), 14);
        QFile blocker(directory.path() + u"/file"_s);
        QVERIFY(blocker.open(QIODevice::WriteOnly));
        blocker.close();
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"--screenshot"_s, blocker.fileName()}), 1);
    }

    void loadErrorsAreReported()
    {
        QCOMPARE(runSettings(*qGuiApp, {u"x"_s, u"--self-test"_s}, u"qrc:/nowhere/"_s), 1);
        warnings.clear();
    }

    void theAccentKeepsItsContrast()
    {
        QCOMPARE(Look::contrast(Qt::white, Qt::black), 21.0);
        QCOMPARE(Look::contrast(Qt::black, Qt::white), 21.0);
        const QColor breeze(0x3d, 0xae, 0xe9);
        QCOMPARE(Look::accentFor(QColor()), breeze);
        QCOMPARE(Look::accentFor(QColor(0x20, 0x20, 0x30)), breeze);
        QCOMPARE(Look::accentFor(QColor(0xff, 0x8a, 0x3d)), QColor(0xff, 0x8a, 0x3d));
        Look look;
        QVERIFY(look.accent().isValid());
        QVERIFY(!look.font().isEmpty());
    }

    void iconsFromTheThemeOrARing()
    {
        // No theme: Plasma's own is asked for.
        QIcon::setThemeName(QString());
        IconProvider first;
        QCOMPARE(QIcon::themeName(), u"breeze-dark"_s);

        // A theme with one icon in it.
        QTemporaryDir themes;
        QDir(themes.path()).mkpath(u"test/64x64/apps"_s);
        QFile index(themes.path() + u"/test/index.theme"_s);
        QVERIFY(index.open(QIODevice::WriteOnly));
        index.write("[Icon Theme]\nName=test\nDirectories=64x64/apps\n\n[64x64/apps]\nSize=64\nType=Fixed\n");
        index.close();
        QImage square(64, 64, QImage::Format_ARGB32);
        square.fill(Qt::red);
        QVERIFY(square.save(themes.path() + u"/test/64x64/apps/test-icon.png"_s));
        QIcon::setThemeSearchPaths({themes.path()});
        QIcon::setThemeName(u"test"_s);
        IconProvider provider;
        QCOMPARE(QIcon::themeName(), u"test"_s);

        QSize size;
        const QImage found = provider.requestPixmap(u"missing-one|test-icon"_s, &size, QSize(32, 32)).toImage();
        QCOMPARE(size, QSize(32, 32));
        QCOMPARE(found.pixelColor(16, 16), QColor(Qt::red));
        // None of the names: a white ring, never a hole.
        const QImage ring = provider.requestPixmap(u"missing-one|missing-two"_s, &size, QSize()).toImage();
        QCOMPARE(size, QSize(64, 64));
        QCOMPARE(ring.pixelColor(32, 32).alpha(), 0);
        QCOMPARE(ring.pixelColor(32, 6), QColor(Qt::white));
    }
};

QTEST_MAIN(TestSettingsViews)
#include "tst_settingsviews.moc"
