#include "service/filmview.h"

#include "core/assistmodel.h"
#include "service/displayclient.h"

#include <QDBusError>
#include <QDBusPendingCallWatcher>
#include <QPainter>
#include <algorithm>
#include <cmath>

namespace
{
const QString Panel = QStringLiteral("panel");
const QString Glow = QStringLiteral("glow-%1");
const QString Dot = QStringLiteral("dot");

Appearance over(Appearance appearance, const FilmInfo &film)
{
    appearance.motion = lesserMotion(appearance.motion, film.motion);
    return appearance;
}

// As configureLayer has it on the desktop.
QSize dotSize(const FilmInfo &film)
{
    const int side = qRound(48 * Appearance::scaleFor(film.logicalSize()));
    return QSize(side, side);
}
}

FilmView::FilmView(AssistModel *model, const Appearance &appearance, bool shaderAvailable, const QString &root, const FilmInfo &film, DisplayClient *display)
    : m_model(model)
    , m_appearance(over(appearance, film))
    , m_shaderAvailable(shaderAvailable)
    , m_root(root)
    , m_film(film)
    , m_display(display)
    , m_main(film.area.size(), film.logicalSize(), film.scale)
    , m_dotSize((QSizeF(dotSize(film)) * film.scale).toSize())
    , m_dot(m_dotSize, dotSize(film), film.scale)
{
    m_appearance.setScreen(film.logicalSize());
    m_next.setSingleShot(true);
    m_next.setTimerType(Qt::PreciseTimer);
    connect(&m_next, &QTimer::timeout, this, &FilmView::draw);
    m_leaving.setSingleShot(true);
    m_leaving.setInterval(m_appearance.exitDuration());
    connect(&m_leaving, &QTimer::timeout, this, &FilmView::hideMain);
    m_renewing.setInterval(DisplayClient::TimeToLiveMs * 2 / 5);
    connect(&m_renewing, &QTimer::timeout, this, &FilmView::renew);
}

FilmView::~FilmView()
{
    if (!m_shown.isEmpty()) {
        m_display->clear(QString()); // everything
    }
}

QVariantMap FilmView::properties()
{
    return {
        {QStringLiteral("assist"), QVariant::fromValue<QObject *>(m_model)},
        {QStringLiteral("appearance"), QVariant::fromValue<QObject *>(&m_appearance)},
        {QStringLiteral("shaderAvailable"), m_shaderAvailable},
    };
}

bool FilmView::load()
{
    if (!m_main.load(QUrl(m_root + QStringLiteral("Overlay.qml")), properties()) || !m_dot.load(QUrl(m_root + QStringLiteral("MicDot.qml")), properties())) {
        return false;
    }
    connect(&m_main, &OffscreenView::changed, this, &FilmView::outdated);
    connect(&m_dot, &OffscreenView::changed, this, &FilmView::outdated);
    connect(m_display, &DisplayClient::dropped, this, &FilmView::onDropped);
    connect(m_model, &AssistModel::visibleChanged, this, &FilmView::followMain);
    connect(m_model, &AssistModel::dotVisibleChanged, this, &FilmView::followDot);
    m_renewing.start();
    followMain();
    followDot();
    return true;
}

void FilmView::followMain()
{
    if (m_model->visible()) {
        m_leaving.stop();
        m_refused = false;
        m_mainShown = true;
        outdated();
    } else if (m_mainShown) {
        m_leaving.start(); // the panel leaves first
    }
}

void FilmView::followDot()
{
    m_dotShown = m_model->dotVisible();
    if (m_dotShown) {
        m_refused = false;
        outdated();
    } else {
        hide(Dot);
    }
}

void FilmView::hideMain()
{
    m_mainShown = false;
    const QStringList ids = m_shown.keys();
    for (const QString &id : ids) {
        if (id != Dot) {
            hide(id);
        }
    }
}

void FilmView::refuse(const QString &why)
{
    qWarning("the film does not show the assistant: %s", qPrintable(why));
    m_refused = true;
    m_shown.clear();
    m_display->clear(QString());
}

void FilmView::outdated()
{
    m_outdated = true;
    schedule();
}

void FilmView::schedule()
{
    if (!m_outdated || m_next.isActive()) {
        return;
    }
    const qint64 interval = qint64(std::ceil(1000.0 / m_film.updateHz));
    m_next.start(m_drawn.isValid() ? int(std::max<qint64>(0, interval - m_drawn.elapsed())) : 0);
}

void FilmView::draw()
{
    m_outdated = false;
    if (m_refused || !(m_mainShown || m_dotShown)) {
        return;
    }
    m_drawn.start();
    const QRect whole(QPoint(0, 0), m_film.area.size());
    if (m_mainShown) {
        m_main.render();
        const QQuickItem *item = m_main.root()->findChild<QQuickItem *>(Panel);
        const QRectF units = item->mapRectToScene(QRectF(0, 0, item->width(), item->height()));
        // A pixel more, for its soft edge; so there is one even when the panel is just outside.
        const QRect panel = QRectF(units.topLeft() * m_film.scale, units.size() * m_film.scale).toAlignedRect().adjusted(-1, -1, 1, 1).intersected(whole);
        QImage picture;
        m_main.read(panel, &picture);
        show(Panel, panel, picture);
        // The shader's band is never thinner than a unit.
        const int thickness = int(std::ceil(std::max(m_appearance.glowThickness(), 1.0) * m_film.scale));
        const QList<QRect> strips = edgeStrips(whole.size(), thickness);
        for (qsizetype i = 0; i < strips.size(); ++i) {
            QImage strip;
            m_main.read(strips.at(i), &strip);
            // What the panel covers (as it slides in) is in its image already.
            QPainter painter(&strip);
            painter.setCompositionMode(QPainter::CompositionMode_Clear);
            painter.fillRect(panel.translated(-strips.at(i).topLeft()), Qt::transparent);
            painter.end();
            show(Glow.arg(i), strips.at(i), strip);
        }
    }
    if (m_dotShown) {
        m_dot.render();
        const int margin = qRound(m_appearance.margin() * m_film.scale);
        const QRect dot(QPoint(whole.width() - margin - m_dotSize.width(), whole.height() - margin - m_dotSize.height()), m_dotSize);
        QImage picture;
        m_dot.read(QRect(QPoint(0, 0), m_dotSize), &picture);
        show(Dot, dot, picture);
    }
}

void FilmView::show(const QString &id, const QRect &at, const QImage &picture)
{
    Shown &shown = m_shown[id];
    if (shown.waiting) {
        m_outdated = true; // drawn again once the last one was taken
        return;
    }
    if (shown.at == at && shown.picture == picture) {
        return;
    }
    const bool inPlace = shown.at == at;
    shown.at = at;
    shown.picture = picture;
    sent(id, inPlace ? m_display->update(id, picture) : m_display->submit(id, picture, m_film.area.topLeft() + at.topLeft()));
}

void FilmView::hide(const QString &id)
{
    if (m_shown.remove(id)) {
        m_display->clear(id);
    }
}

void FilmView::sent(const QString &id, const QDBusPendingCall &call)
{
    const quint64 number = ++m_calls;
    m_shown[id].call = number;
    m_shown[id].waiting = true;
    auto *pending = new QDBusPendingCallWatcher(call, this);
    connect(pending, &QDBusPendingCallWatcher::finished, this, [this, id, number](QDBusPendingCallWatcher *watcher) {
        watcher->deleteLater();
        const auto shown = m_shown.find(id);
        if (shown == m_shown.end() || shown->call != number) {
            return; // hidden meanwhile
        }
        shown->waiting = false;
        if (watcher->isError() && watcher->error().name().endsWith(QLatin1String(".NotFound"))) {
            m_shown.erase(shown); // it expired: once more, as a new one
            m_outdated = true;
        } else if (watcher->isError()) {
            refuse(watcher->error().name());
        }
        schedule();
    });
}

void FilmView::renew()
{
    const QStringList ids = m_shown.keys();
    for (const QString &id : ids) {
        if (!m_shown.value(id).waiting) {
            sent(id, m_display->touch(id));
        }
    }
}

void FilmView::onDropped(const QString &id, const QString &reason)
{
    if (!m_shown.remove(id)) {
        return;
    }
    if (reason == QLatin1String("expired")) {
        outdated();
    } else if (reason != QLatin1String("display")) { // then Available changes as well
        refuse(reason);
    }
}
