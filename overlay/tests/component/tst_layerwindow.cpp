// Under the offscreen platform LayerShellQt keeps the properties it is given (it only logs that the
// window is not a Wayland window), so the configuration can be checked without a compositor.
#include "service/layerwindow.h"

#include <LayerShellQt/Window>
#include <QTest>
#include <QWindow>

using LayerShellQt::Window;

class TestLayerWindow : public QObject
{
    Q_OBJECT

    static void checkNoInput(QWindow &window)
    {
        Window *layer = Window::get(&window);
        QCOMPARE(layer->layer(), Window::LayerOverlay);
        QCOMPARE(layer->exclusionZone(), -1);
        QCOMPARE(layer->keyboardInteractivity(), Window::KeyboardInteractivityNone);
        QVERIFY(!layer->activateOnShow());
        QCOMPARE(layer->scope(), QStringLiteral("plasma-assist"));
        QVERIFY(window.flags().testFlag(Qt::WindowTransparentForInput));
        QVERIFY(window.flags().testFlag(Qt::WindowDoesNotAcceptFocus));
        QVERIFY(window.flags().testFlag(Qt::FramelessWindowHint));
    }

private Q_SLOTS:
    void fullscreen()
    {
        QWindow window;
        configureLayer(&window, LayerRole::Fullscreen);
        checkNoInput(window);
        QCOMPARE(Window::get(&window)->anchors(),
                 Window::Anchors(Window::AnchorTop | Window::AnchorBottom | Window::AnchorLeft | Window::AnchorRight));
    }

    void dot()
    {
        QWindow window;
        configureLayer(&window, LayerRole::Dot, 2.0, 54);
        checkNoInput(window);
        Window *layer = Window::get(&window);
        QCOMPARE(layer->anchors(), Window::Anchors(Window::AnchorBottom | Window::AnchorRight));
        QCOMPARE(layer->desiredSize(), QSize(96, 96));
        QCOMPARE(layer->margins(), QMargins(0, 0, 54, 54));
        QCOMPARE(window.size(), QSize(96, 96));
    }
};

QTEST_MAIN(TestLayerWindow)
#include "tst_layerwindow.moc"
