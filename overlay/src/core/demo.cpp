#include "core/demo.h"

#include "core/assistmodel.h"

#include <cmath>

namespace
{
struct Line {
    const char *state;
    qint64 ms;
    const char *transcript;
    bool final;
    const char *response;
};

const Line Script[] = {
    {"wake", 600, "", false, ""},
    {"listening", 700, "turn on", false, ""},
    {"listening", 700, "turn on the living", false, ""},
    {"listening", 800, "turn on the living room lights", false, ""},
    {"processing", 1200, "Turn on the living room lights", true, ""},
    {"responding", 2500, "Turn on the living room lights", true, "Turned on the living room lights."},
    {"executing", 2500, "What is the temperature outside?", true, "It is 21 degrees and sunny outside, with a light breeze from the west."},
    {"error", 2500, "", false, "The connection to Home Assistant was lost."},
    {"idle", 1500, "", false, ""},
};
}

DemoScript::DemoScript()
{
    for (const Line &line : Script) {
        m_steps.append({QString::fromUtf8(line.state), line.ms, QString::fromUtf8(line.transcript), line.final, QString::fromUtf8(line.response)});
    }
}

qint64 DemoScript::length() const
{
    qint64 total = 0;
    for (const Step &step : m_steps) {
        total += step.ms;
    }
    return total;
}

qreal DemoScript::levelAt(qint64 ms)
{
    const qreal t = ms / 1000.0;
    // Syllables: a fast wobble inside a slower swell.
    const qreal value = 0.45 + 0.3 * std::sin(t * 2.1) * std::sin(t * 13.0) + 0.15 * std::sin(t * 31.0);
    return std::fmax(0.0, std::fmin(1.0, value));
}

bool DemoScript::advance(qint64 elapsedMs, AssistModel &model) const
{
    qint64 start = 0;
    for (const Step &step : m_steps) {
        if (elapsedMs < start + step.ms) {
            model.setState(step.state);
            model.setTranscript(step.transcript, step.final);
            model.setResponse(step.response);
            model.setLevel(levelAt(elapsedMs));
            return true;
        }
        start += step.ms;
    }
    model.setState(QStringLiteral("idle"));
    return false;
}
