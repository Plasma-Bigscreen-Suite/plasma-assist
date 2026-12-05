#include "service/layerwindow.h"

#include <LayerShellQt/Window>
#include <QMargins>
#include <QSize>
#include <QWindow>

using LayerShellQt::Window;

void configureLayer(QWindow *window, LayerRole role, qreal scale, int margin)
{
    // No input at all: the empty input region comes from WindowTransparentForInput.
    window->setFlags(window->flags() | Qt::WindowTransparentForInput | Qt::WindowDoesNotAcceptFocus | Qt::FramelessWindowHint);
    Window *layer = Window::get(window);
    layer->setLayer(Window::LayerOverlay);
    layer->setExclusiveZone(-1); // above panels, reserving nothing
    layer->setKeyboardInteractivity(Window::KeyboardInteractivityNone);
    layer->setActivateOnShow(false);
    layer->setScope(QStringLiteral("plasma-assist"));
    if (role == LayerRole::Fullscreen) {
        layer->setAnchors(Window::Anchors(Window::AnchorTop | Window::AnchorBottom | Window::AnchorLeft | Window::AnchorRight));
        return;
    }
    layer->setAnchors(Window::Anchors(Window::AnchorBottom | Window::AnchorRight));
    layer->setMargins(QMargins(0, 0, margin, margin));
    const int side = qRound(48 * scale);
    layer->setDesiredSize(QSize(side, side));
    window->resize(side, side);
}
