#include "core/appearance.h"

#include <QRegularExpression>
#include <algorithm>
#include <cmath>

namespace
{
const QStringList Motions = {QStringLiteral("full"), QStringLiteral("reduced"), QStringLiteral("none")};

// The value of option `name` ("--name value" or "--name=value"), if given.
std::optional<QString> option(const QStringList &arguments, const QString &name, bool *missing)
{
    const QString flag = QStringLiteral("--") + name;
    std::optional<QString> found;
    for (qsizetype i = 0; i < arguments.size(); ++i) {
        const QString &argument = arguments.at(i);
        if (argument == flag) {
            if (i + 1 >= arguments.size()) {
                *missing = true;
                return std::nullopt;
            }
            found = arguments.at(++i);
        } else if (argument.startsWith(flag + QLatin1Char('='))) {
            found = argument.mid(flag.size() + 1);
        }
    }
    return found;
}

std::optional<qreal> number(const QString &text, qreal low, qreal high)
{
    bool ok = false;
    const qreal value = text.toDouble(&ok);
    if (!ok || !std::isfinite(value)) {
        return std::nullopt;
    }
    return std::clamp(value, low, high);
}
}

std::optional<Appearance> Appearance::fromArguments(const QStringList &arguments, QString *error)
{
    Appearance appearance;
    bool missing = false;
    const auto fail = [error](const QString &message) {
        *error = message;
        return std::optional<Appearance>();
    };

    if (const auto colors = option(arguments, QStringLiteral("colors"), &missing)) {
        static const QRegularExpression hex(QStringLiteral("^#[0-9a-fA-F]{6}$"));
        const QStringList names = colors->split(QLatin1Char(','));
        if (names.size() < 2 || names.size() > 6) {
            return fail(QStringLiteral("--colors takes 2 to 6 colours"));
        }
        appearance.colors.clear();
        for (const QString &name : names) {
            if (!hex.match(name.trimmed()).hasMatch()) {
                return fail(QStringLiteral("--colors: %1 is not a colour like #3d7bff").arg(name));
            }
            appearance.colors.append(QColor(name.trimmed()));
        }
    }
    const struct {
        const char *name;
        qreal *target;
        qreal low;
        qreal high;
    } numbers[] = {
        {"intensity", &appearance.intensity, 0, 1},
        {"text-scale", &appearance.textScale, 0.5, 2},
        {"overscan", &appearance.overscan, 0, 0.15},
    };
    for (const auto &each : numbers) {
        if (const auto text = option(arguments, QLatin1String(each.name), &missing)) {
            const auto value = number(*text, each.low, each.high);
            if (!value) {
                return fail(QStringLiteral("--%1 takes a number").arg(QLatin1String(each.name)));
            }
            *each.target = *value;
        }
    }
    if (const auto motion = option(arguments, QStringLiteral("motion"), &missing)) {
        if (!Motions.contains(*motion)) {
            return fail(QStringLiteral("--motion takes full, reduced or none"));
        }
        appearance.motion = *motion;
    }
    if (missing) {
        return fail(QStringLiteral("an option is missing its value"));
    }
    return appearance;
}

qreal Appearance::scaleFor(QSize screen)
{
    return screen.height() / 1080.0;
}

int Appearance::marginFor(QSize screen) const
{
    return qRound(overscan * screen.height());
}

int Appearance::panelWidthFor(QSize screen) const
{
    return std::min(qRound(0.30 * screen.width()), screen.width() / 3 - marginFor(screen));
}

int Appearance::durationFor(int fullMs) const
{
    if (motion == QLatin1String("none")) {
        return 0;
    }
    return motion == QLatin1String("reduced") ? fullMs / 2 : fullMs;
}

AppearanceObject::AppearanceObject(const Appearance &appearance, QObject *parent)
    : QObject(parent)
    , m_appearance(appearance)
{
}

QVariantList AppearanceObject::colors() const
{
    // The glow blends four colours: fewer are repeated in turn.
    const QList<QColor> &given = m_appearance.colors;
    return {given.at(0), given.at(1 % given.size()), given.at(2 % given.size()), given.at(3 % given.size())};
}

void AppearanceObject::setScreen(QSize screen)
{
    if (screen == m_screen || screen.isEmpty()) {
        return;
    }
    m_screen = screen;
    Q_EMIT screenChanged();
}
