#pragma once

#include <QColor>
#include <QObject>
#include <QQuickImageProvider>
#include <QString>

// The settings window's colours and font: Plasma's accent colour and font where the platform gives
// them, on a dark, dimmed backdrop whose contrast is fixed here (white text, at least 4.5:1).
class Look : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QColor accent READ accent CONSTANT)
    Q_PROPERTY(QString font READ font CONSTANT)

public:
    explicit Look(QObject *parent = nullptr);

    QColor accent() const { return m_accent; }
    QString font() const { return m_font; }

    // WCAG contrast ratio of two colours, 1 to 21.
    static qreal contrast(const QColor &a, const QColor &b);
    // `wanted` when it stands out against the window's backdrop (3:1, as WCAG asks of a focus
    // indicator), else Breeze's blue.
    static QColor accentFor(const QColor &wanted);

private:
    QColor m_accent;
    QString m_font;
};

// "image://icon/name|other": the first of the names the icon theme has, else a drawn ring, so a
// missing icon never leaves a hole.
class IconProvider : public QQuickImageProvider
{
public:
    IconProvider();
    QPixmap requestPixmap(const QString &id, QSize *size, const QSize &requestedSize) override;
};
