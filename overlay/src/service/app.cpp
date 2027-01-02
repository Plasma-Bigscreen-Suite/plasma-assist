#include "service/app.h"

#include "core/assistmodel.h"
#include "core/demo.h"
#include "service/assistclient.h"
#include "service/displayclient.h"
#include "service/filmview.h"
#include "service/layerwindow.h"

#include <QCommandLineParser>
#include <QDBusConnection>
#include <QElapsedTimer>
#include <QGuiApplication>
#include <QQmlEngine>
#include <QQuickItem>
#include <QScreen>
#include <QSocketNotifier>
#include <QTimer>
#include <csignal>
#include <cstdio>
#include <sys/socket.h>
#include <unistd.h>

namespace
{
int signalPipe[2] = {-1, -1};

void onSignal(int)
{
    const char byte = 1;
    // Only async-signal-safe work here: the event loop reads the pipe and quits.
    [[maybe_unused]] const auto written = ::write(signalPipe[1], &byte, 1);
}

}

void quitOnSignals(QGuiApplication &app)
{
    ::socketpair(AF_UNIX, SOCK_STREAM, 0, signalPipe);
    auto *notifier = new QSocketNotifier(signalPipe[0], QSocketNotifier::Read, &app);
    QObject::connect(notifier, &QSocketNotifier::activated, &app, [&app] {
        char byte;
        [[maybe_unused]] const auto read = ::read(signalPipe[0], &byte, 1);
        app.quit();
    });
    struct sigaction action = {};
    action.sa_handler = onSignal;
    sigemptyset(&action.sa_mask);
    action.sa_flags = SA_RESTART;
    sigaction(SIGTERM, &action, nullptr);
    sigaction(SIGINT, &action, nullptr);
}

std::optional<Options> Options::parse(const QStringList &arguments, QString *error)
{
    QCommandLineParser parser;
    const QCommandLineOption demo(QStringLiteral("demo"), QStringLiteral("Play a scripted turn instead of following the service."));
    const QCommandLineOption exitAfter(QStringLiteral("exit-after-ms"), QStringLiteral("Quit after this many milliseconds."), QStringLiteral("ms"));
    const QCommandLineOption selfTest(QStringLiteral("self-test"), QStringLiteral("Load the views, show nothing, exit 0 when they work."));
    const QCommandLineOption version(QStringLiteral("version"), QStringLiteral("Print the version."));
    parser.addOptions({demo, exitAfter, selfTest, version});
    for (const char *name : {"colors", "intensity", "text-scale", "motion", "overscan"}) {
        parser.addOption(QCommandLineOption(QLatin1String(name), QStringLiteral("Appearance (set by the service)."), QStringLiteral("value")));
    }
    if (!parser.parse(arguments)) {
        *error = parser.errorText();
        return std::nullopt;
    }
    if (!parser.positionalArguments().isEmpty()) {
        *error = QStringLiteral("unexpected argument: %1").arg(parser.positionalArguments().first());
        return std::nullopt;
    }
    Options options;
    options.demo = parser.isSet(demo);
    options.selfTest = parser.isSet(selfTest);
    options.version = parser.isSet(version);
    if (parser.isSet(exitAfter)) {
        bool ok = false;
        options.exitAfterMs = parser.value(exitAfter).toInt(&ok);
        if (!ok || options.exitAfterMs < 0) {
            *error = QStringLiteral("--exit-after-ms takes a whole number of milliseconds");
            return std::nullopt;
        }
    }
    const auto appearance = Appearance::fromArguments(arguments, error);
    if (!appearance) {
        return std::nullopt;
    }
    options.appearance = *appearance;
    return options;
}

OverlayViews::OverlayViews(AssistModel *model, AppearanceObject *appearance, bool shaderAvailable, const QString &root)
    : m_model(model)
    , m_appearance(appearance)
    , m_shaderAvailable(shaderAvailable)
    , m_root(root)
    , m_main(std::make_unique<QQuickView>())
    , m_dot(std::make_unique<QQuickView>())
{
    prepare(*m_main);
    prepare(*m_dot);
}

void OverlayViews::prepare(QQuickView &view)
{
    view.setColor(Qt::transparent);
    view.setResizeMode(QQuickView::SizeRootObjectToView);
    view.setInitialProperties({
        {QStringLiteral("assist"), QVariant::fromValue<QObject *>(m_model)},
        {QStringLiteral("appearance"), QVariant::fromValue<QObject *>(m_appearance)},
        {QStringLiteral("shaderAvailable"), m_shaderAvailable},
    });
}

bool OverlayViews::load(QString *errors)
{
    m_main->setSource(QUrl(m_root + QStringLiteral("Overlay.qml")));
    m_dot->setSource(QUrl(m_root + QStringLiteral("MicDot.qml")));
    for (QQuickView *view : {m_main.get(), m_dot.get()}) {
        for (const QQmlError &error : view->errors()) {
            errors->append(error.toString() + QLatin1Char('\n'));
        }
    }
    return errors->isEmpty();
}

void OverlayViews::place(QSize screen)
{
    m_appearance->setScreen(screen);
    configureLayer(m_main.get(), LayerRole::Fullscreen);
    m_main->resize(screen);
    // Sized now, not at the first resize event of the platform: the panel's place depends on it.
    m_main->rootObject()->setSize(QSizeF(screen));
    configureLayer(m_dot.get(), LayerRole::Dot, m_appearance->scale(), m_appearance->margin());
}

void OverlayViews::showMain()
{
    if (m_onDesktop && m_model->visible()) {
        m_hide.stop();
        m_main->setVisible(true);
    } else if (m_main->isVisible() && !m_hide.isActive()) {
        m_hide.start();
    }
}

void OverlayViews::showDot()
{
    m_dot->setVisible(m_onDesktop && m_model->dotVisible());
}

void OverlayViews::follow(QSize screen)
{
    place(screen);
    // Shown at once; hidden once the panel has left (it slides or fades out first).
    m_hide.setSingleShot(true);
    m_hide.setInterval(m_appearance->exitDuration());
    QObject::connect(&m_hide, &QTimer::timeout, m_main.get(), [this] {
        m_main->setVisible(false);
    });
    QObject::connect(m_model, &AssistModel::visibleChanged, m_main.get(), [this] {
        showMain();
    });
    QObject::connect(m_model, &AssistModel::dotVisibleChanged, m_dot.get(), [this] {
        showDot();
    });
    showMain();
    showDot();
}

void OverlayViews::leaveDesktop()
{
    m_onDesktop = false;
    m_hide.stop();
    m_main->setVisible(false);
    m_dot->setVisible(false);
}

void OverlayViews::returnToDesktop(QSize screen)
{
    if (m_onDesktop || screen.isEmpty()) {
        return;
    }
    m_onDesktop = true;
    // The screen of before is gone, even when this is the same television.
    m_main->setScreen(QGuiApplication::primaryScreen());
    m_dot->setScreen(QGuiApplication::primaryScreen());
    place(screen);
    showMain();
    showDot();
}

Stage::Stage(OverlayViews *views, DisplayClient *display, AssistModel *model, const Appearance &appearance, bool shaderAvailable, const QString &root)
    : m_views(views)
    , m_display(display)
    , m_model(model)
    , m_appearance(appearance)
    , m_shaderAvailable(shaderAvailable)
    , m_root(root)
{
    connect(m_display, &DisplayClient::changed, this, &Stage::choose);
    // The display may be free before the desktop has its screen back.
    connect(qGuiApp, &QGuiApplication::primaryScreenChanged, this, &Stage::returnToDesktop);
}

Stage::~Stage() = default;

void Stage::choose()
{
    if (m_display->film() != m_film) {
        m_film = m_display->film();
        m_filmView.reset();
        if (m_film) {
            m_filmView = std::make_unique<FilmView>(m_model, m_appearance, m_shaderAvailable, m_root, *m_film, m_display);
            if (!m_filmView->load()) {
                m_filmView.reset();
            }
        }
    }
    if (m_display->inUse()) {
        m_views->leaveDesktop();
    } else {
        returnToDesktop();
    }
}

void Stage::returnToDesktop()
{
    const QScreen *screen = QGuiApplication::primaryScreen();
    if (screen && !m_display->inUse()) {
        m_views->returnToDesktop(screen->size());
    }
}

std::optional<int> answerWithoutWindows(const QStringList &arguments)
{
    QString error;
    const auto options = Options::parse(arguments, &error);
    if (!options) {
        std::fprintf(stderr, "plasma-assist-overlay: %s\n", qPrintable(error));
        return 2;
    }
    if (options->version) {
        std::printf("%s\n", ASSIST_VERSION);
        return 0;
    }
    return std::nullopt;
}

int runOverlay(QGuiApplication &app, const QStringList &arguments, const QString &root)
{
    QString error;
    // answerWithoutWindows has turned down a command line that cannot be used.
    const auto options = Options::parse(arguments, &error).value();
#ifdef ASSIST_NO_SHADER
    const bool shaderAvailable = false;
#else
    const bool shaderAvailable = true;
#endif
    AssistModel model;
    AppearanceObject appearance(options.appearance);
    OverlayViews views(&model, &appearance, shaderAvailable, root);
    QString errors;
    if (!views.load(&errors)) {
        std::fprintf(stderr, "plasma-assist-overlay: the views cannot be loaded:\n%s", qPrintable(errors));
        return 1;
    }
    if (options.selfTest) {
        std::printf("plasma-assist-overlay %s: the views load (shader %s)\n", ASSIST_VERSION, shaderAvailable ? "built" : "not built");
        return 0;
    }
    quitOnSignals(app);
    views.follow(app.primaryScreen()->size());

    std::unique_ptr<DisplayClient> display;
    std::unique_ptr<Stage> stage;
    if (QDBusConnection::sessionBus().isConnected()) { // the scripted turn needs no bus
        display = std::make_unique<DisplayClient>(QDBusConnection::sessionBus());
        stage = std::make_unique<Stage>(&views, display.get(), &model, options.appearance, shaderAvailable, root);
    }
    std::unique_ptr<AssistClient> client;
    DemoScript script;
    QElapsedTimer clock;
    QTimer ticker;
    if (options.demo) {
        clock.start();
        ticker.setInterval(40);
        QObject::connect(&ticker, &QTimer::timeout, &app, [&] {
            if (!script.advance(clock.elapsed(), model)) {
                clock.restart(); // round again until told to stop
            }
        });
        ticker.start();
    } else {
        client = std::make_unique<AssistClient>(QDBusConnection::sessionBus(), &model);
    }
    if (options.exitAfterMs >= 0) {
        QTimer::singleShot(options.exitAfterMs, &app, &QGuiApplication::quit);
    }
    return app.exec();
}
