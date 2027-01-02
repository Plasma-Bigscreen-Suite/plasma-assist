// The settings window's model, driven with the six keys of a remote and with the service's answers
// played back: what it shows, and what it asks the service to do.
#include "core/settingsmodel.h"

#include <QDateTime>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLocale>
#include <QSignalSpy>
#include <QTest>

namespace
{
using namespace Qt::StringLiterals;

struct Request {
    QString method;
    QVariantList arguments;
};

QJsonObject defaults()
{
    return {
        {u"colors"_s, QJsonArray{u"#3d7bff"_s, u"#8f5bff"_s, u"#ff5fa2"_s, u"#35d0ba"_s}},
        {u"intensity"_s, 0.8},
        {u"text_scale"_s, 1.0},
        {u"motion"_s, u"full"_s},
        {u"overscan"_s, 0.05},
        {u"captions"_s, true},
        {u"listen_timeout"_s, 15.0},
        {u"max_hold"_s, 30.0},
        {u"response_timeout"_s, 30.0},
        {u"conversation_window"_s, 300.0},
        {u"follow_up"_s, u"press"_s},
        {u"reply_window"_s, 30.0},
        {u"pipeline"_s, QJsonValue::Null},
        {u"tts"_s, true},
        {u"microphone"_s, QJsonValue::Null},
        {u"muted"_s, false},
        {u"preroll_ms"_s, 1500},
        {u"wake_word_enabled"_s, false},
        {u"wake_word_mode"_s, u"local"_s},
        {u"wake_word_model"_s, u"okay_nabu"_s},
        {u"wake_word_lead_ms"_s, 200},
        {u"ducking"_s, true},
        {u"ducking_level"_s, 0.3},
        {u"pause_playback"_s, true},
    };
}

QJsonObject state(bool connected = true)
{
    return {
        {u"version"_s, u"1.2.3"_s},
        {u"wake_word"_s, QJsonObject{{u"mode"_s, u"local"_s}, {u"phrases"_s, QJsonArray{u"Okay Nabu"_s}}}},
        {u"microphone"_s, QJsonObject{{u"available"_s, true}, {u"muted"_s, false}}},
        {u"home_assistant"_s, QJsonObject{{u"configured"_s, true}, {u"connected"_s, connected}}},
        {u"last_outcome"_s, u"done"_s},
    };
}

QJsonObject ok(const QJsonObject &result = {})
{
    return {{u"ok"_s, true}, {u"result"_s, result}};
}

QJsonObject failed(const QString &message)
{
    return {{u"ok"_s, false}, {u"error"_s, QJsonObject{{u"code"_s, u"unavailable"_s}, {u"message"_s, message}}}};
}

const char *const Checked = "2026-12-06T04:41:00+00:00";

QJsonObject updates()
{
    return {{u"installed"_s, u"1.2.3"_s},
            {u"staged"_s, QJsonObject{{u"version"_s, u"1.3.0"_s}, {u"reason"_s, u"busy"_s}}},
            {u"checked"_s, QLatin1String(Checked)},
            {u"result"_s, u"deferred"_s},
            {u"message"_s, u"Plasma Assist is busy; 1.3.0 waits."_s},
            {u"automatic"_s, true}};
}

QJsonObject snapshot(const QJsonObject &changes = {}, const QJsonObject &now = state(), bool tokenSaved = true)
{
    QJsonObject settings = defaults();
    for (auto it = changes.begin(); it != changes.end(); ++it) {
        settings[it.key()] = it.value();
    }
    return ok(
        {{u"settings"_s, settings},
         {u"defaults"_s, defaults()},
         {u"state"_s, now},
         {u"home_assistant"_s,
          QJsonObject{{u"address"_s, tokenSaved ? u"https://ha.example:8123"_s : QString()}, {u"token_saved"_s, tokenSaved}, {u"version"_s, u"2026.12.0"_s}}},
         {u"updates"_s, updates()}});
}

// An update that did not take effect, as the service tells it.
QJsonObject withProblem(const QString &kind)
{
    QJsonObject reply = snapshot();
    QJsonObject result = reply[u"result"_s].toObject();
    QJsonObject known = updates();
    known[u"problem"_s] = QJsonObject{{u"version"_s, u"1.3.0"_s}, {u"kind"_s, kind}, {u"details"_s, u"no compiler. Install one."_s}};
    result[u"updates"_s] = known;
    reply[u"result"_s] = result;
    return reply;
}

QJsonObject json(const QVariant &text)
{
    return QJsonDocument::fromJson(text.toString().toUtf8()).object();
}

QJsonArray list(const QVariant &text)
{
    return QJsonDocument::fromJson(text.toString().toUtf8()).array();
}
}

class TestSettingsModel : public QObject
{
    Q_OBJECT

    struct Harness {
        SettingsModel model;
        QList<Request> sent;

        explicit Harness(const QJsonObject &reply = snapshot())
        {
            QObject::connect(&model, &SettingsModel::request, &model, [this](const QString &method, const QVariantList &arguments) {
                sent.append({method, arguments});
            });
            model.setSendDelay(0);
            model.replied(u"Pipelines"_s,
                          ok({{u"pipelines"_s,
                               QJsonArray{QJsonObject{{u"id"_s, u"p1"_s}, {u"name"_s, u"Home"_s}}, QJsonObject{{u"id"_s, u"p2"_s}, {u"name"_s, u"Kitchen"_s}}}},
                              {u"preferred"_s, u"p1"_s}}));
            model.replied(u"Microphones"_s, ok({{u"microphones"_s, QJsonArray{QJsonObject{{u"name"_s, u"usb"_s}, {u"description"_s, u"USB microphone"_s}}}}}));
            model.replied(u"GetSettings"_s, reply);
            sent.clear();
        }

        bool keys(std::initializer_list<int> list)
        {
            bool used = true;
            for (int key : list) {
                used = model.key(key) && used;
            }
            return used;
        }

        // To a row of a section, as the remote gets there: back to the sections, Up to the top.
        void go(int section, int row)
        {
            while (model.page() != QLatin1String("sections")) {
                model.key(Qt::Key_Escape);
            }
            for (int i = 0; i < 8; ++i) {
                model.key(Qt::Key_Up);
            }
            for (int i = 0; i < section; ++i) {
                model.key(Qt::Key_Down);
            }
            model.key(Qt::Key_Right);
            for (int i = 0; i < 12; ++i) {
                model.key(Qt::Key_Up);
            }
            for (int i = 0; i < row; ++i) {
                model.key(Qt::Key_Down);
            }
            sent.clear();
        }

        QVariantMap row() const { return model.rows().at(model.row()).toMap(); }
        QString value() const { return row().value(u"value"_s).toString(); }

        QJsonObject configured()
        {
            for (const Request &each : std::as_const(sent)) {
                if (each.method == QLatin1String("Configure")) {
                    return json(each.arguments.value(0));
                }
            }
            return {};
        }

        QStringList methods() const
        {
            QStringList names;
            for (const Request &each : sent) {
                names.append(each.method);
            }
            return names;
        }
    };

private Q_SLOTS:
    void everyRowIsInTheLayout()
    {
        const QList<QVariantMap> rows = SettingsModel::layout();
        QCOMPARE(rows.size(), 36);
        SettingsModel model;
        QCOMPARE(model.sections().size(), 6);
        for (const QVariant &section : model.sections()) {
            QVERIFY(!section.toMap().value(u"icon"_s).toString().isEmpty());
        }
        QStringList kinds;
        for (const QVariantMap &row : rows) {
            kinds.append(row.value(u"kind"_s).toString());
        }
        for (const char *kind : {"switch", "number", "choice", "text", "secret", "action", "hold", "danger", "info"}) {
            QVERIFY2(kinds.contains(QLatin1String(kind)), kind);
        }
    }

    void opensOnTheFirstSectionAndBackGoesOut()
    {
        Harness h;
        QCOMPARE(h.model.page(), u"sections"_s);
        QCOMPARE(h.model.section(), 0);
        QCOMPARE(h.model.hint(), u"Up/Down: section   OK or Right: open   Back: close"_s);
        QCOMPARE(h.model.pageTitle(), QString());
        QSignalSpy closing(&h.model, &SettingsModel::closeRequested);
        QSignalSpy focus(&h.model, &SettingsModel::focusChanged);
        QVERIFY(h.model.key(Qt::Key_Up));
        QCOMPARE(h.model.section(), 0);
        QVERIFY(!h.model.key(Qt::Key_Left));
        QVERIFY(!h.model.key(Qt::Key_A));
        QVERIFY(h.model.key(Qt::Key_Right));
        QCOMPARE(h.model.page(), u"rows"_s);
        QCOMPARE(h.model.row(), 0);
        QCOMPARE(focus.count(), 1);
        // Up at the top stays; an unknown key and Right on a row without a value are not used.
        QVERIFY(h.model.key(Qt::Key_Up));
        QCOMPARE(h.model.row(), 0);
        QVERIFY(!h.model.key(Qt::Key_A));
        QVERIFY(!h.model.key(Qt::Key_Right));
        QVERIFY(h.keys({Qt::Key_Down, Qt::Key_Down}));
        QCOMPARE(h.model.row(), 2);
        QVERIFY(h.model.key(Qt::Key_Back));
        QCOMPARE(h.model.page(), u"sections"_s);
        // Another section and back again: the row it was on is where focus returns.
        QVERIFY(h.keys({Qt::Key_Down, Qt::Key_Down, Qt::Key_Up}));
        QCOMPARE(h.model.section(), 1);
        QCOMPARE(h.model.row(), 0);
        QVERIFY(h.keys({Qt::Key_Up, Qt::Key_Up}));
        QCOMPARE(h.model.row(), 2);
        QVERIFY(h.model.key(Qt::Key_Return));
        QCOMPARE(h.model.page(), u"rows"_s);
        // Left on a row that has no value goes back to the sections too.
        QVERIFY(h.model.key(Qt::Key_Left));
        QCOMPARE(h.model.page(), u"sections"_s);
        for (int i = 0; i < 9; ++i) {
            h.model.key(Qt::Key_Down);
        }
        QCOMPARE(h.model.section(), 5);
        QVERIFY(h.model.key(Qt::Key_Escape));
        QCOMPARE(closing.count(), 1);
        QVERIFY(h.sent.isEmpty());
    }

    void theMessageIsClearedOnEveryPageChange()
    {
        Harness h;
        h.go(2, 3);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.message(), QString());
        h.model.replied(u"Execute"_s, ok());
        QCOMPARE(h.model.message(), u"Listening: say something"_s);
        h.model.key(Qt::Key_Back);
        QCOMPARE(h.model.message(), QString());
        h.model.replied(u"Execute"_s, ok());
        h.model.key(Qt::Key_Down);
        QCOMPARE(h.model.message(), QString());
    }

    void numbersStepAccelerateAndAreSentOnce()
    {
        Harness h;
        h.model.setSendDelay(50);
        h.go(1, 2); // Sound before the wake word, 200 ms
        QCOMPARE(h.value(), u"200 ms"_s);
        QCOMPARE(h.row().value(u"kind"_s).toString(), u"stepper"_s);
        QVERIFY(h.model.hint().startsWith(u"Left/Right: change (hold: faster)   OK: all values"_s));
        QVERIFY(h.model.hint().endsWith(u"Default: 200 ms"_s));
        QVERIFY(h.model.key(Qt::Key_Right));
        QVERIFY(h.model.key(Qt::Key_Right, true));
        QCOMPARE(h.value(), u"300 ms"_s);
        QVERIFY(h.sent.isEmpty());
        QTRY_COMPARE(h.sent.size(), 1);
        QCOMPARE(h.configured(), (QJsonObject{{u"wake_word_lead_ms"_s, 300}}));
        // Held: one more step every four repeats.
        h.sent.clear();
        h.model.key(Qt::Key_Left);
        for (int i = 0; i < 4; ++i) {
            h.model.key(Qt::Key_Left, true);
        }
        QCOMPARE(h.value(), u"50 ms"_s);
        h.model.key(Qt::Key_Right, true);
        QCOMPARE(h.value(), u"150 ms"_s);
        for (int i = 0; i < 20; ++i) {
            h.model.key(Qt::Key_Right, true);
        }
        QCOMPARE(h.value(), u"1000 ms"_s); // the top
        QTRY_COMPARE(h.sent.size(), 1);
        // Held OK does nothing.
        h.sent.clear();
        QVERIFY(h.model.key(Qt::Key_Return, true));
        QCOMPARE(h.model.page(), u"rows"_s);
    }

    void aLongHoldGoesUpToFiveStepsAtATime()
    {
        Harness h;
        h.go(1, 3); // Sound kept while waiting, 1.5 s, in steps of 0.1 s
        h.model.key(Qt::Key_Right);
        for (int i = 0; i < 8; ++i) {
            h.model.key(Qt::Key_Right, true);
        }
        QCOMPARE(h.value(), u"2.8 s"_s); // 1.6, then four single and four double steps
        for (int i = 0; i < 4; ++i) {
            h.model.key(Qt::Key_Right, true);
        }
        QCOMPARE(h.value(), u"4.0 s"_s);
        for (int i = 0; i < 4; ++i) {
            h.model.key(Qt::Key_Left, true);
        }
        QCOMPARE(h.value(), u"2.4 s"_s);
        h.model.key(Qt::Key_Left, true);
        h.model.key(Qt::Key_Left, true);
        h.model.key(Qt::Key_Left, true);
        h.model.key(Qt::Key_Left, true);
        h.model.key(Qt::Key_Left, true);
        QCOMPARE(h.value(), u"0.2 s"_s); // five at a time, then the bottom
    }

    void allValuesOfANumberStartingWithTheDefault()
    {
        Harness h;
        h.go(1, 2);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"choices"_s);
        QCOMPARE(h.model.pageTitle(), u"Sound before the wake word"_s);
        QCOMPARE(h.model.pageHint(), u"Keeps the first sound of a command said in one breath"_s);
        const QVariantList items = h.model.items();
        QCOMPARE(items.size(), 22);
        QCOMPARE(items.first().toMap().value(u"label"_s).toString(), u"Default: 200 ms"_s);
        QCOMPARE(h.model.item(), 5);
        QVERIFY(items.at(5).toMap().value(u"selected"_s).toBool());
        h.keys({Qt::Key_Down, Qt::Key_Return});
        QCOMPARE(h.configured(), (QJsonObject{{u"wake_word_lead_ms"_s, 250}}));
        QCOMPARE(h.model.page(), u"rows"_s);
        // The first item: the default, as the service has it.
        h.sent.clear();
        h.keys({Qt::Key_Return, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Return});
        QCOMPARE(h.methods(), QStringList{u"Reset"_s});
        QCOMPARE(list(h.sent.first().arguments.value(0)), QJsonArray{u"wake_word_lead_ms"_s});
    }

    void fractionsKeepTheirDecimals()
    {
        Harness h;
        h.go(4, 4); // Edge margin, 5.0 %
        QCOMPARE(h.value(), u"5.0 %"_s);
        QCOMPARE(h.model.overscan(), 0.05);
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.value(), u"5.5 %"_s);
        QCOMPARE(h.model.overscan(), 0.055);
        QTRY_COMPARE(h.configured().value(u"overscan"_s).toDouble(), 0.055);
    }

    void numbersAreShownInTheirUnits_data()
    {
        QTest::addColumn<int>("section");
        QTest::addColumn<int>("row");
        QTest::addColumn<QString>("key");
        QTest::addColumn<double>("number");
        QTest::addColumn<QString>("shown");
        QTest::newRow("seconds") << 1 << 3 << "preroll_ms" << 1500.0 << "1.5 s";
        QTest::newRow("whole seconds") << 3 << 1 << "listen_timeout" << 15.0 << "15 s";
        QTest::newRow("longest hold") << 3 << 2 << "max_hold" << 30.0 << "30 s";
        QTest::newRow("percent") << 3 << 6 << "ducking_level" << 0.3 << "30 %";
        QTest::newRow("off") << 3 << 4 << "conversation_window" << 0.0 << "Off";
        QTest::newRow("minutes") << 3 << 4 << "conversation_window" << 300.0 << "5 min";
        QTest::newRow("under a minute") << 3 << 4 << "conversation_window" << 45.0 << "45 s";
        QTest::newRow("minutes and seconds") << 3 << 4 << "conversation_window" << 75.0 << "1 min 15 s";
        QTest::newRow("time to answer") << 3 << 9 << "reply_window" << 30.0 << "30 s";
    }

    void numbersAreShownInTheirUnits()
    {
        QFETCH(int, section);
        QFETCH(int, row);
        QFETCH(QString, key);
        QFETCH(double, number);
        QFETCH(QString, shown);
        Harness h(snapshot({{key, number}}));
        h.go(section, row);
        QCOMPARE(h.value(), shown);
    }

    void aQuestionAskedBackShowsHowItIsAnswered()
    {
        Harness h;
        h.go(3, 8);
        QCOMPARE(h.row().value(u"label"_s).toString(), u"Answering a question"_s);
        QCOMPARE(h.value(), u"Press the button to answer"_s);
    }

    void theAssistantButtonIsExplainedAndTheLongestHoldSteps()
    {
        Harness h;
        h.go(3, 0);
        QCOMPARE(h.model.sections().at(3).toMap().value(u"title"_s).toString(), u"Listening"_s);
        QCOMPARE(h.row().value(u"kind"_s).toString(), u"info"_s);
        QCOMPARE(h.row().value(u"label"_s).toString(), u"Assistant button"_s);
        QCOMPARE(h.value(), u"Press or hold"_s);
        QVERIFY(h.row().value(u"hint"_s).toString().contains(u"Hold to talk"_s));
        QVERIFY(h.model.key(Qt::Key_Return));
        QVERIFY(h.sent.isEmpty());
        h.keys({Qt::Key_Down, Qt::Key_Down});
        QCOMPARE(h.row().value(u"label"_s).toString(), u"Longest hold"_s);
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.value(), u"35 s"_s);
        QTRY_COMPARE(h.configured().value(u"max_hold"_s).toDouble(), 35.0);
    }

    void aMissingNumberShowsNothing()
    {
        QJsonObject reply = snapshot();
        QJsonObject result = reply[u"result"_s].toObject();
        QJsonObject settings = result[u"settings"_s].toObject();
        settings.remove(u"intensity"_s);
        result[u"settings"_s] = settings;
        result[u"defaults"_s] = settings;
        reply[u"result"_s] = result;
        Harness h(reply);
        h.go(4, 1);
        QCOMPARE(h.value(), QString());
        QVERIFY(!h.model.hint().contains(u"Default:"_s));
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.items().first().toMap().value(u"label"_s).toString(), u"Default"_s);
    }

    void switchesFlipWithOkAndLeftIsOff()
    {
        Harness h;
        h.go(0, 4); // Speak answers
        QCOMPARE(h.value(), u"On"_s);
        QCOMPARE(h.model.hint(), u"OK: on/off   Left/Right: off/on   Back: sections   Default: On"_s);
        h.model.key(Qt::Key_Right); // on already
        QVERIFY(h.sent.isEmpty());
        h.model.key(Qt::Key_Left);
        QCOMPARE(h.configured(), (QJsonObject{{u"tts"_s, false}}));
        QCOMPARE(h.value(), u"Off"_s);
        h.sent.clear();
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.configured(), (QJsonObject{{u"tts"_s, true}}));
    }

    void muteGoesThroughTheCommand()
    {
        Harness h;
        h.go(2, 0);
        QCOMPARE(h.value(), u"Off"_s);
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.methods(), QStringList{u"Execute"_s});
        const QJsonObject command = json(h.sent.first().arguments.value(0));
        QCOMPARE(command.value(u"command"_s).toString(), u"set_muted"_s);
        QVERIFY(command.value(u"muted"_s).toBool());
        QVERIFY(command.value(u"id"_s).toString().startsWith(u"settings-"_s));
        QCOMPARE(h.value(), u"On"_s);
        // The service answers with the new state: the settings are read again.
        h.sent.clear();
        h.model.replied(u"Execute"_s, ok({{u"muted"_s, true}}));
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});
    }

    void wakeWordModes()
    {
        Harness h(snapshot({{u"wake_word_enabled"_s, true}}));
        h.go(1, 0);
        QCOMPARE(h.value(), u"On this TV"_s);
        QVERIFY(h.model.hint().endsWith(u"Default: Off"_s));
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.configured(), (QJsonObject{{u"wake_word_enabled"_s, true}, {u"wake_word_mode"_s, u"home_assistant"_s}}));
        QVERIFY(h.model.message().contains(u"all sound"_s));
        h.sent.clear();
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.configured(), (QJsonObject{{u"wake_word_enabled"_s, false}}));
        QCOMPARE(h.value(), u"Off"_s);
        h.sent.clear();
        h.model.key(Qt::Key_Left);
        QCOMPARE(h.configured(), (QJsonObject{{u"wake_word_enabled"_s, true}, {u"wake_word_mode"_s, u"home_assistant"_s}}));
        // Its default is both settings put back.
        h.sent.clear();
        h.keys({Qt::Key_Return, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Return});
        QCOMPARE(list(h.sent.first().arguments.value(0)), (QJsonArray{u"wake_word_enabled"_s, u"wake_word_mode"_s}));
    }

    void aChoiceListOpensOnTheCurrentChoice()
    {
        Harness h;
        h.go(4, 3); // Motion: Full
        QVERIFY(h.model.items().isEmpty());
        QVERIFY(h.model.key(Qt::Key_Return));
        QCOMPARE(h.model.page(), u"choices"_s);
        QCOMPARE(h.model.item(), 1);
        QCOMPARE(h.model.hint(), u"Up/Down: move   OK: choose   Back: cancel"_s);
        const QVariantMap first = h.model.items().at(1).toMap();
        QVERIFY(first.value(u"selected"_s).toBool());
        QVERIFY(h.keys({Qt::Key_Up, Qt::Key_Up, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down}));
        QVERIFY(!h.model.key(Qt::Key_Left));
        QVERIFY(!h.model.key(Qt::Key_A));
        QCOMPARE(h.model.item(), 3);
        // Back keeps the old one.
        QVERIFY(h.model.key(Qt::Key_Escape));
        QCOMPARE(h.model.page(), u"rows"_s);
        QVERIFY(h.sent.isEmpty());
        h.keys({Qt::Key_Return, Qt::Key_Down, Qt::Key_Return});
        QCOMPARE(h.configured(), (QJsonObject{{u"motion"_s, u"reduced"_s}}));
        QCOMPARE(h.value(), u"Reduced"_s);
        QCOMPARE(h.model.motionMs(), 80);
        h.keys({Qt::Key_Right});
        QCOMPARE(h.model.motionMs(), 0);
        QVERIFY(!h.model.preview().value(u"looping"_s).toBool());
        h.keys({Qt::Key_Right});
        QCOMPARE(h.model.motionMs(), 160);
        QVERIFY(h.model.preview().value(u"looping"_s).toBool());
    }

    void coloursFromAPaletteOrTyped()
    {
        Harness h;
        h.go(4, 0);
        QCOMPARE(h.value(), u"Bigscreen"_s);
        QVERIFY(h.model.previewShown());
        h.model.key(Qt::Key_Left); // wraps to the last palette, never to "Type your own"
        QCOMPARE(h.value(), u"White"_s);
        QCOMPARE(h.configured().value(u"colors"_s).toArray().size(), 2);
        // Two colours fill the preview's four edges.
        QCOMPARE(h.model.preview().value(u"colors"_s).toStringList(), (QStringList{u"#ffffff"_s, u"#b8c4d6"_s, u"#ffffff"_s, u"#b8c4d6"_s}));
        // Typed: the entry opens with the colours there are.
        h.sent.clear();
        h.keys({Qt::Key_Return});
        QVERIFY(h.model.previewShown());
        for (int i = 0; i < 8; ++i) {
            h.model.key(Qt::Key_Down);
        }
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"entry"_s);
        QVERIFY(!h.model.previewShown());
        QCOMPARE(h.model.pageTitle(), u"Your own colours"_s);
        QVERIFY(h.model.pageHint().contains(u"separated by commas"_s));
        QCOMPARE(h.model.editPlaceholder(), u"#3d7bff, #8f5bff"_s);
        QCOMPARE(h.model.editText(), u"#ffffff, #b8c4d6"_s);
        QVERIFY(!h.model.editSecret());
        QCOMPARE(h.model.editHints(), int(Qt::ImhNoAutoUppercase | Qt::ImhNoPredictiveText));
        QCOMPARE(h.model.hint(), u"Type on a keyboard   OK: on-screen keyboard   Down: Save   Back: cancel"_s);
        QCOMPARE(h.model.entryButtons(), (QStringList{u"Save"_s, u"Clear"_s, u"Cancel"_s}));
        QVERIFY(h.model.submitText(u" #000000, ,#111111 "_s));
        QCOMPARE(h.model.page(), u"rows"_s);
        QCOMPARE(h.configured(), (QJsonObject{{u"colors"_s, QJsonArray{u"#000000"_s, u"#111111"_s}}}));
        h.model.replied(u"Configure"_s,
                        ok({{u"settings"_s, snapshot({{u"colors"_s, QJsonArray{u"#000000"_s, u"#111111"_s, u"#222222"_s}}})[u"result"_s][u"settings"_s]}}));
        QCOMPARE(h.value(), u"Your own (3 colours)"_s);
        QCOMPARE(h.model.preview().value(u"colors"_s).toStringList().size(), 4);
        // Right from colours of one's own: the first palette.
        h.sent.clear();
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.value(), u"Bigscreen"_s);
        // Nothing typed: the default colours.
        h.sent.clear();
        h.keys({Qt::Key_Return});
        for (int i = 0; i < 8; ++i) {
            h.model.key(Qt::Key_Down);
        }
        h.model.key(Qt::Key_Return);
        QVERIFY(h.model.submitText(QString()));
        QCOMPARE(h.methods(), QStringList{u"Reset"_s});
        QCOMPARE(list(h.sent.first().arguments.value(0)), QJsonArray{u"colors"_s});
    }

    void noColoursNoPreviewEdges()
    {
        Harness h(snapshot({{u"colors"_s, QJsonArray()}}));
        QVERIFY(h.model.preview().value(u"colors"_s).toStringList().isEmpty());
        QVERIFY(!h.model.previewShown());
        QCOMPARE(h.model.textScale(), 1.0);
    }

    void pipelinesFromHomeAssistant()
    {
        Harness h;
        h.go(0, 3);
        QCOMPARE(h.value(), u"Preferred (Home)"_s);
        h.keys({Qt::Key_Return});
        QCOMPARE(h.model.items().size(), 4);
        QCOMPARE(h.model.items().first().toMap().value(u"label"_s).toString(), u"Default: Preferred (Home)"_s);
        h.keys({Qt::Key_Down, Qt::Key_Down, Qt::Key_Return});
        QCOMPARE(h.configured(), (QJsonObject{{u"pipeline"_s, u"p2"_s}}));
        QCOMPARE(h.value(), u"Kitchen"_s);
        // A pipeline Home Assistant does not list now is still shown and kept.
        Harness gone(snapshot({{u"pipeline"_s, u"old"_s}}));
        gone.model.replied(u"Pipelines"_s, ok({{u"pipelines"_s, QJsonArray()}, {u"preferred"_s, u"x"_s}}));
        gone.go(0, 3);
        QCOMPARE(gone.value(), u"old"_s);
        gone.keys({Qt::Key_Return});
        QCOMPARE(gone.model.items().size(), 3);
        QCOMPARE(gone.model.items().at(1).toMap().value(u"label"_s).toString(), u"Preferred"_s);
        gone.keys({Qt::Key_Escape, Qt::Key_Right});
        QCOMPARE(gone.configured(), (QJsonObject{{u"pipeline"_s, QJsonValue::Null}}));
    }

    void microphonesFromPipeWire()
    {
        Harness h(snapshot({{u"microphone"_s, u"unplugged"_s}}));
        h.go(2, 1);
        QCOMPARE(h.value(), u"unplugged"_s);
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.configured(), (QJsonObject{{u"microphone"_s, QJsonValue::Null}}));
        QCOMPARE(h.value(), u"Default"_s);
        h.sent.clear();
        h.model.key(Qt::Key_Right);
        QCOMPARE(h.configured(), (QJsonObject{{u"microphone"_s, u"usb"_s}}));
        QCOMPARE(h.value(), u"USB microphone"_s);
    }

    void theAddressThenTheTokenAreSavedTogether()
    {
        Harness h(snapshot({}, state(false), false));
        h.go(0, 0);
        QCOMPARE(h.value(), u"Not set"_s);
        QCOMPARE(h.model.hint(), u"OK: type   Left or Back: sections"_s);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"entry"_s);
        QCOMPARE(h.model.pageTitle(), u"Address"_s);
        QVERIFY(h.model.pageHint().startsWith(u"Where Home Assistant is"_s));
        QCOMPARE(h.model.editPlaceholder(), u"https://homeassistant.local:8123"_s);
        QCOMPARE(h.model.editText(), QString());
        QVERIFY(h.model.editHints() & Qt::ImhUrlCharactersOnly);
        // Every key but Back is the text field's.
        QVERIFY(!h.model.key(Qt::Key_Left));
        QVERIFY(!h.model.key(Qt::Key_Backspace));
        QVERIFY(!h.model.submitText(u"   "_s));
        QCOMPARE(h.model.message(), u"Nothing was typed"_s);
        QCOMPARE(h.model.page(), u"entry"_s);
        QVERIFY(h.model.submitText(u" https://ha.local:8123 "_s));
        QCOMPARE(h.model.message(), u"Now type the access token"_s);
        QCOMPARE(h.value(), u"https://ha.local:8123 (not saved)"_s);
        QVERIFY(h.sent.isEmpty());
        // Typed again, it opens with what was typed.
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.editText(), u"https://ha.local:8123"_s);
        QVERIFY(h.model.key(Qt::Key_Back));
        QCOMPARE(h.model.editText(), QString());

        h.model.key(Qt::Key_Down);
        QCOMPARE(h.value(), u"Not set"_s);
        h.model.key(Qt::Key_Return);
        QVERIFY(h.model.editSecret());
        QCOMPARE(h.model.editPlaceholder(), u"The access token"_s);
        QVERIFY(h.model.pageHint().contains(u"Long-lived access tokens"_s));
        QVERIFY(h.model.editHints() & Qt::ImhHiddenText);
        h.model.submitText(u"secret-token"_s);
        QCOMPARE(h.methods(), QStringList{u"SaveCredentials"_s});
        QCOMPARE(h.sent.first().arguments, (QVariantList{u"https://ha.local:8123"_s, u"secret-token"_s}));
        QVERIFY(h.model.busy());
        QCOMPARE(h.value(), u"Typed, not saved"_s);
        // Nothing the window shows holds the token.
        for (const QVariant &row : h.model.rows()) {
            QVERIFY(!row.toMap().value(u"value"_s).toString().contains(u"secret-token"_s));
        }
        QVERIFY(!h.model.message().contains(u"secret-token"_s));

        h.sent.clear();
        h.model.replied(u"SaveCredentials"_s, ok({{u"version"_s, u"2026.12.0"_s}, {u"warning"_s, u"plain http"_s}}));
        QVERIFY(!h.model.busy());
        QCOMPARE(h.model.message(), u"Saved. Home Assistant 2026.12.0 accepted the token. Warning: plain http"_s);
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});
        QCOMPARE(h.value(), u"Not set"_s);
    }

    void aNewAddressAloneUsesTheSavedToken()
    {
        Harness h;
        h.go(0, 0);
        QCOMPARE(h.value(), u"https://ha.example:8123"_s);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.editText(), u"https://ha.example:8123"_s);
        h.model.submitText(u"https://ha.example:8124"_s);
        QCOMPARE(h.sent.first().arguments, (QVariantList{u"https://ha.example:8124"_s, QString()}));
        h.model.key(Qt::Key_Down);
        QCOMPARE(h.value(), u"Saved"_s);
    }

    void theTextEntryFieldKeyboardAndButtons()
    {
        Harness h;
        QSignalSpy requested(&h.model, &SettingsModel::keyboardRequested);
        QSignalSpy reset(&h.model, &SettingsModel::fieldReset);
        h.go(0, 0);
        reset.clear();
        h.model.edited(u"not in an entry"_s); // ignored
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"entry"_s);
        QCOMPARE(reset.count(), 1);
        // The field has the focus, the on-screen keyboard is not asked for.
        QCOMPARE(h.model.entryButton(), -1);
        QCOMPARE(h.model.entryButtons(), (QStringList{u"Save"_s, u"Cancel"_s}));
        QVERIFY(!h.model.keyboardShown());
        QVERIFY(requested.isEmpty());
        QCOMPARE(h.model.hint(), u"Type on a keyboard   OK: on-screen keyboard   Down: Save   Back: cancel"_s);
        // Letters, the caret and Backspace are the field's; Up stays in it.
        for (int key : {int(Qt::Key_A), int(Qt::Key_Left), int(Qt::Key_Right), int(Qt::Key_Backspace), int(Qt::Key_Home)}) {
            QVERIFY(!h.model.key(key));
        }
        QVERIFY(h.model.key(Qt::Key_Up));
        QCOMPARE(h.model.page(), u"entry"_s);
        // OK, unchanged: the on-screen keyboard; OK again or Back hides it, the entry stays.
        h.model.key(Qt::Key_Return);
        QVERIFY(h.model.keyboardShown());
        QCOMPARE(requested.takeFirst(), QVariantList{true});
        QCOMPARE(h.model.hint(), u"Type on the on-screen keyboard   Back: hide the keyboard"_s);
        QCOMPARE(h.model.keyboardRect(), QRectF());
        h.model.setKeyboardRect(QRectF(474, 712, 972, 368));
        QCOMPARE(h.model.keyboardRect(), QRectF(474, 712, 972, 368));
        h.model.key(Qt::Key_Select);
        QVERIFY(!h.model.keyboardShown());
        QCOMPARE(requested.takeFirst(), QVariantList{false});
        QCOMPARE(h.model.keyboardRect(), QRectF()); // only while it is shown
        h.model.key(Qt::Key_Enter);
        QVERIFY(h.model.keyboardShown());
        h.model.key(Qt::Key_Back);
        QVERIFY(!h.model.keyboardShown());
        QCOMPARE(h.model.page(), u"entry"_s);
        // Closed by its own key: the model follows.
        h.model.key(Qt::Key_Select);
        h.model.keyboardHidden();
        QVERIFY(!h.model.keyboardShown());
        h.model.keyboardHidden(); // already hidden
        requested.clear();
        // Typed: OK (the on-screen keyboard's Enter, a keyboard's Enter) saves.
        h.model.key(Qt::Key_Select);
        h.model.edited(u"https://ha.example:8125"_s);
        QCOMPARE(h.model.hint(), u"Type on the on-screen keyboard   Enter: save   Back: hide the keyboard"_s);
        h.model.edited(u"https://ha.example:8124"_s);
        h.model.key(Qt::Key_Select);
        QCOMPARE(h.model.hint(), u"Type on a keyboard   OK: save   Down: Save   Back: cancel"_s);
        h.model.key(Qt::Key_Select);
        requested.clear();
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.methods(), QStringList{u"SaveCredentials"_s});
        QCOMPARE(h.sent.first().arguments, (QVariantList{u"https://ha.example:8124"_s, QString()}));
        QCOMPARE(h.model.page(), u"rows"_s);
        QCOMPARE(requested.takeFirst(), QVariantList{false}); // leaving hides it
        QVERIFY(!h.model.keyboardShown());

        // Down to the buttons: the keyboard goes; Left/Right choose and stop at the ends.
        h.sent.clear();
        h.model.key(Qt::Key_Return);
        h.model.key(Qt::Key_Select);
        h.model.edited(u" "_s);
        QVERIFY(h.model.key(Qt::Key_Down));
        QVERIFY(!h.model.keyboardShown());
        QCOMPARE(h.model.entryButton(), 0);
        QCOMPARE(h.model.hint(), u"Left/Right: choose   OK: save   Up: text field   Back: cancel"_s);
        QVERIFY(h.model.key(Qt::Key_Left));
        QCOMPARE(h.model.entryButton(), 0);
        QVERIFY(h.model.key(Qt::Key_Right));
        QVERIFY(h.model.key(Qt::Key_Tab));
        QCOMPARE(h.model.entryButton(), 1);
        QCOMPARE(h.model.hint(), u"Left/Right: choose   OK: cancel   Up: text field   Back: cancel"_s);
        QVERIFY(h.model.key(Qt::Key_Down));
        QVERIFY(!h.model.key(Qt::Key_A));
        QVERIFY(h.model.key(Qt::Key_Left));
        // Save refuses an empty text: the message, the entry stays, OK on the field then opens the
        // keyboard again.
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.message(), u"Nothing was typed"_s);
        QCOMPARE(h.model.page(), u"entry"_s);
        QVERIFY(h.sent.isEmpty());
        QVERIFY(h.model.key(Qt::Key_Up));
        QCOMPARE(h.model.entryButton(), -1);
        h.model.key(Qt::Key_Return);
        QVERIFY(h.model.keyboardShown());
        h.model.key(Qt::Key_Tab);
        QVERIFY(h.model.key(Qt::Key_Backtab));
        QCOMPARE(h.model.entryButton(), -1);
        // Back on a button, and Cancel, leave without saving.
        h.model.key(Qt::Key_Down);
        QVERIFY(h.model.key(Qt::Key_Escape));
        QCOMPARE(h.model.page(), u"rows"_s);
        h.model.key(Qt::Key_Return);
        h.model.edited(u"https://elsewhere"_s);
        h.keys({Qt::Key_Down, Qt::Key_Right, Qt::Key_Return});
        QCOMPARE(h.model.page(), u"rows"_s);
        // Escape on the field leaves too.
        h.model.key(Qt::Key_Return);
        h.model.edited(u"https://elsewhere"_s);
        h.model.key(Qt::Key_Escape);
        QCOMPARE(h.model.page(), u"rows"_s);
        QVERIFY(h.sent.isEmpty());
    }

    void clearEmptiesTheColoursField()
    {
        Harness h(snapshot({{u"colors"_s, QJsonArray{u"#ffffff"_s, u"#b8c4d6"_s}}}));
        QSignalSpy reset(&h.model, &SettingsModel::fieldReset);
        h.go(4, 0);
        h.keys({Qt::Key_Return});
        for (int i = 0; i < 8; ++i) {
            h.model.key(Qt::Key_Down);
        }
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"entry"_s);
        QCOMPARE(h.model.editText(), u"#ffffff, #b8c4d6"_s);
        reset.clear();
        h.keys({Qt::Key_Down, Qt::Key_Right});
        QCOMPARE(h.model.hint(), u"Left/Right: choose   OK: clear   Up: text field   Back: cancel"_s);
        h.model.key(Qt::Key_Return);
        // The field is empty and has the focus; nothing is saved yet.
        QCOMPARE(reset.count(), 1);
        QCOMPARE(h.model.editText(), QString());
        QCOMPARE(h.model.entryButton(), -1);
        QVERIFY(h.sent.isEmpty());
        QCOMPARE(h.model.hint(), u"Type on a keyboard   OK: on-screen keyboard   Down: Save   Back: cancel"_s);
        // Save then: the default colours.
        h.keys({Qt::Key_Down, Qt::Key_Return});
        QCOMPARE(h.methods(), QStringList{u"Reset"_s});
    }

    void testingTheConnection()
    {
        Harness h;
        h.go(0, 2);
        QCOMPARE(h.value(), u"2026.12.0"_s);
        QCOMPARE(h.model.hint(), u"OK: do it   Left or Back: sections"_s);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.methods(), QStringList{u"TestConnection"_s});
        QCOMPARE(h.sent.first().arguments, (QVariantList{QString(), QString()}));
        QVERIFY(h.model.busy());
        h.model.replied(u"TestConnection"_s, failed(u"home Assistant rejected the access token"_s));
        QVERIFY(!h.model.busy());
        QCOMPARE(h.model.message(), u"Home Assistant rejected the access token"_s);
        h.model.replied(u"TestConnection"_s, ok());
        QCOMPARE(h.model.message(), u"Home Assistant accepted the token"_s);
        Harness away(snapshot({}, state(false)));
        away.go(0, 2);
        QCOMPARE(away.value(), QString());
    }

    void tryItNow()
    {
        Harness h;
        h.go(2, 3);
        h.model.key(Qt::Key_Return);
        QCOMPARE(json(h.sent.first().arguments.value(0)).value(u"command"_s).toString(), u"activate"_s);
        h.model.replied(u"Execute"_s, ok());
        QCOMPARE(h.model.message(), u"Listening: say something"_s);
        // Refused: said, and the settings are read again.
        h.sent.clear();
        h.model.replied(u"Execute"_s, failed(u"the microphone is muted"_s));
        QCOMPARE(h.model.message(), u"The microphone is muted"_s);
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});
    }

    void destructiveActionsAskFirstAndStartOnCancel()
    {
        Harness h;
        h.go(0, 5);
        QCOMPARE(h.row().value(u"kind"_s).toString(), u"danger"_s);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"confirm"_s);
        QCOMPARE(h.model.pageTitle(), u"Forget Home Assistant?"_s);
        QVERIFY(h.model.pageHint().contains(u"Cancel is selected"_s));
        QCOMPARE(h.model.item(), 0);
        const QVariantList items = h.model.items();
        QCOMPARE(items.size(), 2);
        QCOMPARE(items.at(0).toMap().value(u"label"_s).toString(), u"Cancel"_s);
        QCOMPARE(items.at(1).toMap().value(u"label"_s).toString(), u"Forget"_s);
        QVERIFY(items.at(1).toMap().value(u"destructive"_s).toBool());
        QCOMPARE(h.model.hint(), u"Up/Down: choose   OK: confirm   Back: cancel"_s);
        QVERIFY(!h.model.key(Qt::Key_A));
        // OK straight away: cancelled.
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.model.page(), u"rows"_s);
        QVERIFY(h.sent.isEmpty());
        // Back cancels too, even after moving to Forget.
        h.keys({Qt::Key_Return, Qt::Key_Right, Qt::Key_Escape});
        QCOMPARE(h.model.page(), u"rows"_s);
        QVERIFY(h.sent.isEmpty());
        h.keys({Qt::Key_Return, Qt::Key_Down, Qt::Key_Down, Qt::Key_Left, Qt::Key_Right});
        QCOMPARE(h.model.item(), 1);
        h.model.key(Qt::Key_Return);
        QCOMPARE(h.methods(), QStringList{u"ForgetHomeAssistant"_s});
        QVERIFY(h.model.busy());
        h.sent.clear();
        h.model.replied(u"ForgetHomeAssistant"_s, ok());
        QCOMPARE(h.model.message(), u"Home Assistant is forgotten"_s);
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});

        h.go(5, 5);
        h.keys({Qt::Key_Return});
        QCOMPARE(h.model.pageTitle(), u"Reset all settings?"_s);
        QVERIFY(h.model.pageHint().contains(u"muted microphone stays muted"_s));
        QCOMPARE(h.model.items().at(1).toMap().value(u"label"_s).toString(), u"Reset all"_s);
        // A number not sent yet is dropped: everything goes back.
        h.model.setSendDelay(60000);
        h.keys({Qt::Key_Down, Qt::Key_Return});
        QCOMPARE(h.methods(), QStringList{u"Reset"_s});
        QCOMPARE(h.sent.first().arguments.value(0).toString(), u"[]"_s);
        h.model.replied(u"Reset"_s, ok({{u"settings"_s, defaults()}}));
        QCOMPARE(h.model.status().value(0).toMap().value(u"value"_s).toString(), u"1.2.3"_s);
    }

    void updatesAreShownAndStartedFromTheirSection()
    {
        Harness h;
        h.go(5, 0);
        QCOMPARE(h.model.sections().at(5).toMap().value(u"title"_s).toString(), u"Updates and reset"_s);
        // Shown only: OK does nothing, and Right is not used.
        QCOMPARE(h.row().value(u"kind"_s).toString(), u"info"_s);
        QCOMPARE(h.value(), u"1.2.3"_s);
        QCOMPARE(h.model.hint(), u"Up/Down: move   Left or Back: sections"_s);
        QVERIFY(h.model.key(Qt::Key_Return));
        QVERIFY(!h.model.key(Qt::Key_Right));
        QCOMPARE(h.model.page(), u"rows"_s);
        QVERIFY(h.sent.isEmpty());
        h.keys({Qt::Key_Down});
        QCOMPARE(h.value(), u"1.3.0"_s);
        QCOMPARE(h.row().value(u"hint"_s).toString(), u"Waiting until nothing is showing"_s);
        // The last check: when, what came of it, and what it said.
        h.keys({Qt::Key_Down});
        const QString when = QLocale().toString(QDateTime::fromString(QLatin1String(Checked), Qt::ISODate).toLocalTime(), u"d MMM HH:mm"_s);
        QCOMPARE(h.value(), when + u" · Waiting"_s);
        QCOMPARE(h.row().value(u"hint"_s).toString(), u"Plasma Assist is busy; 1.3.0 waits."_s);
        QVERIFY(h.sent.isEmpty());

        // Automatic updates: the timer, switched through the service, then read again.
        h.keys({Qt::Key_Down});
        QCOMPARE(h.value(), u"On"_s);
        h.keys({Qt::Key_Left});
        QCOMPARE(h.methods(), QStringList{u"SetAutomaticUpdates"_s});
        QCOMPARE(h.sent.first().arguments.value(0).toBool(), false);
        QCOMPARE(h.value(), u"Off"_s);
        h.sent.clear();
        h.model.replied(u"SetAutomaticUpdates"_s, ok());
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});
        h.sent.clear();
        h.keys({Qt::Key_Return});
        QCOMPARE(h.sent.first().arguments.value(0).toBool(), true);
        h.sent.clear();
        h.model.replied(u"SetAutomaticUpdates"_s, failed(u"automatic updates could not be changed (systemd)"_s));
        QCOMPARE(h.model.message(), u"Automatic updates could not be changed (systemd)"_s);
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});

        // Update now.
        h.keys({Qt::Key_Down});
        h.sent.clear();
        h.keys({Qt::Key_Return});
        QCOMPARE(h.methods(), QStringList{u"UpdateNow"_s});
        QCOMPARE(h.model.message(), u"Looking for an update…"_s);
        h.sent.clear();
        h.model.replied(u"UpdateNow"_s, ok());
        QCOMPARE(h.model.message(), u"The update has started: it installs as soon as nothing is showing"_s);
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});
        // A settings change keeps what is known of the updates.
        h.model.replied(u"Configure"_s, ok({{u"settings"_s, defaults()}}));
        h.go(5, 0);
        QCOMPARE(h.value(), u"1.2.3"_s);
    }

    void whyThereIsNoOverlayIsSaidWithTheVersion()
    {
        QJsonObject now = state();
        now[u"unavailable"_s] = QJsonObject{{u"captions"_s, u"not_installed"_s}};
        {
            Harness h(snapshot({}, now));
            h.go(5, 0);
            QCOMPARE(h.row().value(u"hint"_s).toString(), u"Plasma Assist on this TV"_s);
        }
        now[u"unavailable"_s] = QJsonObject{{u"overlay"_s, u"libQt6Core.so.6 is not installed"_s}};
        Harness h(snapshot({}, now));
        h.go(5, 0);
        QCOMPARE(h.value(), u"1.2.3"_s);
        QCOMPARE(h.row().value(u"hint"_s).toString(), u"The overlay is not running: libQt6Core.so.6 is not installed"_s);
    }

    void updatesNotKnownYet_data()
    {
        QTest::addColumn<QJsonObject>("updates");
        QTest::addColumn<QStringList>("shown");
        QTest::newRow("nothing known") << QJsonObject() << QStringList{u"Unknown"_s, u"None"_s, u"Never"_s, u"Unknown"_s};
        QJsonObject failed = updates();
        failed[u"staged"_s] = QJsonObject{{u"version"_s, u"1.3.0"_s}, {u"reason"_s, u"failed"_s}};
        failed[u"automatic"_s] = false;
        failed[u"message"_s] = QJsonValue::Null;
        const QString when = QLocale().toString(QDateTime::fromString(QLatin1String(Checked), Qt::ISODate).toLocalTime(), u"d MMM HH:mm"_s);
        for (const auto &[result, text] : {std::pair{"failed", "Failed"}, std::pair{"current", "Up to date"}, std::pair{"updated", "Updated"},
                                           std::pair{"skipped-bad", "Skipped a release that failed here"}, std::pair{"new", ""}}) {
            failed[u"result"_s] = QLatin1String(result);
            QTest::newRow(result) << failed << QStringList{u"1.2.3"_s, u"1.3.0"_s, (*text ? when + u" · "_s + QString::fromUtf8(text) : when), u"Off"_s};
        }
    }

    void updatesNotKnownYet()
    {
        QFETCH(QJsonObject, updates);
        QFETCH(QStringList, shown);
        QJsonObject reply = snapshot();
        QJsonObject result = reply.value(u"result"_s).toObject();
        result[u"updates"_s] = updates;
        reply[u"result"_s] = result;
        Harness h(reply);
        h.go(5, 0);
        for (const QString &text : shown) {
            QCOMPARE(h.value(), text);
            h.keys({Qt::Key_Down});
        }
        // What is not known says why.
        h.go(5, 0);
        const bool known = updates.contains(u"installed"_s);
        QCOMPARE(h.row().value(u"hint"_s).toString(), known ? u"Plasma Assist on this TV"_s : u"The assistant has not said which version it runs"_s);
        h.go(5, 3);
        QCOMPARE(h.row().value(u"hint"_s).toString(),
                 known ? u"Off: a new release is installed only when you choose Update now"_s : u"systemd has not said whether the update timer is on"_s);
        h.go(5, 1);
        const bool failed = updates.contains(u"staged"_s);
        QCOMPARE(h.row().value(u"hint"_s).toString(),
                 failed ? u"Could not be switched to; tried again at the next check"_s : u"A newer release waits here while something is showing"_s);
        h.keys({Qt::Key_Down});
        QCOMPARE(h.row().value(u"hint"_s).toString(), u"Every night, and each time the TV starts or wakes"_s);
    }

    void aReleaseThatWasNotInstalledIsToldAboveTheUpdates_data()
    {
        QTest::addColumn<QString>("kind");
        QTest::addColumn<QString>("label");
        const auto add = [](const char *kind, const char *reason) {
            QTest::newRow(kind) << QString::fromLatin1(kind) << u"Update to 1.3.0 was not installed"_s + QString::fromLatin1(reason);
        };
        add("programs", ": its on-screen program cannot run on this TV");
        add("build", ": its on-screen program could not be built on this TV");
        add("no-build", ": it is not made for this TV's system");
        add("download", ": it could not be downloaded");
        add("verification", ": what was downloaded is not what was released");
        add("install", ": its installer failed");
        add("services", ": the assistant could not be restarted with it");
        add("unhealthy", ": it did not work here, so the version before is back");
        // From a service that is newer than this window.
        add("something new", "");
    }

    void aReleaseThatWasNotInstalledIsToldAboveTheUpdates()
    {
        QFETCH(QString, kind);
        QFETCH(QString, label);
        Harness h(withProblem(kind));
        const QVariantMap section = h.model.sections().at(5).toMap();
        QCOMPARE(section.value(u"title"_s).toString(), u"Updates and reset"_s);
        QVERIFY(section.value(u"icon"_s).toString().startsWith(u"dialog-warning"_s));
        QVERIFY(!h.model.sections().at(4).toMap().value(u"icon"_s).toString().contains(u"warning"_s));
        h.go(5, 0);
        QCOMPARE(h.model.rows().size(), 7);
        QCOMPARE(h.row().value(u"label"_s).toString(), label);
        // What the updater recorded, with what to do about it.
        QCOMPARE(h.row().value(u"hint"_s).toString(), u"No compiler. Install one."_s);
        QVERIFY(h.row().value(u"icon"_s).toString().startsWith(u"dialog-warning"_s));
        QCOMPARE(h.value(), QString());
        // Only shown.
        QCOMPARE(h.model.hint(), u"Up/Down: move   Left or Back: sections"_s);
        QVERIFY(h.model.key(Qt::Key_Return));
        QCOMPARE(h.model.page(), u"rows"_s);
        QVERIFY(h.sent.isEmpty());
        // The rows under it work as ever.
        h.keys({Qt::Key_Down});
        QCOMPARE(h.value(), u"1.2.3"_s);
        QVERIFY(!h.row().contains(u"icon"_s));
        h.go(5, 5);
        h.keys({Qt::Key_Return});
        QCOMPARE(h.methods(), QStringList{u"UpdateNow"_s});
        h.go(5, 12);
        QCOMPARE(h.model.row(), 6);
        h.keys({Qt::Key_Return});
        QCOMPARE(h.model.pageTitle(), u"Reset all settings?"_s);
    }

    void withoutAProblemNothingIsAdded()
    {
        Harness h;
        QCOMPARE(h.model.sections().at(5).toMap().value(u"icon"_s).toString(), u"system-software-update|update-none|edit-reset"_s);
        for (const QJsonValue &nothing : {QJsonValue(), QJsonValue(u"broken"_s), QJsonValue(QJsonObject())}) {
            QJsonObject reply = withProblem(QString());
            QJsonObject result = reply[u"result"_s].toObject();
            QJsonObject updates = result[u"updates"_s].toObject();
            updates[u"problem"_s] = nothing;
            result[u"updates"_s] = updates;
            reply[u"result"_s] = result;
            h.model.replied(u"GetSettings"_s, reply);
            h.go(5, 0);
            QCOMPARE(h.model.rows().size(), 6);
            QCOMPARE(h.row().value(u"key"_s).toString(), u"installed"_s);
        }
    }

    void theFocusStaysOnItsRowWhenTheWarningComesAndGoes()
    {
        Harness h;
        const auto key = [&h] {
            return h.row().value(u"key"_s).toString();
        };
        h.go(5, 4);
        QCOMPARE(key(), u"update_now"_s);
        h.model.replied(u"UpdateNow"_s, ok());
        QVERIFY(!h.model.message().isEmpty());
        // That run ended, and did not install it.
        QJsonObject reply = withProblem(u"programs"_s);
        QJsonObject result = reply[u"result"_s].toObject();
        QJsonObject updates = result[u"updates"_s].toObject();
        updates[u"checked"_s] = u"2026-12-06T10:00:00+00:00"_s;
        result[u"updates"_s] = updates;
        reply[u"result"_s] = result;
        h.model.replied(u"GetSettings"_s, reply);
        QCOMPARE(key(), u"update_now"_s);
        QCOMPARE(h.model.row(), 5);
        QCOMPARE(h.model.message(), QString());
        // Also while another section is open.
        h.keys({Qt::Key_Escape, Qt::Key_Up});
        h.model.replied(u"GetSettings"_s, snapshot());
        QCOMPARE(h.model.row(), 0);
        h.keys({Qt::Key_Down, Qt::Key_Right});
        QCOMPARE(key(), u"update_now"_s);
        // On the warning itself when it goes: the first row.
        h.model.replied(u"GetSettings"_s, reply);
        h.go(5, 0);
        QCOMPARE(key(), u"update_problem"_s);
        h.model.replied(u"GetSettings"_s, snapshot());
        QCOMPARE(key(), u"installed"_s);
        // Who was not there yet starts on the warning.
        Harness other(reply);
        for (int i = 0; i < 5; ++i) {
            other.keys({Qt::Key_Down});
        }
        other.keys({Qt::Key_Right});
        QCOMPARE(other.row().value(u"key"_s).toString(), u"update_problem"_s);
    }

    void theMicrophoneTestRunsWhileOkIsHeld()
    {
        Harness h;
        h.go(2, 2);
        QCOMPARE(h.model.hint(), u"Hold OK: listen   Left or Back: sections"_s);
        h.model.setLevel(0.5);
        QCOMPARE(h.model.level(), 0.0);
        QSignalSpy levels(&h.model, &SettingsModel::levelChanged);
        h.model.key(Qt::Key_Return);
        QVERIFY(h.model.testing());
        QCOMPARE(h.sent.first().arguments, QVariantList{true});
        h.model.key(Qt::Key_Return, true);
        h.model.release(Qt::Key_Return, true);
        QVERIFY(h.model.testing());
        h.model.setLevel(1.7);
        QCOMPARE(h.model.level(), 1.0);
        // Still held: the service is told again before its hold runs out.
        h.sent.clear();
        QTRY_VERIFY_WITH_TIMEOUT(!h.sent.isEmpty(), 3000);
        QCOMPARE(h.sent.first().arguments, QVariantList{true});
        h.model.release(Qt::Key_Return);
        QVERIFY(!h.model.testing());
        QCOMPARE(h.sent.last().arguments, QVariantList{false});
        QCOMPARE(h.model.level(), 0.0);
        QVERIFY(levels.count() >= 3);
        // Any other key ends it too.
        h.model.key(Qt::Key_Return);
        h.model.key(Qt::Key_Up);
        QVERIFY(!h.model.testing());
        QCOMPARE(h.model.row(), 1);
        // Refused by the service: it stops and says why.
        h.model.key(Qt::Key_Down);
        h.model.key(Qt::Key_Return);
        h.model.replied(u"TestMicrophone"_s, failed(u"the microphone is muted"_s));
        QVERIFY(!h.model.testing());
        QCOMPARE(h.model.message(), u"The microphone is muted"_s);
    }

    void answersFromTheService()
    {
        Harness h;
        // A refused change: said, and what really is set is read again.
        h.model.replied(u"Configure"_s, {{u"ok"_s, false}});
        QCOMPARE(h.model.message(), u"The assistant did not answer"_s);
        QCOMPARE(h.methods(), QStringList{u"GetSettings"_s});
        // A number not sent yet stays as the person set it when the settings are read again.
        h.model.setSendDelay(60000);
        h.go(4, 2);
        h.model.key(Qt::Key_Right);
        h.model.replied(u"GetSettings"_s, snapshot());
        QCOMPARE(h.value(), u"105 %"_s);
        QCOMPARE(h.model.textScale(), 1.05);
        // Home Assistant connecting: its pipelines are asked for.
        Harness away(snapshot({}, state(false)));
        away.model.replied(u"GetSettings"_s, snapshot());
        QCOMPARE(away.methods(), QStringList{u"Pipelines"_s});
    }

    void theServiceComingAndGoing()
    {
        Harness h;
        QVERIFY(!h.model.serviceRunning());
        h.model.setServiceRunning(true);
        QCOMPARE(h.methods(), (QStringList{u"GetSettings"_s, u"Microphones"_s}));
        QCOMPARE(h.model.status().value(1).toMap().value(u"value"_s).toString(), u"Running"_s);
        h.go(2, 2);
        h.model.key(Qt::Key_Return);
        h.model.setServiceRunning(false);
        QVERIFY(!h.model.testing());
        QCOMPARE(h.model.message(), u"The assistant is not running"_s);
        QCOMPARE(h.model.status().value(0).toMap().value(u"value"_s).toString(), u"Unknown"_s);
        QCOMPARE(h.model.status().value(2).toMap().value(u"value"_s).toString(), u"Not running"_s);
        h.model.setBridgePresent(true);
        QCOMPARE(h.model.status().value(2).toMap().value(u"value"_s).toString(), u"Running"_s);
    }

    void status_data()
    {
        QTest::addColumn<QJsonObject>("now");
        QTest::addColumn<QStringList>("shown");
        const auto with = [](const QString &key, const QJsonValue &value) {
            QJsonObject s = state();
            s[key] = value;
            return s;
        };
        QTest::newRow("connected") << state() << QStringList{u"1.2.3"_s, u"Connected"_s, u"Ready"_s};
        QTest::newRow("away") << state(false) << QStringList{u"Not reachable"_s};
        QTest::newRow("not set up") << with(u"home_assistant"_s, QJsonObject{}) << QStringList{u"Not set up"_s};
        QTest::newRow("muted") << with(u"microphone"_s, QJsonObject{{u"muted"_s, true}}) << QStringList{u"Muted"_s};
        QTest::newRow("no microphone") << with(u"microphone"_s, QJsonObject{{u"available"_s, false}}) << QStringList{u"Not found"_s};
    }

    void status()
    {
        QFETCH(QJsonObject, now);
        QFETCH(QStringList, shown);
        Harness h(snapshot({}, now));
        QStringList values;
        for (const QVariant &item : h.model.status()) {
            values.append(item.toMap().value(u"value"_s).toString());
        }
        QCOMPARE(values.size(), 5);
        for (const QString &text : shown) {
            QVERIFY2(values.contains(text), qPrintable(values.join(u" | "_s)));
        }
    }
};

QTEST_GUILESS_MAIN(TestSettingsModel)
#include "tst_settingsmodel.moc"
