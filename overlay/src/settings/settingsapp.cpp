#include "settings/settingsapp.h"

#include "core/settingsmodel.h"
#include "service/app.h"
#include "settings/look.h"
#include "settings/settingsclient.h"

#include <QCommandLineParser>
#include <QDBusConnection>
#include <QDir>
#include <QEventLoop>
#include <QGuiApplication>
#include <QImage>
#include <QInputMethod>
#include <QJsonArray>
#include <QJsonDocument>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickView>
#include <QTimer>
#include <cstdio>

namespace
{
using namespace Qt::StringLiterals;

void settle(int ms)
{
    QEventLoop loop;
    QTimer::singleShot(ms, &loop, &QEventLoop::quit);
    loop.exec();
}
}

bool loadSettingsView(QQuickView &view, SettingsModel *model, Look *look, const QString &root, QString *errors)
{
    view.engine()->addImageProvider(u"icon"_s, new IconProvider);
    view.setTitle(u"Assist Settings"_s);
    view.setColor(Qt::transparent);
    view.setResizeMode(QQuickView::SizeRootObjectToView);
    view.setInitialProperties({{u"settings"_s, QVariant::fromValue<QObject *>(model)}, {u"look"_s, QVariant::fromValue<QObject *>(look)}});
    view.setSource(QUrl(root + u"Settings.qml"_s));
    // The on-screen keyboard: shown and hidden as the model asks (OK on the text field, never the
    // focus alone), closed by its own key, and the part of the window it covers.
    QInputMethod *inputMethod = QGuiApplication::inputMethod();
    QObject::connect(model, &SettingsModel::keyboardRequested, inputMethod, [inputMethod](bool shown) {
        if (shown) {
            inputMethod->show();
        } else {
            inputMethod->hide();
        }
    });
    QObject::connect(inputMethod, &QInputMethod::visibleChanged, model, [model, inputMethod] {
        if (!inputMethod->isVisible()) {
            model->keyboardHidden();
        }
    });
    QObject::connect(inputMethod, &QInputMethod::keyboardRectangleChanged, model, [model, inputMethod] {
        model->setKeyboardRect(inputMethod->keyboardRectangle());
    });
    for (const QQmlError &error : view.errors()) {
        errors->append(error.toString() + QLatin1Char('\n'));
    }
    return errors->isEmpty();
}

QJsonObject demoSettings()
{
    QJsonObject reply = QJsonDocument::fromJson(R"({"ok": true, "result": {
        "settings": {"colors": ["#3d7bff", "#8f5bff", "#ff5fa2", "#35d0ba"], "intensity": 0.8, "text_scale": 1.0,
                     "motion": "full", "overscan": 0.05, "captions": true, "listen_timeout": 15.0,
                     "response_timeout": 30.0, "conversation_window": 300.0, "follow_up": "press", "reply_window": 30.0, "pipeline": null, "tts": true,
                     "microphone": null, "muted": false, "preroll_ms": 1500, "wake_word_enabled": true,
                     "wake_word_mode": "local", "wake_word_model": "okay_nabu", "wake_word_lead_ms": 200,
                     "ducking": true, "ducking_level": 0.3, "pause_playback": true},
        "state": {"state": "idle", "last_outcome": "done",
                  "wake_word": {"enabled": true, "mode": "local", "phrases": ["Okay Nabu"]},
                  "microphone": {"available": true, "muted": false},
                  "home_assistant": {"configured": true, "connected": true}},
        "home_assistant": {"address": "https://homeassistant.local:8123", "token_saved": true, "version": "2026.12.0"},
        "updates": {"staged": {"version": "0.3.0", "reason": "busy"}, "checked": "2026-12-06T04:41:00+00:00",
                    "result": "deferred", "message": "Plasma Assist is busy; 0.3.0 waits.", "automatic": true}}})")
                            .object();
    QJsonObject result = reply[u"result"_s].toObject();
    QJsonObject defaults = result[u"settings"_s].toObject();
    defaults[u"wake_word_enabled"_s] = false;
    result[u"defaults"_s] = defaults;
    QJsonObject state = result[u"state"_s].toObject();
    state[u"version"_s] = QStringLiteral(ASSIST_VERSION);
    result[u"state"_s] = state;
    QJsonObject updates = result[u"updates"_s].toObject();
    updates[u"installed"_s] = QStringLiteral(ASSIST_VERSION);
    result[u"updates"_s] = updates;
    reply[u"result"_s] = result;
    return reply;
}

QStringList screenshots(QQuickView &view, SettingsModel &model, const QString &directory)
{
    QDir().mkpath(directory);
    view.resize(1920, 1080);
    view.show();
    QStringList written;
    int asked = 0;
    const auto shot = [&](const QString &name) {
        ++asked;
        settle(400);
        const QString file = u"%1/%2-%3.png"_s.arg(directory).arg(written.size() + 1, 2, 10, QLatin1Char('0')).arg(name);
        if (view.grabWindow().save(file)) {
            written.append(file);
        }
    };
    const auto keys = [&](std::initializer_list<int> list) {
        for (int key : list) {
            model.key(key);
        }
    };
    model.replied(u"Pipelines"_s,
                  QJsonDocument::fromJson(R"({"ok": true, "result": {"preferred": "p1",
        "pipelines": [{"id": "p1", "name": "Home"}, {"id": "p2", "name": "Kitchen"}]}})")
                      .object());
    model.replied(u"Microphones"_s,
                  QJsonDocument::fromJson(R"({"ok": true, "result": {
        "microphones": [{"name": "usb", "description": "USB microphone"}]}})")
                      .object());
    model.setServiceRunning(true);
    model.setBridgePresent(true);
    model.replied(u"GetSettings"_s, demoSettings());
    const int Up = Qt::Key_Up, Down = Qt::Key_Down, Right = Qt::Key_Right, Ok = Qt::Key_Return, Back = Qt::Key_Escape;
    shot(u"sections"_s);
    keys({Right});
    shot(u"home-assistant"_s);
    keys({Down, Down, Down, Ok});
    shot(u"voice-assistant-choices"_s);
    keys({Back, Back, Down, Right});
    shot(u"wake-word"_s);
    keys({Ok});
    shot(u"wake-word-choices"_s);
    keys({Back, Back, Down, Right, Down, Down, Ok});
    model.setLevel(0.6);
    shot(u"microphone-test"_s);
    model.release(Ok);
    keys({Back, Down, Right});
    shot(u"listening"_s);
    keys({Back, Down, Right});
    shot(u"look"_s);
    keys({Ok});
    shot(u"colour-choices"_s);
    keys({Back, Back, Up, Up, Up, Up, Right, Up, Up, Up, Ok});
    shot(u"address-entry"_s);
    keys({Down});
    shot(u"address-entry-buttons"_s);
    keys({Back, Down, Ok});
    if (auto *entry = view.rootObject()->findChild<QQuickItem *>(u"settingsEntry"_s)) {
        entry->setProperty("text", u"eyJhbGciOiJIUzI1NiJ9.demo"_s);
    }
    shot(u"token-entry"_s);
    keys({Back, Down, Down, Down, Down, Ok});
    shot(u"forget-confirm"_s);
    keys({Back, Back, Down, Down, Down, Down, Down, Right});
    shot(u"updates"_s);
    keys({Down, Down, Down, Down, Down, Ok});
    shot(u"reset-confirm"_s);
    return written.size() == asked ? written : QStringList();
}

namespace
{
// The program's options, on `parser`; true when the command line can be used.
bool parseSettingsOptions(QCommandLineParser &parser, const QStringList &arguments)
{
    parser.addOption(QCommandLineOption(u"self-test"_s, u"Load the view, show nothing, exit 0 when it works."_s));
    parser.addOption(QCommandLineOption(u"version"_s, u"Print the version."_s));
    parser.addOption(QCommandLineOption(u"screenshot"_s, u"Render every page into this folder (offscreen) and exit."_s, u"folder"_s));
    return parser.parse(arguments) && parser.positionalArguments().isEmpty();
}
}

std::optional<int> answerSettingsWithoutWindows(const QStringList &arguments)
{
    QCommandLineParser parser;
    if (!parseSettingsOptions(parser, arguments)) {
        std::fprintf(
            stderr, "plasma-assist-settings: %s\n",
            qPrintable(parser.positionalArguments().isEmpty() ? parser.errorText() : u"unexpected argument: "_s + parser.positionalArguments().first()));
        return 2;
    }
    if (parser.isSet(u"version"_s)) {
        std::printf("%s\n", ASSIST_VERSION);
        return 0;
    }
    return std::nullopt;
}

int runSettings(QGuiApplication &app, const QStringList &arguments, const QString &root)
{
    if (const auto answer = answerSettingsWithoutWindows(arguments)) {
        return *answer;
    }
    QCommandLineParser parser;
    parseSettingsOptions(parser, arguments);
    SettingsModel model;
    Look look;
    QQuickView view;
    QString errors;
    if (!loadSettingsView(view, &model, &look, root, &errors)) {
        std::fprintf(stderr, "plasma-assist-settings: the view cannot be loaded:\n%s", qPrintable(errors));
        return 1;
    }
    if (parser.isSet(u"self-test"_s)) {
        std::printf("plasma-assist-settings %s: the view loads\n", ASSIST_VERSION);
        return 0;
    }
    if (parser.isSet(u"screenshot"_s)) {
        const QStringList written = screenshots(view, model, parser.value(u"screenshot"_s));
        for (const QString &file : written) {
            std::printf("%s\n", qPrintable(file));
        }
        return written.isEmpty() ? 1 : 0;
    }
    quitOnSignals(app);
    SettingsClient client(QDBusConnection::sessionBus(), &model);
    // Closing from inside a key handler of the view: the program ends once the handler is done.
    QObject::connect(&model, &SettingsModel::closeRequested, &app, &QGuiApplication::quit, Qt::QueuedConnection);
    QObject::connect(&client, &SettingsClient::raiseRequested, &view, [&view] {
        view.raise();
        view.requestActivate();
    });
    view.showFullScreen();
    view.requestActivate();
    return app.exec();
}
