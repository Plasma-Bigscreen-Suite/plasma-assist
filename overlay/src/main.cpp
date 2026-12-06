#include "service/app.h"

#include <QGuiApplication>

int main(int argc, char *argv[])
{
    // The version and a bad command line are answered before Qt looks for a display: where there
    // is none (the release build asks for the version in a container), it would abort.
    QStringList arguments;
    for (int i = 0; i < argc; ++i) {
        arguments.append(QString::fromLocal8Bit(argv[i]));
    }
    if (const auto answer = answerWithoutWindows(arguments)) {
        return *answer;
    }
    // Each window becomes a layer-shell surface through LayerShellQt::Window::get (layerwindow.cpp),
    // which needs no global switch since LayerShellQt 6.6.
    QGuiApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("plasma-assist-overlay"));
    app.setApplicationVersion(QStringLiteral(ASSIST_VERSION));
    app.setQuitOnLastWindowClosed(false);
    return runOverlay(app, app.arguments());
}
