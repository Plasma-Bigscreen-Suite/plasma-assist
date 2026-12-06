#pragma once

#include <QList>
#include <QString>

class AssistModel;

// A scripted turn for looking at the overlay without a microphone or a service (--demo).
class DemoScript
{
public:
    struct Step {
        QString state;
        qint64 ms; // how long the step lasts
        QString transcript;
        bool final;
        QString response;
    };

    DemoScript();

    const QList<Step> &steps() const { return m_steps; }
    qint64 length() const;
    // A plausible microphone level at `ms` into the script, 0..1.
    static qreal levelAt(qint64 ms);
    // Put the model where the script is `elapsedMs` after its start; idle once it is over.
    // Returns false when the script is over.
    bool advance(qint64 elapsedMs, AssistModel &model) const;

private:
    QList<Step> m_steps;
};
