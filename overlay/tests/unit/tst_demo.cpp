#include "core/assistmodel.h"
#include "core/demo.h"

#include <QTest>

class TestDemo : public QObject
{
    Q_OBJECT

private Q_SLOTS:
    void walksEveryState()
    {
        const DemoScript script;
        AssistModel model;
        QStringList seen;
        QString lastResponse;
        bool finalSeen = false;
        bool provisionalSeen = false;
        for (qint64 ms = 0; ms < script.length(); ms += 100) {
            QVERIFY(script.advance(ms, model));
            if (seen.isEmpty() || seen.last() != model.state()) {
                seen.append(model.state());
            }
            finalSeen = finalSeen || (model.transcriptFinal() && !model.transcript().isEmpty());
            provisionalSeen = provisionalSeen || (!model.transcriptFinal() && !model.transcript().isEmpty());
            if (model.listening()) {
                QVERIFY(model.level() > 0);
            }
            if (!model.response().isEmpty()) {
                lastResponse = model.response();
            }
        }
        QCOMPARE(seen,
                 (QStringList{QStringLiteral("wake"), QStringLiteral("listening"), QStringLiteral("processing"), QStringLiteral("responding"),
                              QStringLiteral("executing"), QStringLiteral("error"), QStringLiteral("idle")}));
        QVERIFY(finalSeen);
        QVERIFY(provisionalSeen);
        QCOMPARE(lastResponse, QStringLiteral("The connection to Home Assistant was lost."));
        model.setState(QStringLiteral("listening"));
        QVERIFY(!script.advance(script.length(), model));
        QCOMPARE(model.state(), QStringLiteral("idle"));
    }

    void levelWithinRange()
    {
        for (qint64 ms = 0; ms < 20000; ms += 7) {
            const qreal level = DemoScript::levelAt(ms);
            QVERIFY(level >= 0 && level <= 1);
        }
    }
};

QTEST_GUILESS_MAIN(TestDemo)
#include "tst_demo.moc"
