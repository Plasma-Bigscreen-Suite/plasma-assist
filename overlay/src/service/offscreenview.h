#pragma once

#include <QImage>
#include <QObject>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickRenderControl>
#include <QQuickWindow>
#include <QSize>
#include <QVariantMap>
#include <memory>

class QOffscreenSurface;
class QOpenGLContext;

// One of the program's views, drawn by the same Qt Quick as its window but into a picture, without
// any window or screen: while a film has the television, the desktop has none. Uses OpenGL, or the
// software renderer where that is what Qt Quick runs on.
class OffscreenView : public QObject
{
    Q_OBJECT

public:
    // `pixels` large, laid out as `logical` at `scale` pixels to a unit.
    OffscreenView(QSize pixels, QSize logical, qreal scale);
    ~OffscreenView() override;

    // False, with a message logged, when there are no graphics or the view cannot be used.
    bool load(const QUrl &view, const QVariantMap &properties);
    QQuickItem *root() const { return m_root.get(); }

    // Draw the view as it is now.
    void render();
    // A part of what was drawn last: R G B A bytes, premultiplied, rows without padding.
    void read(const QRect &pixels, QImage *into);

Q_SIGNALS:
    // What was drawn last is out of date.
    void changed();

private:
    bool startOpenGl();

    QSize m_pixels;
    QSize m_logical;
    qreal m_scale;
    bool m_software;
    QImage m_image; // the picture, with the software renderer
    std::unique_ptr<QOpenGLContext> m_context;
    std::unique_ptr<QOffscreenSurface> m_surface;
    unsigned int m_texture = 0; // the picture, with OpenGL
    unsigned int m_framebuffer = 0; // to read it through
    QQmlEngine m_engine;
    std::unique_ptr<QQuickRenderControl> m_control;
    std::unique_ptr<QQuickWindow> m_window;
    std::unique_ptr<QQuickItem> m_root;
};
