#pragma once

#include <QColor>
#include <QList>
#include <QObject>
#include <QSize>
#include <QString>
#include <QStringList>
#include <QVariantList>
#include <optional>

// How the overlay looks. The service validates the settings and passes them as options; here they
// are only parsed and clamped.
struct Appearance {
    QList<QColor> colors = {QColor(0x3d, 0x7b, 0xff), QColor(0x8f, 0x5b, 0xff), QColor(0xff, 0x5f, 0xa2), QColor(0x35, 0xd0, 0xba)};
    qreal intensity = 0.8;
    qreal textScale = 1.0;
    qreal overscan = 0.05;
    QString motion = QStringLiteral("full");

    // From the options --colors, --intensity, --text-scale, --motion and --overscan in `arguments`
    // (other arguments are ignored). Empty with `error` set when one cannot be read.
    static std::optional<Appearance> fromArguments(const QStringList &arguments, QString *error);

    static qreal scaleFor(QSize screen);
    int marginFor(QSize screen) const;
    int durationFor(int fullMs) const;
    bool looping() const { return motion == QLatin1String("full"); }
};

// The appearance for the views, with the sizes worked out for the current screen.
class AppearanceObject : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QVariantList colors READ colors CONSTANT)
    Q_PROPERTY(qreal intensity READ intensity CONSTANT)
    Q_PROPERTY(bool looping READ looping CONSTANT)
    Q_PROPERTY(int fade READ fade CONSTANT)
    Q_PROPERTY(qreal scale READ scale NOTIFY screenChanged)
    Q_PROPERTY(int margin READ margin NOTIFY screenChanged)
    Q_PROPERTY(qreal captionPixelSize READ captionPixelSize NOTIFY screenChanged)
    Q_PROPERTY(qreal responsePixelSize READ responsePixelSize NOTIFY screenChanged)
    Q_PROPERTY(qreal glowThickness READ glowThickness NOTIFY screenChanged)

public:
    explicit AppearanceObject(const Appearance &appearance, QObject *parent = nullptr);

    QVariantList colors() const;
    qreal intensity() const { return m_appearance.intensity; }
    bool looping() const { return m_appearance.looping(); }
    int fade() const { return m_appearance.durationFor(220); }
    qreal scale() const { return Appearance::scaleFor(m_screen); }
    int margin() const { return m_appearance.marginFor(m_screen); }
    qreal captionPixelSize() const { return 44 * scale() * m_appearance.textScale; }
    qreal responsePixelSize() const { return 40 * scale() * m_appearance.textScale; }
    qreal glowThickness() const { return 0.035 * m_screen.height() * m_appearance.intensity; }
    Q_INVOKABLE int duration(int fullMs) const { return m_appearance.durationFor(fullMs); }

    void setScreen(QSize screen);

Q_SIGNALS:
    void screenChanged();

private:
    Appearance m_appearance;
    QSize m_screen = QSize(1920, 1080);
};
