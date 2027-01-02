// The settings window under the offscreen platform, driven by key events only, as the remote sends
// them: every section, row and item gets the focus, every setting changes, and nothing but the
// keys is needed. Any QML warning fails. Also the look, the icons and the program's options.
#include "core/settingsmodel.h"
#include "settings/look.h"
#include "settings/settingsapp.h"

#include <QAccessible>
#include <QDir>
#include <QGuiApplication>
#include <QIcon>
#include <QImage>
#include <QInputMethod>
#include <QInputMethodEvent>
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

// The on-screen keyboard's rectangle as KWin reports it for plasma-keyboard on a 1920x1080 screen
// (34 % of the height, at most three times as wide as high, centred at the bottom).
const QRectF Keyboard(474, 712, 972, 368);

// Text as an input method sends it (the on-screen keyboard's keys).
void commit(QQuickItem *field, const QString &text)
{
    QInputMethodEvent event;
    event.setCommitString(text);
    QCoreApplication::sendEvent(field, &event);
}

// With $ASSIST_SHOTS set, the window as it is now, with the simulated keyboard drawn over it.
void keep(QQuickView &view, const QString &name, const QRectF &keyboard = QRectF())
{
    const QString directory = qEnvironmentVariable("ASSIST_SHOTS");
    if (directory.isEmpty()) {
        return;
    }
    QTest::qWait(400);
    QImage image = view.grabWindow();
    if (!keyboard.isEmpty()) {
        QPainter painter(&image);
        painter.fillRect(keyboard, QColor(0x3a, 0x40, 0x4c));
        painter.setPen(Qt::white);
        QFont font = painter.font();
        font.setPixelSize(32);
        painter.setFont(font);
        painter.drawText(keyboard, Qt::AlignCenter, u"On-screen keyboard (simulated)"_s);
    }
    QDir().mkpath(directory);
    QVERIFY(image.save(directory + u"/"_s + name + u".png"_s));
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
            auto *accessible = QAccessible::queryAccessibleInterface(entry);
            QVERIFY(accessible);
            QCOMPARE(accessible->role(), QAccessible::EditableText);
            QCOMPARE(accessible->text(QAccessible::Name), f.model.pageTitle());
            QCOMPARE(entry->property("placeholderText").toString(), f.model.editPlaceholder());
            if (kind == QLatin1String("secret")) {
                QVERIFY(accessible->state().passwordEdit);
            }
            entry->setProperty("text", QString());
            for (const char letter : QByteArray("https://ha.testx")) {
                QTest::keyClick(&f.view, letter);
            }
            // Backspace is the text field's, not Back; so are Left and Right, for the caret.
            f.click(Qt::Key_Backspace);
            QCOMPARE(f.model.page(), u"entry"_s);
            QCOMPARE(entry->property("text").toString(), u"https://ha.test"_s);
            f.click(Qt::Key_Left);
            f.click(Qt::Key_Left);
            QCOMPARE(entry->property("cursorPosition").toInt(), 13);
            f.click(Qt::Key_Right);
            QCOMPARE(entry->property("cursorPosition").toInt(), 14);
            QCOMPARE(f.model.page(), u"entry"_s);
            QCOMPARE(f.model.entryButton(), -1);
            QVERIFY(!f.model.keyboardShown());
            if (kind == QLatin1String("secret")) {
                // Down to Save, OK.
                f.click(Qt::Key_Down);
                QTRY_VERIFY(f.item(u"settingsEntryButton"_s)->property("focused").toBool());
                QVERIFY(!entry->hasActiveFocus());
                f.click(Qt::Key_Return);
            } else {
                // Typed: OK (a keyboard's Enter) saves.
                f.click(Qt::Key_Return);
            }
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
            QVERIFY2(!sections->isVisible() || sections->mapRectToItem(root, QRectF(0, 0, sections->width(), sections->height())).bottom() <= message->y(),
                     qPrintable(where));
            // The text entry: the field and its buttons are whole, above the message line, and
            // above the on-screen keyboard while it is up.
            if (f.model.page() == QLatin1String("entry")) {
                QList<QQuickItem *> parts{f.item(u"settingsEntryBox"_s)};
                for (QQuickItem *item : f.item(u"settingsEntryButtons"_s)->childItems()) {
                    if (item->objectName() == QLatin1String("settingsEntryButton")) {
                        parts.append(item);
                    }
                }
                QCOMPARE(parts.size(), 1 + f.model.entryButtons().size());
                const QRectF keyboard = f.model.keyboardRect();
                for (QQuickItem *part : parts) {
                    const QRectF shown = part->mapRectToItem(root, QRectF(0, 0, part->width(), part->height()));
                    QVERIFY2(
                        part->isVisible() && shown.left() >= -0.5 && shown.top() >= -0.5 && shown.right() <= root->width() + 0.5
                            && shown.bottom() <= message->y() + 0.5 && (keyboard.isEmpty() || shown.bottom() <= keyboard.top() + 0.5),
                        qPrintable(
                            u"%1: %2 at %3,%4 %5x%6"_s.arg(where, part->objectName()).arg(shown.x()).arg(shown.y()).arg(shown.width()).arg(shown.height())));
                }
                for (QQuickItem *part : {message, hint}) {
                    const QRectF shown = part->mapRectToItem(root, QRectF(0, 0, part->width(), part->height()));
                    QVERIFY2(keyboard.isEmpty() || shown.bottom() <= keyboard.top() + 0.5, qPrintable(where + u" "_s + part->objectName()));
                }
            }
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
                    f.click(Qt::Key_Down);
                    QCOMPARE(f.model.entryButton(), 0);
                    check(key + u" entry buttons"_s);
                    keep(f.view, u"margin-%1-%2-buttons"_s.arg(overscan * 100).arg(key));
                    // The on-screen keyboard, as the input method reports it.
                    f.click(Qt::Key_Up);
                    f.click(Qt::Key_Return);
                    QVERIFY(f.model.keyboardShown());
                    f.model.setKeyboardRect(Keyboard);
                    QTRY_VERIFY(!sections->isVisible());
                    check(key + u" entry keyboard"_s);
                    keep(f.view, u"margin-%1-%2-keyboard"_s.arg(overscan * 100).arg(key), Keyboard);
                    // Refused (nothing typed): the message shows above the keyboard too.
                    f.item(u"settingsEntry"_s)->setProperty("text", u" "_s);
                    f.click(Qt::Key_Return);
                    QVERIFY(!f.model.message().isEmpty());
                    QCOMPARE(f.model.page(), u"entry"_s);
                    check(key + u" entry keyboard refused"_s);
                    // Back hides the keyboard: the window as before; Back again leaves.
                    f.click(Qt::Key_Escape);
                    QVERIFY(!f.model.keyboardShown());
                    QTRY_VERIFY(sections->isVisible());
                    check(key + u" entry keyboard hidden"_s);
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

    // In the explanation of the installed version, which wraps; everything else stays as it is.
    void whyThereIsNoOverlayIsShownWithTheVersion()
    {
        Fixture f;
        QJsonObject reply = demoSettings();
        QJsonObject result = reply[u"result"_s].toObject();
        result[u"updates"_s] = QJsonObject{{u"installed"_s, u"1.2.3"_s}, {u"automatic"_s, true}};
        reply[u"result"_s] = result;
        f.model.replied(u"GetSettings"_s, reply);
        QVERIFY(f.show());
        for (int i = 0; i < 5; ++i) {
            f.click(Qt::Key_Down);
        }
        f.click(Qt::Key_Return);
        QTRY_VERIFY(f.focused(u"row0"_s));
        const auto texts = [&f] {
            // The items as they are drawn: a list's rows are not its children as objects.
            QStringList list;
            QList<QQuickItem *> all{f.view.rootObject()};
            while (!all.isEmpty()) {
                QQuickItem *item = all.takeFirst();
                all.append(item->childItems());
                if (item->inherits("QQuickText") && item->isVisible() && !item->property("text").toString().isEmpty()) {
                    list.append(item->property("text").toString());
                }
            }
            list.sort();
            return list;
        };
        // The rows further down are made a little later.
        QTRY_VERIFY(f.item(u"row%1"_s.arg(f.model.rows().size() - 1)));
        QStringList before = texts();
        keep(f.view, u"updates-with-overlay"_s);

        const QString reason = u"plasma-assist-overlay: it is for x86_64 and this system runs aarch64"_s;
        QJsonObject state = result[u"state"_s].toObject();
        state[u"unavailable"_s] = QJsonObject{{u"overlay"_s, reason}};
        result[u"state"_s] = state;
        reply[u"result"_s] = result;
        f.model.replied(u"GetSettings"_s, reply);
        QTRY_VERIFY(texts().contains(u"The overlay is not running: "_s + reason));
        QStringList after = texts();
        QCOMPARE(before.removeAll(u"Plasma Assist on this TV"_s), 1);
        QCOMPARE(after.removeAll(u"The overlay is not running: "_s + reason), 1);
        QCOMPARE(after, before);
        QVERIFY(f.focused(u"row0"_s));
        QTRY_VERIFY(inView(f.item(u"row0"_s), f.item(u"settingsRows"_s)));
        keep(f.view, u"updates-without-overlay"_s);
    }

    void anUpdateThatWasNotInstalledIsShownWithAWarning_data()
    {
        QTest::addColumn<QString>("kind");
        QTest::addColumn<QString>("reason");
        QTest::addColumn<QString>("details");
        const QString again = u" It is tried again at the next check, or when you choose Update now."_s;
        QTest::newRow("programs") << u"programs"_s << u"its on-screen program cannot run on this TV"_s
                                  << u"the release's programs cannot be used: plasma-assist-overlay: it is for x86_64 and this system runs aarch64, and cmake "
                                     "and a C++ compiler are needed to build them here. To build them here, install the tools once: as root: dnf install cmake "
                                     "gcc-c++ make qt6-qtbase-devel qt6-qtdeclarative-devel qt6-qtshadertools-devel layer-shell-qt-devel"_s;
        QTest::newRow("build") << u"build"_s << u"its on-screen program could not be built on this TV"_s
                               << u"the build failed. They are built again only for Update now, an installation by hand or a newer release."_s;
        QTest::newRow("no-build") << u"no-build"_s << u"it is not made for this TV's system"_s
                                  << u"Plasma Assist 0.12.0 has no build for this computer (armv7l 32bit, Python 3.12.3); staying on 0.11.0. It needs a 64-bit "
                                     "Intel or AMD, ARM or RISC-V system and Python 3.12 to 3.15. A later release that has a build is installed by itself."_s;
        QTest::newRow("download") << u"download"_s << u"it could not be downloaded"_s
                                  << u"cannot download plasma-assist-0.12.0-source.tar.gz (OSError)."_s + again;
        QTest::newRow("verification") << u"verification"_s << u"what was downloaded is not what was released"_s
                                      << u"plasma-assist-0.12.0-source.tar.gz does not match the release's SHA256SUMS."_s + again;
        QTest::newRow("install") << u"install"_s << u"its installer failed"_s << u"the installer of 0.12.0 failed; nothing was switched."_s + again;
        QTest::newRow("services") << u"services"_s << u"the assistant could not be restarted with it"_s
                                  << u"plasma-assist.service is not installed as a user unit; nothing was switched."_s + again;
        QTest::newRow("unhealthy") << u"unhealthy"_s << u"it did not work here, so the version before is back"_s
                                   << u"v0.12.0 was unhealthy; switched back to 0.11.0. It is not tried again; a later release is installed by itself."_s;
    }

    // With a warning symbol, in the list of sections and on a row of its own that gets the focus; whole at
    // any edge margin; and gone without a trace.
    void anUpdateThatWasNotInstalledIsShownWithAWarning()
    {
        QFETCH(QString, kind);
        QFETCH(QString, reason);
        QFETCH(QString, details);
        Fixture f;
        QJsonObject reply = demoSettings();
        QJsonObject result = reply[u"result"_s].toObject();
        const auto tell = [&](const QJsonValue &problem, double overscan) {
            QJsonObject settings = result[u"settings"_s].toObject();
            settings[u"overscan"_s] = overscan;
            settings[u"motion"_s] = u"none"_s;
            QJsonObject updates = result[u"updates"_s].toObject();
            updates[u"staged"_s] = QJsonValue::Null;
            updates[u"result"_s] = u"skipped-bad"_s;
            updates[u"message"_s] = QJsonValue::Null;
            updates[u"problem"_s] = problem;
            result[u"settings"_s] = settings;
            result[u"updates"_s] = updates;
            reply[u"result"_s] = result;
            f.model.replied(u"GetSettings"_s, reply);
        };
        const auto symbol = [&f](const QString &item) {
            QQuickItem *icon = find(f.item(item), u"rowIcon"_s);
            return icon && icon->isVisible() && icon->property("source").toUrl().toString().contains(u"dialog-warning"_s);
        };
        // The sections' symbols have no name: whether one of them is the warning.
        const auto marked = [&f](const QString &item) {
            for (QQuickItem *child : f.item(item)->childItems()) {
                if (child->property("source").toUrl().toString().contains(u"dialog-warning"_s)) {
                    return true;
                }
            }
            return false;
        };
        tell(QJsonValue::Null, 0.05);
        QVERIFY(f.show());
        for (int i = 0; i < 5; ++i) {
            f.click(Qt::Key_Down);
        }
        QTRY_VERIFY(f.item(u"row5"_s));
        QVERIFY(!f.item(u"row6"_s) && !symbol(u"row0"_s) && !marked(u"section5"_s));
        QTest::qWait(100);
        const QImage before = f.view.grabWindow();

        const QJsonObject problem{{u"version"_s, u"0.12.0"_s}, {u"kind"_s, kind}, {u"details"_s, details}};
        tell(problem, 0.05);
        QTRY_VERIFY(marked(u"section5"_s));
        QVERIFY(!marked(u"section4"_s));
        keep(f.view, u"update-warning-%1-sections"_s.arg(kind));
        f.click(Qt::Key_Return);
        QString shown = details;
        shown[0] = shown.at(0).toUpper();
        for (const double overscan : {0.05, 0.0, 0.15}) {
            tell(problem, overscan);
            QTRY_VERIFY(f.focused(u"row0"_s) && f.item(u"row6"_s) && symbol(u"row0"_s) && !symbol(u"row1"_s));
            QTRY_VERIFY(inView(f.item(u"row0"_s), f.item(u"settingsRows"_s)));
            QStringList texts;
            QList<QQuickItem *> all{f.item(u"row0"_s)};
            while (!all.isEmpty()) {
                QQuickItem *item = all.takeFirst();
                all.append(item->childItems());
                if (item->inherits("QQuickText") && item->isVisible()) {
                    QVERIFY(!item->property("truncated").toBool());
                    texts.append(item->property("text").toString());
                }
            }
            QVERIFY2(texts.contains(u"Update to 0.12.0 was not installed: "_s + reason), qPrintable(texts.join(u'|')));
            QVERIFY2(texts.contains(shown), qPrintable(texts.join(u'|')));
            keep(f.view, u"update-warning-%1-%2"_s.arg(kind).arg(qRound(overscan * 100)));
        }
        // OK on it does nothing; the rows under it are reached, to the last.
        f.take();
        f.click(Qt::Key_Return);
        QCOMPARE(f.model.page(), u"rows"_s);
        QVERIFY(f.take().isEmpty());
        for (int i = 1; i < 7; ++i) {
            f.click(Qt::Key_Down);
            const QString name = u"row%1"_s.arg(i);
            QTRY_VERIFY2(f.focused(name) && inView(f.item(name), f.item(u"settingsRows"_s)), qPrintable(name));
        }
        // Installed: as it was, to the pixel.
        f.click(Qt::Key_Escape);
        tell(QJsonValue::Null, 0.05);
        QTRY_VERIFY(!marked(u"section5"_s) && !f.item(u"row6"_s));
        while (f.model.row() > 0) {
            f.click(Qt::Key_Right);
            f.click(Qt::Key_Up);
            f.click(Qt::Key_Escape);
        }
        QTRY_COMPARE(f.view.grabWindow(), before);
    }

    // Drawn from the icon theme, on the section and on the row: not the ring of an icon that is not found.
    void theWarningsSymbolIsTheIconThemes()
    {
        QTemporaryDir themes;
        QDir(themes.path()).mkpath(u"test/64x64/status"_s);
        QFile index(themes.path() + u"/test/index.theme"_s);
        QVERIFY(index.open(QIODevice::WriteOnly));
        index.write("[Icon Theme]\nName=test\nDirectories=64x64/status\n\n[64x64/status]\nSize=64\nType=Fixed\n");
        index.close();
        QImage square(64, 64, QImage::Format_ARGB32);
        square.fill(Qt::red);
        QVERIFY(square.save(themes.path() + u"/test/64x64/status/dialog-warning.png"_s));
        QIcon::setThemeSearchPaths({themes.path()});
        QIcon::setThemeName(u"test"_s);

        Fixture f;
        QJsonObject reply = demoSettings();
        QJsonObject result = reply[u"result"_s].toObject();
        QJsonObject settings = result[u"settings"_s].toObject();
        settings[u"motion"_s] = u"none"_s;
        result[u"settings"_s] = settings;
        QJsonObject updates = result[u"updates"_s].toObject();
        updates[u"problem"_s] = QJsonObject{{u"version"_s, u"0.12.0"_s}, {u"kind"_s, u"install"_s}, {u"details"_s, u"it failed"_s}};
        result[u"updates"_s] = updates;
        reply[u"result"_s] = result;
        f.model.replied(u"GetSettings"_s, reply);
        QVERIFY(f.show());
        for (int i = 0; i < 5; ++i) {
            f.click(Qt::Key_Down);
        }
        f.click(Qt::Key_Return);
        QTRY_VERIFY(f.focused(u"row0"_s));
        const auto middle = [&f](const QString &name) {
            for (QQuickItem *child : f.item(name)->childItems()) {
                if (child->property("source").toUrl().toString().endsWith(u"dialog-warning"_s)) {
                    return f.view.grabWindow().pixelColor(child->mapToScene(QPointF(child->width() / 2, child->height() / 2)).toPoint());
                }
            }
            return QColor();
        };
        QTRY_COMPARE(middle(u"section5"_s), QColor(Qt::red));
        QTRY_COMPARE(middle(u"row0"_s), QColor(Qt::red));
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

    // The text entry: a keyboard types straight in, OK brings up the on-screen keyboard (through Qt's
    // input method), and the buttons under the field save, clear or cancel.
    void theTextEntryKeepsTheOnScreenKeyboardForOk()
    {
        Fixture f;
        QVERIFY(f.show());
        QInputMethod *inputMethod = QGuiApplication::inputMethod();
        // Your own colours: Look, Colours, the last value.
        for (int i = 0; i < 4; ++i) {
            f.click(Qt::Key_Down);
        }
        f.click(Qt::Key_Right);
        f.click(Qt::Key_Return);
        for (int i = 0; i < 12; ++i) {
            f.click(Qt::Key_Down);
        }
        f.click(Qt::Key_Return);
        QCOMPARE(f.model.page(), u"entry"_s);
        QQuickItem *entry = f.item(u"settingsEntry"_s);
        QTRY_VERIFY(entry->hasActiveFocus());
        QVERIFY(f.item(u"settingsEntryBox"_s)->property("focused").toBool());
        QVERIFY(!f.model.keyboardShown());
        const QString start = entry->property("text").toString();
        // OK: the on-screen keyboard is asked for; the input method closing it is followed.
        f.click(Qt::Key_Return);
        QVERIFY(f.model.keyboardShown());
        Q_EMIT inputMethod->keyboardRectangleChanged();
        QCOMPARE(f.model.keyboardRect(), inputMethod->keyboardRectangle());
        Q_EMIT inputMethod->visibleChanged();
        QVERIFY(!f.model.keyboardShown());
        // Its keys type into the field; its Enter saves.
        f.click(Qt::Key_Return);
        f.model.setKeyboardRect(Keyboard);
        commit(entry, u", #000000"_s);
        QCOMPARE(entry->property("text").toString(), start + u", #000000"_s);
        QVERIFY(f.model.hint().contains(u"Enter: save"_s));
        keep(f.view, u"entry-colours-keyboard"_s, Keyboard);
        f.click(Qt::Key_Escape);
        // Clear: an empty field with the focus, nothing saved.
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Right);
        QTRY_VERIFY(!entry->hasActiveFocus());
        keep(f.view, u"entry-colours-clear"_s);
        f.click(Qt::Key_Return);
        QTRY_VERIFY(entry->hasActiveFocus());
        QCOMPARE(entry->property("text").toString(), QString());
        QVERIFY(f.take().isEmpty());
        for (const char letter : QByteArray("#123456")) {
            QTest::keyClick(&f.view, letter);
        }
        // Cancel leaves without saving.
        f.click(Qt::Key_Down);
        f.click(Qt::Key_Right);
        f.click(Qt::Key_Right);
        f.click(Qt::Key_Return);
        QCOMPARE(f.model.page(), u"rows"_s);
        QVERIFY(f.take().isEmpty());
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
        QCOMPARE(written.size(), 15);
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
        QCOMPARE(QDir(directory.path()).entryList(QDir::Files).size(), 15);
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
