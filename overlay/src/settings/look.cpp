#include "settings/look.h"

#include <QDir>
#include <QGuiApplication>
#include <QIcon>
#include <QPainter>
#include <QPalette>
#include <cmath>

namespace
{
const QColor Backdrop(0x10, 0x14, 0x1b);
const QColor Breeze(0x3d, 0xae, 0xe9);

qreal luminance(const QColor &colour)
{
    const auto channel = [](qreal value) {
        return value <= 0.03928 ? value / 12.92 : std::pow((value + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * channel(colour.redF()) + 0.7152 * channel(colour.greenF()) + 0.0722 * channel(colour.blueF());
}
}

Look::Look(QObject *parent)
    : QObject(parent)
    , m_accent(accentFor(QGuiApplication::palette().color(QPalette::Highlight)))
    , m_font(QGuiApplication::font().family())
{
}

qreal Look::contrast(const QColor &a, const QColor &b)
{
    const qreal one = luminance(a) + 0.05;
    const qreal two = luminance(b) + 0.05;
    return std::max(one, two) / std::min(one, two);
}

QColor Look::accentFor(const QColor &wanted)
{
    return wanted.isValid() && contrast(wanted, Backdrop) >= 3 ? wanted : Breeze;
}

IconProvider::IconProvider()
    : QQuickImageProvider(QQuickImageProvider::Pixmap)
{
    // Without a platform theme (another desktop, or none) Plasma's own icons are still found.
    if (QIcon::themeName().isEmpty() || QIcon::themeName() == QLatin1String("hicolor")) {
        QIcon::setThemeName(QStringLiteral("breeze-dark"));
    }
}

QPixmap IconProvider::requestPixmap(const QString &id, QSize *size, const QSize &requestedSize)
{
    // Before the window has its size the view asks for 0x0.
    const QSize wanted = requestedSize.isEmpty() ? QSize(64, 64) : requestedSize;
    *size = wanted;
    for (const QString &name : id.split(QLatin1Char('|'))) {
        const QIcon icon = QIcon::fromTheme(name);
        if (!icon.isNull()) {
            return icon.pixmap(wanted);
        }
    }
    QPixmap ring(wanted);
    ring.fill(Qt::transparent);
    QPainter painter(&ring);
    painter.setRenderHint(QPainter::Antialiasing);
    const qreal width = wanted.height() / 8.0;
    painter.setPen(QPen(Qt::white, width));
    painter.drawEllipse(QRectF(QPointF(0, 0), wanted).adjusted(width, width, -width, -width));
    return ring;
}
