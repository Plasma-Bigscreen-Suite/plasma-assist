#pragma once

#include <QJsonObject>
#include <QString>
#include <QStringList>

class QGuiApplication;
class QQuickView;
class SettingsModel;
class Look;

// The settings window: an ordinary full-screen window (not a layer surface) for the remote.
// Loads Settings.qml from `root` with the model and the look. False, with the QML errors, when the
// view cannot be used.
bool loadSettingsView(QQuickView &view, SettingsModel *model, Look *look, const QString &root, QString *errors);

// What --screenshot shows: a made-up service, set up and connected.
QJsonObject demoSettings();

// Renders every page at 1920x1080 into `directory` as NN-name.png, driving the model with keys as
// the remote would. The names it wrote, or empty when one could not be written.
QStringList screenshots(QQuickView &view, SettingsModel &model, const QString &directory);

// The whole program after QGuiApplication exists: 0 on a clean exit, 1 when the view cannot be
// loaded or a screenshot cannot be written, 2 for a bad command line.
int runSettings(QGuiApplication &app, const QStringList &arguments, const QString &root = QStringLiteral("qrc:/plasma-assist/qml/"));
