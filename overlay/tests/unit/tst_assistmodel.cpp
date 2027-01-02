#include "core/assistmodel.h"

#include <QSignalSpy>
#include <QTest>

class TestAssistModel : public QObject
{
    Q_OBJECT

private Q_SLOTS:
    void startsIdleAndHidden()
    {
        AssistModel model;
        QCOMPARE(model.state(), QStringLiteral("idle"));
        QVERIFY(!model.visible());
        QVERIFY(!model.listening());
        QVERIFY(!model.connected());
        QVERIFY(!model.streaming());
        QVERIFY(!model.dotVisible());
        QCOMPARE(model.level(), 0.0);
    }

    void visibleForEveryStateButIdle_data()
    {
        QTest::addColumn<QString>("state");
        QTest::addColumn<bool>("visible");
        QTest::addColumn<QString>("shown");
        QTest::newRow("idle") << "idle" << false << "idle";
        QTest::newRow("wake") << "wake" << true << "wake";
        QTest::newRow("listening") << "listening" << true << "listening";
        QTest::newRow("processing") << "processing" << true << "processing";
        QTest::newRow("responding") << "responding" << true << "responding";
        QTest::newRow("executing") << "executing" << true << "executing";
        QTest::newRow("error") << "error" << true << "error";
        QTest::newRow("unknown") << "cancelled" << false << "idle";
        QTest::newRow("empty") << "" << false << "idle";
    }

    void visibleForEveryStateButIdle()
    {
        QFETCH(QString, state);
        QFETCH(bool, visible);
        QFETCH(QString, shown);
        AssistModel model;
        model.setState(QStringLiteral("processing"));
        QSignalSpy visibleSpy(&model, &AssistModel::visibleChanged);
        QSignalSpy stateSpy(&model, &AssistModel::stateChanged);
        model.setState(state);
        QCOMPARE(model.state(), shown);
        QCOMPARE(model.visible(), visible);
        QCOMPARE(stateSpy.count(), shown == QLatin1String("processing") ? 0 : 1);
        QCOMPARE(visibleSpy.count(), visible ? 0 : 1);
    }

    void aHeldTurnIsShownWhileItTakesAudio()
    {
        AssistModel model;
        QSignalSpy held(&model, &AssistModel::heldChanged);
        QSignalSpy mode(&model, &AssistModel::modeChanged);
        QVERIFY(!model.held());
        QCOMPARE(model.prompt(), QString());
        model.setMode(QStringLiteral("hold"));
        QCOMPARE(model.mode(), QStringLiteral("hold"));
        QCOMPARE(mode.count(), 1);
        QVERIFY(!model.held()); // idle: nothing to show yet
        QCOMPARE(held.count(), 0);
        model.setState(QStringLiteral("wake"));
        QVERIFY(model.held());
        QCOMPARE(model.prompt(), QStringLiteral("Listening while you hold\u2026"));
        QCOMPARE(held.count(), 1);
        model.setState(QStringLiteral("listening"));
        QCOMPARE(held.count(), 1);
        model.setMode(QStringLiteral("hold"));
        QCOMPARE(mode.count(), 1);
        model.setState(QStringLiteral("processing")); // let go
        QVERIFY(!model.held());
        QCOMPARE(model.prompt(), QString());
        QCOMPARE(held.count(), 2);
        model.setState(QStringLiteral("listening"));
        model.setMode(QStringLiteral("listen"));
        QVERIFY(!model.held());
        QCOMPARE(held.count(), 4);
        model.setMode(QStringLiteral("whatever"));
        QCOMPARE(model.mode(), QString());
        model.setMode(QStringLiteral("hold"));
        model.setConnected(true);
        model.setConnected(false);
        QCOMPARE(model.mode(), QString());
        QVERIFY(!model.held());
    }

    void aQuestionAskedBackWaitsForAPress()
    {
        AssistModel model;
        model.setState(QStringLiteral("responding"));
        model.setTranscript(QStringLiteral("turn on the light"), true);
        model.setResponse(QStringLiteral("Which room?"));
        QSignalSpy awaiting(&model, &AssistModel::awaitingReplyChanged);
        QSignalSpy prompt(&model, &AssistModel::promptChanged);
        QSignalSpy visible(&model, &AssistModel::visibleChanged);
        QVERIFY(!model.awaitingReply());
        model.setAwaitingReply(true);
        model.setAwaitingReply(true);
        QVERIFY(model.awaitingReply());
        QCOMPARE(awaiting.count(), 1);
        QCOMPARE(model.transcript(), QString());
        QCOMPARE(model.prompt(), QString()); // still answering
        QCOMPARE(prompt.count(), 0);
        model.setState(QStringLiteral("idle"));
        QVERIFY(model.visible());
        QCOMPARE(visible.count(), 0);
        QCOMPARE(model.prompt(), QStringLiteral("Tap to answer \u00b7 Back to dismiss"));
        QCOMPARE(prompt.count(), 1);
        QCOMPARE(model.response(), QStringLiteral("Which room?"));
        model.setAwaitingReply(false); // the time to answer is over
        QVERIFY(!model.visible());
        QCOMPARE(visible.count(), 1);
        QCOMPARE(model.prompt(), QString());
        QCOMPARE(prompt.count(), 2);
        // Waiting while idle shows the surface, and the microphone dot gives way to it.
        model.setStreaming(true);
        QVERIFY(model.dotVisible());
        QSignalSpy dot(&model, &AssistModel::dotVisibleChanged);
        model.setAwaitingReply(true);
        QVERIFY(model.visible());
        QVERIFY(!model.dotVisible());
        QCOMPARE(dot.count(), 1);
        QCOMPARE(visible.count(), 2);
        // A new turn: the wait is over and nothing of the last one stays.
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.prompt(), QString());
        QCOMPARE(prompt.count(), 4);
        model.setConnected(true);
        model.setConnected(false);
        QVERIFY(!model.awaitingReply());
    }

    void sameStateTwiceNotifiesOnce()
    {
        AssistModel model;
        QSignalSpy spy(&model, &AssistModel::stateChanged);
        model.setState(QStringLiteral("wake"));
        model.setState(QStringLiteral("wake"));
        QCOMPARE(spy.count(), 1);
    }

    void levelOnlyWhileListeningAndClamped()
    {
        AssistModel model;
        QSignalSpy spy(&model, &AssistModel::levelChanged);
        model.setLevel(0.5);
        QCOMPARE(model.level(), 0.0);
        QCOMPARE(spy.count(), 0);
        QSignalSpy listeningSpy(&model, &AssistModel::listeningChanged);
        model.setState(QStringLiteral("listening"));
        QVERIFY(model.listening());
        QCOMPARE(listeningSpy.count(), 1);
        model.setLevel(0.5);
        QCOMPARE(model.level(), 0.5);
        model.setLevel(7);
        QCOMPARE(model.level(), 1.0);
        model.setLevel(-1);
        QCOMPARE(model.level(), 0.0);
        model.setLevel(0.25);
        QCOMPARE(spy.count(), 4);
        model.setState(QStringLiteral("processing"));
        QCOMPARE(model.level(), 0.0);
        QCOMPARE(listeningSpy.count(), 2);
        QCOMPARE(spy.count(), 5);
    }

    void wakeClearsTheLastTurn()
    {
        AssistModel model;
        model.setState(QStringLiteral("responding"));
        model.setTranscript(QStringLiteral("turn on the lights"), true);
        model.setResponse(QStringLiteral("Done"));
        model.setState(QStringLiteral("idle"));
        QCOMPARE(model.response(), QStringLiteral("Done"));
        QSignalSpy transcriptSpy(&model, &AssistModel::transcriptChanged);
        QSignalSpy responseSpy(&model, &AssistModel::responseChanged);
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.transcript(), QString());
        QVERIFY(!model.transcriptFinal());
        QCOMPARE(model.response(), QString());
        QCOMPARE(transcriptSpy.count(), 1);
        QCOMPARE(responseSpy.count(), 1);
    }

    void aTypedTurnClearsTheLastOneToo()
    {
        AssistModel model;
        model.setState(QStringLiteral("listening"));
        model.setTranscript(QStringLiteral("turn on the lights"), true);
        model.setResponse(QStringLiteral("Turned on the lights"));
        model.setState(QStringLiteral("idle"));
        // A typed request has no "wake": the turn goes from idle to processing.
        model.setState(QStringLiteral("processing"));
        QCOMPARE(model.question(), QString());
        QCOMPARE(model.response(), QString());
        // It may also take the place of an answer that is still shown.
        model.setTranscript(QStringLiteral("turn on the lights"), true);
        model.setState(QStringLiteral("executing"));
        model.setResponse(QStringLiteral("Turned on the lights"));
        model.setState(QStringLiteral("processing"));
        QCOMPARE(model.question(), QString());
        QCOMPARE(model.response(), QString());
        // What is heard stays when the listening ends.
        model.setState(QStringLiteral("listening"));
        model.setTranscript(QStringLiteral("turn off"), true);
        model.setState(QStringLiteral("processing"));
        QCOMPARE(model.question(), QStringLiteral("turn off"));
    }

    void thePhoneOfATurn()
    {
        AssistModel model;
        QSignalSpy spy(&model, &AssistModel::fromChanged);
        model.setOrigin(QString());
        QCOMPARE(spy.count(), 0);
        model.setState(QStringLiteral("listening"));
        model.setOrigin(QStringLiteral("Pixel 8"));
        model.setOrigin(QStringLiteral("Pixel 8"));
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
        QCOMPARE(spy.count(), 1);
        // The service empties it before the turn's last state. The name stays while the panel leaves,
        // and goes with the next turn.
        model.setOrigin(QString());
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
        model.setState(QStringLiteral("idle"));
        QCOMPARE(model.from(), QStringLiteral("from Pixel 8"));
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.from(), QString());
        // A turn at the television takes over while the phone's answer is still shown.
        model.setOrigin(QStringLiteral("Pixel 8"));
        model.setState(QStringLiteral("responding"));
        model.setOrigin(QString());
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.from(), QString());
        model.setOrigin(QStringLiteral("Pixel 8"));
        model.setConnected(false);
        QCOMPARE(model.from(), QString());
    }

    void anAnswerThatCouldNotBeSpokenSaysSoUntilTheNextTurn()
    {
        AssistModel model;
        QSignalSpy spy(&model, &AssistModel::playbackStatusChanged);
        model.setState(QStringLiteral("responding"));
        model.setResponse(QStringLiteral("It is sunny."));
        QCOMPARE(model.playbackStatus(), QString());
        model.setPlayback(QStringLiteral("failed"));
        model.setPlayback(QStringLiteral("failed"));
        QCOMPARE(model.playbackStatus(), QStringLiteral("Couldn't play the answer"));
        QCOMPARE(model.response(), QStringLiteral("It is sunny."));
        QCOMPARE(spy.count(), 1);
        model.setState(QStringLiteral("idle"));
        QCOMPARE(model.playbackStatus(), QStringLiteral("Couldn't play the answer"));
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.playbackStatus(), QString());
        QCOMPARE(spy.count(), 2);
        // Anything but "failed" shows nothing; a service that goes away takes the line with it.
        model.setPlayback(QStringLiteral("something new"));
        QCOMPARE(model.playbackStatus(), QString());
        model.setPlayback(QStringLiteral("failed"));
        model.setConnected(false);
        QCOMPARE(model.playbackStatus(), QString());
    }

    void transcriptAndResponseNotify()
    {
        AssistModel model;
        QSignalSpy transcriptSpy(&model, &AssistModel::transcriptChanged);
        QSignalSpy responseSpy(&model, &AssistModel::responseChanged);
        model.setTranscript(QStringLiteral("turn"), false);
        model.setTranscript(QStringLiteral("turn"), false);
        model.setTranscript(QStringLiteral("turn"), true);
        QVERIFY(model.transcriptFinal());
        model.setResponse(QStringLiteral("Done"));
        model.setResponse(QStringLiteral("Done"));
        QCOMPARE(transcriptSpy.count(), 2);
        QCOMPARE(responseSpy.count(), 1);
    }

    void dotWhileStreamingAndIdle()
    {
        AssistModel model;
        QSignalSpy streamingSpy(&model, &AssistModel::streamingChanged);
        QSignalSpy dotSpy(&model, &AssistModel::dotVisibleChanged);
        model.setStreaming(true);
        model.setStreaming(true);
        QVERIFY(model.streaming());
        QVERIFY(model.dotVisible());
        QCOMPARE(streamingSpy.count(), 1);
        model.setState(QStringLiteral("listening"));
        QVERIFY(!model.dotVisible()); // the main surface shows it instead
        model.setState(QStringLiteral("processing"));
        QCOMPARE(dotSpy.count(), 2);
        model.setStreaming(false);
        QCOMPARE(dotSpy.count(), 2);
        model.setState(QStringLiteral("idle"));
        QVERIFY(!model.dotVisible());
        QCOMPARE(dotSpy.count(), 2);
    }

    void glowLevelFollowsTheState()
    {
        AssistModel model;
        QSignalSpy spy(&model, &AssistModel::glowLevelChanged);
        QCOMPARE(model.glowLevel(), 0.0);
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.glowLevel(), 0.2);
        model.setState(QStringLiteral("listening"));
        model.setLevel(0.9);
        QCOMPARE(model.glowLevel(), 0.9);
        model.setState(QStringLiteral("processing"));
        QCOMPARE(model.glowLevel(), 0.35);
        model.setState(QStringLiteral("responding"));
        QCOMPARE(model.glowLevel(), 0.6);
        model.setState(QStringLiteral("executing"));
        QCOMPARE(model.glowLevel(), 0.6);
        model.setState(QStringLiteral("error"));
        QCOMPARE(model.glowLevel(), 1.0);
        QVERIFY(spy.count() >= 7);
    }

    void theQuestionStaysWhileTheAnswerStreamsIn()
    {
        AssistModel model;
        QSignalSpy questions(&model, &AssistModel::questionChanged);
        model.setState(QStringLiteral("listening"));
        model.setTranscript(QStringLiteral("what is the"), false);
        // Live captions are not the question.
        QCOMPARE(model.question(), QString());
        model.setTranscript(QStringLiteral("what is the weather"), true);
        QCOMPARE(model.question(), QStringLiteral("what is the weather"));
        model.setTranscript(QStringLiteral("what is the weather"), true);
        QCOMPARE(questions.count(), 1);
        model.setState(QStringLiteral("responding"));
        for (const char *piece : {"It is", "It is 4 \u00b0C", "It is 4 \u00b0C and cloudy."}) {
            model.setResponse(QString::fromUtf8(piece));
            QCOMPARE(model.question(), QStringLiteral("what is the weather"));
        }
        QCOMPARE(questions.count(), 1);
        // A question asked back clears what was said, not what was asked.
        model.setAwaitingReply(true);
        QCOMPARE(model.transcript(), QString());
        QCOMPARE(model.question(), QStringLiteral("what is the weather"));
        // A new turn clears both.
        model.setState(QStringLiteral("wake"));
        QCOMPARE(model.question(), QString());
        QCOMPARE(model.response(), QString());
        QCOMPARE(questions.count(), 2);
        model.setState(QStringLiteral("idle"));
        model.setState(QStringLiteral("wake"));
        QCOMPARE(questions.count(), 2);
    }

    void hearingWhileWaitingAndListening()
    {
        AssistModel model;
        QVERIFY(!model.hearing());
        model.setState(QStringLiteral("wake"));
        QVERIFY(model.hearing());
        model.setState(QStringLiteral("listening"));
        QVERIFY(model.hearing());
        model.setState(QStringLiteral("processing"));
        QVERIFY(!model.hearing());
    }

    void presentedKeepsTheExchangeOnScreenAndACardHidesIt()
    {
        AssistModel model;
        QSignalSpy visible(&model, &AssistModel::visibleChanged);
        QSignalSpy presented(&model, &AssistModel::presentedChanged);
        model.setPresented(true);
        model.setPresented(true);
        QVERIFY(model.presented());
        QVERIFY(model.visible());
        QCOMPARE(presented.count(), 1);
        QCOMPARE(visible.count(), 1);
        // A card the assistant opened shows the answer in full: the panel goes meanwhile.
        QSignalSpy expanded(&model, &AssistModel::expandedChanged);
        model.setExpanded(QStringLiteral("timer"));
        model.setExpanded(QStringLiteral("timer"));
        QCOMPARE(model.expanded(), QStringLiteral("timer"));
        QVERIFY(!model.visible());
        QCOMPARE(expanded.count(), 1);
        model.setState(QStringLiteral("responding"));
        QVERIFY(!model.visible());
        model.setExpanded(QString());
        QVERIFY(model.visible());
        model.setState(QStringLiteral("idle"));
        QVERIFY(model.visible());
        model.setPresented(false);
        QVERIFY(!model.visible());
        QCOMPARE(visible.count(), 4);
        // The microphone dot shows only while nothing else does.
        model.setStreaming(true);
        model.setPresented(true);
        QVERIFY(!model.dotVisible());
        model.setExpanded(QStringLiteral("timer"));
        QVERIFY(model.dotVisible());
    }

    void expandableSaysSo()
    {
        AssistModel model;
        QSignalSpy spy(&model, &AssistModel::expandableChanged);
        QCOMPARE(model.expandHint(), QString());
        model.setExpandable(true);
        model.setExpandable(true);
        QVERIFY(model.expandable());
        QCOMPARE(model.expandHint(), QStringLiteral("Expand for more"));
        model.setExpandable(false);
        QCOMPARE(model.expandHint(), QString());
        QCOMPARE(spy.count(), 2);
    }

    void disconnectingResetsEverything()
    {
        AssistModel model;
        QSignalSpy connectedSpy(&model, &AssistModel::connectedChanged);
        model.setConnected(true);
        model.setConnected(true);
        QVERIFY(model.connected());
        QCOMPARE(connectedSpy.count(), 1);
        model.setState(QStringLiteral("listening"));
        model.setLevel(0.7);
        model.setStreaming(true);
        model.setTranscript(QStringLiteral("turn"), false);
        model.setResponse(QStringLiteral("x"));
        model.setTranscript(QStringLiteral("turn on"), true);
        model.setPresented(true);
        model.setExpanded(QStringLiteral("weather"));
        model.setExpandable(true);
        model.setConnected(false);
        QCOMPARE(model.question(), QString());
        QVERIFY(!model.presented());
        QCOMPARE(model.expanded(), QString());
        QVERIFY(!model.expandable());
        QVERIFY(!model.connected());
        QCOMPARE(model.state(), QStringLiteral("idle"));
        QCOMPARE(model.level(), 0.0);
        QVERIFY(!model.streaming());
        QCOMPARE(model.transcript(), QString());
        QCOMPARE(model.response(), QString());
        QCOMPARE(connectedSpy.count(), 2);
    }
};

QTEST_GUILESS_MAIN(TestAssistModel)
#include "tst_assistmodel.moc"
