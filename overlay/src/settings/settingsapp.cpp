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
#include <QJsonArray>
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
    for (const QQmlError &error : view.errors()) {
        errors->append(error.toString() + QLatin1Char('\n'));
    }
    return errors->isEmpty();
}

QJsonObject demoSettings()
{
    const QJsonObject settings{
        {u"colors"_s, QJsonArray{u"#3d7bff"_s, u"#8f5bff"_s, u"#ff5fa2"_s, u"#35d0ba"_s}},
        {u"intensity"_s, 0.8},
        {u"text_scale"_s, 1.0},
        {u"motion"_s, u"full"_s},
        {u"overscan"_s, 0.05},
        {u"captions"_s, true},
        {u"listen_timeout"_s, 15.0},
        {u"response_timeout"_s, 30.0},
        {u"conversation_window"_s, 300.0},
        {u"pipeline"_s, QJsonValue::Null},
        {u"tts"_s, true},
        {u"microphone"_s, QJsonValue::Null},
        {u"muted"_s, false},
        {u"preroll_ms"_s, 1500},
        {u"wake_word_enabled"_s, true},
        {u"wake_word_mode"_s, u"local"_s},
        {u"wake_word_model"_s, u"okay_nabu"_s},
        {u"wake_word_lead_ms"_s, 200},
        {u"ducking"_s, true},
        {u"ducking_level"_s, 0.3},
    };
    QJsonObject defaults = settings;
    defaults[u"wake_word_enabled"_s] = false;
    const QJsonObject state{
        {u"version"_s, QStringLiteral(ASSIST_VERSION)},
        {u"state"_s, u"idle"_s},
        {u"wake_word"_s, QJsonObject{{u"enabled"_s, true}, {u"mode"_s, u"local"_s}, {u"phrases"_s, QJsonArray{u"Okay Nabu"_s}}}},
        {u"microphone"_s, QJsonObject{{u"available"_s, true}, {u"muted"_s, false}}},
        {u"home_assistant"_s, QJsonObject{{u"configured"_s, true}, {u"connected"_s, true}}},
        {u"last_outcome"_s, u"done"_s},
    };
    return {{u"ok"_s, true},
            {u"result"_s,
             QJsonObject{{u"settings"_s, settings},
                         {u"defaults"_s, defaults},
                         {u"state"_s, state},
                         {u"home_assistant"_s,
                          QJsonObject{{u"address"_s, u"https://homeassistant.local:8123"_s}, {u"token_saved"_s, true}, {u"version"_s, u"2026.12.0"_s}}}}}};
}

QStringList screenshots(QQuickView &view, SettingsModel &model, const QString &directory)
{
    QDir().mkpath(directory);
    view.resize(1920, 1080);
    view.show();
    QStringList written;
    const auto shot = [&](const QString &name) {
        settle(400);
        const QString file = u"%1/%2-%3.png"_s.arg(directory).arg(written.size() + 1, 2, 10, QLatin1Char('0')).arg(name);
        if (view.grabWindow().save(file)) {
            written.append(file);
        }
    };
    const auto keys = [&](std::initializer_list<int> list) {
        for (int key : list) {
            model.press(key);
        }
    };
    model.replied(
        u"Pipelines"_s,
        {{u"ok"_s, true},
         {u"result"_s,
          QJsonObject{
              {u"pipelines"_s, QJsonArray{QJsonObject{{u"id"_s, u"p1"_s}, {u"name"_s, u"Home"_s}}, QJsonObject{{u"id"_s, u"p2"_s}, {u"name"_s, u"Kitchen"_s}}}},
              {u"preferred"_s, u"p1"_s}}}});
    model.replied(u"Microphones"_s,
                  {{u"ok"_s, true},
                   {u"result"_s, QJsonObject{{u"microphones"_s, QJsonArray{QJsonObject{{u"name"_s, u"usb"_s}, {u"description"_s, u"USB microphone"_s}}}}}}});
    model.setServiceRunning(true);
    model.setBridgePresent(true);
    model.replied(u"GetSettings"_s, demoSettings());
    shot(u"home-assistant"_s);
    keys({Qt::Key_Escape, Qt::Key_Down});
    shot(u"sections"_s);
    keys({Qt::Key_Right});
    shot(u"wake-word"_s);
    keys({Qt::Key_Return});
    shot(u"wake-word-choices"_s);
    keys({Qt::Key_Escape, Qt::Key_Escape, Qt::Key_Down, Qt::Key_Right, Qt::Key_Down, Qt::Key_Down, Qt::Key_Return});
    model.setLevel(0.6);
    shot(u"microphone-test"_s);
    model.release(Qt::Key_Return);
    keys({Qt::Key_Escape, Qt::Key_Down, Qt::Key_Right});
    shot(u"listening"_s);
    keys({Qt::Key_Escape, Qt::Key_Down, Qt::Key_Right, Qt::Key_Down, Qt::Key_Down});
    shot(u"look"_s);
    keys({Qt::Key_Escape, Qt::Key_Down, Qt::Key_Right});
    shot(u"reset"_s);
    keys({Qt::Key_Return});
    shot(u"reset-confirm"_s);
    keys({Qt::Key_Escape, Qt::Key_Escape, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Up, Qt::Key_Right, Qt::Key_Return});
    shot(u"address-editor"_s);
    keys({Qt::Key_Escape, Qt::Key_Down, Qt::Key_Return});
    if (auto *entry = view.rootObject()->findChild<QQuickItem *>(u"settingsEntry"_s)) {
        entry->setProperty("text", u"eyJhbGciOiJIUzI1NiJ9.demo"_s);
    }
    shot(u"token-editor"_s);
    keys({Qt::Key_Escape, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Down, Qt::Key_Return});
    shot(u"forget-confirm"_s);
    return written.size() == 12 ? written : QStringList();
}

int runSettings(QGuiApplication &app, const QStringList &arguments, const QString &root)
{
    QCommandLineParser parser;
    const QCommandLineOption selfTest(u"self-test"_s, u"Load the view, show nothing, exit 0 when it works."_s);
    const QCommandLineOption version(u"version"_s, u"Print the version."_s);
    const QCommandLineOption screenshot(u"screenshot"_s, u"Render every page into this folder (offscreen) and exit."_s, u"folder"_s);
    parser.addOptions({selfTest, version, screenshot});
    if (!parser.parse(arguments) || !parser.positionalArguments().isEmpty()) {
        std::fprintf(
            stderr, "plasma-assist-settings: %s\n",
            qPrintable(parser.positionalArguments().isEmpty() ? parser.errorText() : u"unexpected argument: "_s + parser.positionalArguments().first()));
        return 2;
    }
    if (parser.isSet(version)) {
        std::printf("%s\n", ASSIST_VERSION);
        return 0;
    }
    SettingsModel model;
    Look look;
    QQuickView view;
    QString errors;
    if (!loadSettingsView(view, &model, &look, root, &errors)) {
        std::fprintf(stderr, "plasma-assist-settings: the view cannot be loaded:\n%s", qPrintable(errors));
        return 1;
    }
    if (parser.isSet(selfTest)) {
        std::printf("plasma-assist-settings %s: the view loads\n", ASSIST_VERSION);
        return 0;
    }
    if (parser.isSet(screenshot)) {
        const QStringList written = screenshots(view, model, parser.value(screenshot));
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
