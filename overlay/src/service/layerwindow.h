#pragma once

#include <QtGlobal>

class QWindow;

enum class LayerRole {
    Fullscreen, // the glow, captions and answer: the whole screen, above everything
    Dot, // the small microphone dot in the bottom-right corner
};

// Make `window` a layer-shell surface that never takes keyboard focus, never activates, reserves
// no space and lets every click and key through. Call before the window is shown.
void configureLayer(QWindow *window, LayerRole role, qreal scale = 1.0, int margin = 0);
