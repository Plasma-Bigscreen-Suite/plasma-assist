#pragma once

#include "core/appearance.h"
#include "core/film.h"

#include <QQuickView>
#include <QStringList>
#include <QTimer>
#include <memory>
#include <optional>

class AssistModel;
class DisplayClient;
class FilmView;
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
    // The desktop is not visible: nothing is shown until `returnToDesktop`.
    void leaveDesktop();
    // Show what the model says again, sized for `screen`, which may be another than before. Does
    // nothing unless the desktop was left, or while there is no screen yet.
    void returnToDesktop(QSize screen);

    QQuickView &main() { return *m_main; }
    QQuickView &dot() { return *m_dot; }

private:
    void prepare(QQuickView &view);
    void place(QSize screen);
    void showMain();
    void showDot();

    AssistModel *m_model;
    AppearanceObject *m_appearance;
    bool m_shaderAvailable;
    QString m_root;
    std::unique_ptr<QQuickView> m_main;
    std::unique_ptr<QQuickView> m_dot;
    QTimer m_hide;
    bool m_onDesktop = true;
};

// Where the overlay is shown: on the desktop, or, while a film has the television to itself, in the
// film's picture if it takes images, and else nowhere (the turn goes on without it). Without the
// service org.bigscreen.ExclusiveDisplay that is always the desktop.
class Stage : public QObject
{
    Q_OBJECT

public:
    Stage(OverlayViews *views, DisplayClient *display, AssistModel *model, const Appearance &appearance, bool shaderAvailable, const QString &root);
    ~Stage() override;

private:
    void choose();
    void returnToDesktop();

    OverlayViews *m_views;
    DisplayClient *m_display;
    AssistModel *m_model;
    Appearance m_appearance;
    bool m_shaderAvailable;
    QString m_root;
    std::optional<FilmInfo> m_film;
    std::unique_ptr<FilmView> m_filmView;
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
