#pragma once

#include "core/appearance.h"
#include "core/film.h"
#include "service/offscreenview.h"

#include <QElapsedTimer>
#include <QHash>
#include <QImage>
#include <QObject>
#include <QTimer>

class AssistModel;
class DisplayClient;
class QDBusPendingCall;

// The two surfaces of OverlayViews inside the picture of a film that has the television to itself:
// the same views, drawn off-screen and handed to the film's player as images. Only what there is to
// see is sent: the panel, a strip along each edge for the glow, and the microphone dot. An image is
// sent when it changed, no faster than the film allows, and the next only once the last was taken.
// The player removes what is not renewed, so nothing stays in the film if this program hangs.
class FilmView : public QObject
{
    Q_OBJECT

public:
    // `root` is where the views are, as for OverlayViews.
    FilmView(AssistModel *model, const Appearance &appearance, bool shaderAvailable, const QString &root, const FilmInfo &film, DisplayClient *display);
    ~FilmView() override;

    // False when the views cannot be drawn here. Then nothing is shown.
    bool load();

private:
    struct Shown {
        QRect at;
        QImage picture;
        quint64 call = 0; // the last one made for it
        bool waiting = false; // for its answer
    };

    QVariantMap properties();
    void followMain();
    void followDot();
    void hideMain();
    void refuse(const QString &why);
    void outdated();
    void schedule();
    void draw();
    void show(const QString &id, const QRect &at, const QImage &picture);
    void hide(const QString &id);
    void sent(const QString &id, const QDBusPendingCall &call);
    void renew();
    void onDropped(const QString &id, const QString &reason);

    AssistModel *m_model;
    AppearanceObject m_appearance;
    bool m_shaderAvailable;
    QString m_root;
    FilmInfo m_film;
    DisplayClient *m_display;
    OffscreenView m_main;
    QSize m_dotSize; // in pixels
    OffscreenView m_dot;
    bool m_mainShown = false;
    bool m_dotShown = false;
    bool m_refused = false; // until the next turn
    bool m_outdated = false;
    quint64 m_calls = 0;
    QHash<QString, Shown> m_shown;
    QElapsedTimer m_drawn;
    QTimer m_next;
    QTimer m_leaving;
    QTimer m_renewing;
};
