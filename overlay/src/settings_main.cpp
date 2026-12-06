#include "settings/settingsapp.h"

#include <QGuiApplication>
#include <QQuickWindow>

int main(int argc, char *argv[])
{
    // The version and a bad command line are answered before Qt looks for a display: where there
    // is none it would abort.
    QStringList arguments;
    for (int i = 0; i < argc; ++i) {
        arguments.append(QString::fromLocal8Bit(argv[i]));
    }
    if (const auto answer = answerSettingsWithoutWindows(arguments)) {
        return *answer;
    }
    for (int i = 1; i < argc; ++i) {
        if (qstrncmp(argv[i], "--screenshot", 12) == 0) {
            // Screenshots never reach a real display, and need no graphics card.
            qputenv("QT_QPA_PLATFORM", "offscreen");
            QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
        }
    }
    QGuiApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("plasma-assist-settings"));
    app.setApplicationVersion(QStringLiteral(ASSIST_VERSION));
    // The launcher's entry: its name and icon in the task switcher.
    app.setDesktopFileName(QStringLiteral("plasma-assist-settings"));
    return runSettings(app, app.arguments());
}
