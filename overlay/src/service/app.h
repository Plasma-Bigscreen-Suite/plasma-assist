#pragma once

#include "core/appearance.h"

#include <QQuickView>
#include <QStringList>
#include <QTimer>
#include <memory>
#include <optional>

class AssistModel;
class QGuiApplication;

struct Options {
    bool demo = false;
    bool selfTest = false;
    bool version = false;
    int exitAfterMs = -1;
    Appearance appearance;

    // From the command line; empty with `error` set when it cannot be used.
    static std::optional<Options> parse(const QStringList &arguments, QString *error);
};

// The two surfaces: the full-screen glow, captions and answer, and the microphone dot. Each is shown
// exactly when the model says so.
class OverlayViews
{
public:
    // `root` is where Overlay.qml and MicDot.qml are (the views built into the program by default).
    OverlayViews(AssistModel *model, AppearanceObject *appearance, bool shaderAvailable, const QString &root = QStringLiteral("qrc:/plasma-assist/qml/"));

    // Load both views. False, with the QML errors in `errors`, when either cannot be used.
    bool load(QString *errors);
    // Show and hide the surfaces as the model changes, sized for `screen`.
    void follow(QSize screen);

    QQuickView &main() { return *m_main; }
    QQuickView &dot() { return *m_dot; }

private:
    void prepare(QQuickView &view);

    AssistModel *m_model;
    AppearanceObject *m_appearance;
    bool m_shaderAvailable;
    QString m_root;
    std::unique_ptr<QQuickView> m_main;
    std::unique_ptr<QQuickView> m_dot;
    QTimer m_hide;
};

// SIGTERM (systemd, or the service closing the settings window) and SIGINT quit the event loop, so
// the program ends through its normal exit path.
void quitOnSignals(QGuiApplication &app);

// What the program answers before QGuiApplication exists, as there may be no display to start one
// on (Qt aborts then): the version (0) and a bad command line (2, said on stderr). Nothing when the
// command line asks for the views.
std::optional<int> answerWithoutWindows(const QStringList &arguments);

// The whole program after QGuiApplication exists, for a command line answerWithoutWindows did not
// answer: 0 on a clean exit, 1 when the views cannot be loaded.
int runOverlay(QGuiApplication &app, const QStringList &arguments, const QString &root = QStringLiteral("qrc:/plasma-assist/qml/"));
