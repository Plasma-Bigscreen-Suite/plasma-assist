#include "service/app.h"

#include <QGuiApplication>

int main(int argc, char *argv[])
{
    // Each window becomes a layer-shell surface through LayerShellQt::Window::get (layerwindow.cpp),
    // which needs no global switch since LayerShellQt 6.6.
    QGuiApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("plasma-assist-overlay"));
    app.setApplicationVersion(QStringLiteral(ASSIST_VERSION));
    app.setQuitOnLastWindowClosed(false);
    return runOverlay(app, app.arguments());
}
