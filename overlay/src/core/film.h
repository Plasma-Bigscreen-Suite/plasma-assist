#pragma once

#include <QList>
#include <QRect>
#include <QSize>
#include <QString>
#include <optional>

// The television while a film has it to itself: what the property Info of
// org.bigscreen.ExclusiveDisplay.Overlays says, as far as it is needed here.
struct FilmInfo {
    QRect area; // the part of the picture that is seen, in the film's pixels
    qreal scale = 1.0; // the desktop's, so everything has the size it has there
    int updateHz = 1; // how often an image may change
    QString motion; // full, reduced or none

    // Empty when it is not valid JSON or has no usable picture.
    static std::optional<FilmInfo> fromJson(const QString &json);

    // What the desktop calls the size of this screen.
    QSize logicalSize() const;
    bool operator==(const FilmInfo &other) const = default;
};

// The lesser of two motion settings.
QString lesserMotion(const QString &one, const QString &other);

// The band of `thickness` along the edges of a picture of `size`: top, bottom, left and right, none
// over another.
QList<QRect> edgeStrips(QSize size, int thickness);
