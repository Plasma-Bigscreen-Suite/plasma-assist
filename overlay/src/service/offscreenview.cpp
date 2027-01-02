#include "service/offscreenview.h"

#include <QOffscreenSurface>
#include <QOpenGLContext>
#include <QOpenGLFunctions>
#include <QQmlComponent>
#include <QQuickGraphicsDevice>
#include <QQuickRenderTarget>

OffscreenView::OffscreenView(QSize pixels, QSize logical, qreal scale)
    : m_pixels(pixels)
    , m_logical(logical)
    , m_scale(scale)
    , m_control(std::make_unique<QQuickRenderControl>())
    , m_window(std::make_unique<QQuickWindow>(m_control.get()))
{
    // Known only once a window exists.
    m_software = QQuickWindow::sceneGraphBackend() == QLatin1String("software");
    m_window->setColor(Qt::transparent);
    m_window->setGeometry(QRect(QPoint(0, 0), m_logical));
    m_window->contentItem()->setSize(QSizeF(m_logical));
    connect(m_control.get(), &QQuickRenderControl::sceneChanged, this, &OffscreenView::changed);
    connect(m_control.get(), &QQuickRenderControl::renderRequested, this, &OffscreenView::changed);
}

OffscreenView::~OffscreenView()
{
    m_control->disconnect(this); // the scene changes as it goes, and nobody is left to draw it
    if (m_context) {
        m_context->makeCurrent(m_surface.get());
    }
    // In this order: the scene graph goes while its context is current.
    m_root.reset();
    m_control.reset();
    m_window.reset();
    if (m_texture) {
        m_context->functions()->glDeleteFramebuffers(1, &m_framebuffer);
        m_context->functions()->glDeleteTextures(1, &m_texture);
        m_context->doneCurrent();
    }
}

bool OffscreenView::load(const QUrl &view, const QVariantMap &properties)
{
    QQuickRenderTarget target;
    if (m_software) {
        m_image = QImage(m_pixels, QImage::Format_ARGB32_Premultiplied);
        m_image.setDevicePixelRatio(m_scale);
        m_image.fill(Qt::transparent);
        target = QQuickRenderTarget::fromPaintDevice(&m_image);
    } else if (startOpenGl()) {
        target = QQuickRenderTarget::fromOpenGLTexture(m_texture, m_pixels);
        target.setMirrorVertically(true); // the first row is the top one
    }
    target.setDevicePixelRatio(m_scale);
    m_window->setRenderTarget(target);

    QQmlComponent component(&m_engine, view);
    // Its size from the start: nothing may move to its place from where it would be without one.
    QVariantMap sized = properties;
    sized.insert(QStringLiteral("width"), m_logical.width());
    sized.insert(QStringLiteral("height"), m_logical.height());
    QObject *made = target.isNull() || !component.isReady() ? nullptr : component.createWithInitialProperties(sized);
    m_root.reset(qobject_cast<QQuickItem *>(made));
    if (!m_root) {
        qWarning("no picture of %s can be drawn: %s", qPrintable(view.fileName()),
                 qPrintable(target.isNull() ? QStringLiteral("no OpenGL") : component.errorString()));
        delete made;
        return false;
    }
    m_root->setParentItem(m_window->contentItem());
    return true;
}

bool OffscreenView::startOpenGl()
{
    m_context = std::make_unique<QOpenGLContext>();
    m_surface = std::make_unique<QOffscreenSurface>();
    const bool created = m_context->create();
    m_surface->setFormat(m_context->format());
    m_surface->create();
    m_window->setGraphicsDevice(QQuickGraphicsDevice::fromOpenGLContext(m_context.get()));
    const bool started = created && m_context->makeCurrent(m_surface.get()) && m_control->initialize();
    if (started) {
        QOpenGLFunctions *gl = m_context->functions();
        gl->glGenTextures(1, &m_texture);
        gl->glBindTexture(GL_TEXTURE_2D, m_texture);
        gl->glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
        gl->glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        gl->glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, m_pixels.width(), m_pixels.height(), 0, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
        gl->glGenFramebuffers(1, &m_framebuffer);
        gl->glBindFramebuffer(GL_FRAMEBUFFER, m_framebuffer);
        gl->glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, m_texture, 0);
        gl->glBindFramebuffer(GL_FRAMEBUFFER, 0);
    }
    return started;
}

void OffscreenView::render()
{
    if (m_context) {
        m_context->makeCurrent(m_surface.get());
    }
    m_control->polishItems();
    if (!m_software) { // it has no frames
        m_control->beginFrame();
    }
    m_control->sync();
    m_control->render();
    if (!m_software) {
        m_control->endFrame();
    }
}

QImage OffscreenView::read(const QRect &pixels)
{
    if (m_software) {
        QImage part = m_image.copy(pixels).convertToFormat(QImage::Format_RGBA8888_Premultiplied);
        part.setDevicePixelRatio(1);
        return part;
    }
    QImage part(pixels.size(), QImage::Format_RGBA8888_Premultiplied);
    m_context->makeCurrent(m_surface.get());
    QOpenGLFunctions *gl = m_context->functions();
    gl->glBindFramebuffer(GL_FRAMEBUFFER, m_framebuffer);
    gl->glReadPixels(pixels.x(), pixels.y(), pixels.width(), pixels.height(), GL_RGBA, GL_UNSIGNED_BYTE, part.bits());
    gl->glBindFramebuffer(GL_FRAMEBUFFER, 0);
    return part;
}
