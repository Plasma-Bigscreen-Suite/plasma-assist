#include "core/film.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QStringList>
#include <algorithm>

namespace
{
const QStringList Motions = {QStringLiteral("none"), QStringLiteral("reduced"), QStringLiteral("full")};
// The player takes no larger images, and a graphics card no larger textures worth having here.
constexpr int Largest = 8192;
}

std::optional<FilmInfo> FilmInfo::fromJson(const QString &json)
{
    const QJsonObject object = QJsonDocument::fromJson(json.toUtf8()).object();
    const QRect whole(0, 0, object.value(QLatin1String("width")).toInt(), object.value(QLatin1String("height")).toInt());
    FilmInfo info;
    info.scale = object.value(QLatin1String("scale")).toDouble();
    info.updateHz = object.value(QLatin1String("max_update_hz")).toInt();
    info.motion = object.value(QLatin1String("motion")).toString();
    if (whole.isEmpty() || whole.width() > Largest || whole.height() > Largest || info.scale < 0.5 || info.scale > 8 || info.updateHz < 1
        || object.value(QLatin1String("format")).toString() != QLatin1String("rgba8888-premultiplied-srgb")) {
        return std::nullopt;
    }
    const QJsonArray safe = object.value(QLatin1String("safe")).toArray();
    const QRect seen(safe.at(0).toInt(), safe.at(1).toInt(), safe.at(2).toInt(), safe.at(3).toInt());
    info.area = seen.isEmpty() ? whole : seen.intersected(whole);
    return info;
}

QSize FilmInfo::logicalSize() const
{
    return QSize(qRound(area.width() / scale), qRound(area.height() / scale));
}

QString lesserMotion(const QString &one, const QString &other)
{
    // One that is not known is no reason to move less.
    const auto rank = [](const QString &motion) {
        const auto at = Motions.indexOf(motion);
        return at < 0 ? Motions.size() : at;
    };
    return rank(other) < rank(one) ? other : one;
}

QList<QRect> edgeStrips(QSize size, int thickness)
{
    const int band = std::clamp(thickness, 1, std::max(1, std::min(size.width(), size.height()) / 2));
    const int between = size.height() - 2 * band;
    return {
        QRect(0, 0, size.width(), band),
        QRect(0, size.height() - band, size.width(), band),
        QRect(0, band, band, between),
        QRect(size.width() - band, band, band, between),
    };
}
