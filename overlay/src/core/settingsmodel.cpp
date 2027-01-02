#include "core/settingsmodel.h"

#include <QDateTime>
#include <QJsonDocument>
#include <QLocale>
#include <QUuid>
#include <cmath>

namespace
{
using namespace Qt::StringLiterals;

struct SectionSpec {
    const char *key;
    const char *title;
    const char *icon; // names from the icon theme, the first one found is used
};

const SectionSpec Sections[] = {
    {"home_assistant", "Home Assistant", "go-home|user-home"},
    {"wake_word", "Wake word", "irc-voice|dialog-messages"},
    {"microphone", "Microphone", "audio-input-microphone|microphone-sensitivity-high"},
    {"listening", "Listening", "chronometer|clock"},
    {"look", "Look", "preferences-desktop-color|color-management"},
    {"updates", "Updates and reset", "system-software-update|update-none|edit-reset"},
};
constexpr int SectionCount = int(std::size(Sections));

struct RowSpec {
    int section;
    const char *key;
    const char *label;
    const char *kind; // switch, number, choice, text, secret, action, hold, danger, info (shown only)
    const char *help;
};

const RowSpec Rows[] = {
    {0, "address", "Address", "text", "Where Home Assistant is, for example https://homeassistant.local:8123"},
    {0, "token", "Access token", "secret", "A long-lived access token from your Home Assistant profile"},
    {0, "test_connection", "Test connection", "action", "Logs in once and tells you what Home Assistant said"},
    {0, "pipeline", "Voice assistant", "choice", "Which Home Assistant voice assistant answers you"},
    {0, "tts", "Speak answers", "switch", "Off: the answer is only shown on the screen"},
    {0, "forget", "Forget Home Assistant", "danger", "Deletes the saved address and access token from this TV"},
    {1, "wake_word", "Wake word", "choice", "Home Assistant mode sends all sound to Home Assistant, all the time"},
    {1, "wake_word_model", "Phrase", "choice", "What to say when the wake word is detected on this TV"},
    {1, "wake_word_lead_ms", "Sound before the wake word", "number", "Keeps the first sound of a command said in one breath"},
    {1, "preroll_ms", "Sound kept while waiting", "number", "Held in memory only and never written anywhere"},
    {2, "muted", "Mute the microphone", "switch", "On: nothing is captured, not even for the wake word"},
    {2, "microphone", "Device", "choice", "Which microphone the assistant listens with"},
    {2, "test_microphone", "Test microphone", "hold", "Hold OK and speak; nothing is recorded or sent anywhere"},
    {2, "try", "Try it now", "action", "Listens now, as the assistant button of the remote does"},
    {3, "remote_button", "Assistant button", "info", "Press: listen; again: send, or answer while it speaks. Hold to talk: it listens until you let go"},
    {3, "listen_timeout", "Wait for speech", "number", "How long to wait for you to start and finish speaking"},
    {3, "max_hold", "Longest hold", "number", "Holding the button longer sends what was heard and answers"},
    {3, "response_timeout", "Wait for the answer", "number", "How long to wait for each step of the answer"},
    {3, "conversation_window", "Follow-up time", "number", "After an answer, the next question continues it"},
    {3, "ducking", "Turn other sound down", "switch", "Lowers other programs while the assistant listens and speaks"},
    {3, "ducking_level", "Turned down to", "number", "The volume other programs are turned down to"},
    {3, "pause_playback", "Pause what is playing", "switch", "While I listen and answer; it plays again once the answer has been spoken"},
    {3, "follow_up", "Answering a question", "choice", "When Home Assistant asks something back"},
    {3, "reply_window", "Time to answer", "number", "How long the answer prompt stays on the screen"},
    {4, "colors", "Colours", "choice", "The glow along the screen edges"},
    {4, "intensity", "Glow strength", "number", "How bright the glow is"},
    {4, "text_scale", "Text size", "number", "Captions and answers"},
    {4, "motion", "Motion", "choice", "Reduced: half as much; None: still"},
    {4, "overscan", "Edge margin", "number", "Keeps text off cropped edges"},
    {4, "captions", "Live captions", "switch", "Your words while you speak"},
    {5, "installed", "Installed version", "info", "Plasma Assist on this TV"},
    {5, "staged", "Waiting to be installed", "info", "A newer release waits here while something is showing"},
    {5, "last_check", "Last check", "info", "Every night, and each time the TV starts or wakes"},
    {5, "automatic_updates", "Automatic updates", "switch", "Off: a new release is installed only when you choose Update now"},
    {5, "update_now", "Update now", "action", "Installs a newer release, or the waiting one, as soon as nothing is showing"},
    {5, "reset_all", "Reset all settings", "danger", "Every setting back to its default; a muted microphone stays muted"},
};

constexpr int UpdatesSection = SectionCount - 1;
// Above the updates' rows while a release could not be installed; its texts are of that release.
const RowSpec UpdateProblem = {UpdatesSection, "update_problem", "", "info", ""};
const char *const WarningIcon = "dialog-warning"; // every icon theme has it

enum class Unit { Milliseconds, Seconds, WholeSeconds, Percent, FinePercent, Duration };

struct NumberSpec {
    const char *key;
    double low;
    double high;
    double step;
    bool whole;
    Unit unit;
};

// One number per line (clang-format would pack ten of them into columns).
// clang-format off
const NumberSpec Numbers[] = {
    {"wake_word_lead_ms", 0, 1000, 50, true, Unit::Milliseconds},
    {"preroll_ms", 200, 5000, 100, true, Unit::Seconds},
    {"listen_timeout", 3, 60, 1, false, Unit::WholeSeconds},
    {"max_hold", 5, 60, 5, false, Unit::WholeSeconds},
    {"response_timeout", 5, 120, 5, false, Unit::WholeSeconds},
    {"conversation_window", 0, 900, 15, false, Unit::Duration},
    {"reply_window", 5, 300, 5, false, Unit::Duration},
    {"ducking_level", 0, 1, 0.05, false, Unit::Percent},
    {"intensity", 0, 1, 0.05, false, Unit::Percent},
    {"text_scale", 0.5, 2, 0.05, false, Unit::Percent},
    {"overscan", 0, 0.15, 0.005, false, Unit::FinePercent},
};
// clang-format on

const NumberSpec *number(const QString &key)
{
    for (const NumberSpec &spec : Numbers) {
        if (key == QLatin1String(spec.key)) {
            return &spec;
        }
    }
    return nullptr;
}

QString format(const NumberSpec &spec, double value)
{
    switch (spec.unit) {
    case Unit::Milliseconds:
        return u"%1 ms"_s.arg(qRound(value));
    case Unit::Seconds:
        return u"%1 s"_s.arg(value / 1000, 0, 'f', 1);
    case Unit::WholeSeconds:
        return u"%1 s"_s.arg(qRound(value));
    case Unit::Percent:
        return u"%1 %"_s.arg(qRound(value * 100));
    case Unit::FinePercent:
        return u"%1 %"_s.arg(value * 100, 0, 'f', 1);
    case Unit::Duration:
        break;
    }
    const int seconds = qRound(value);
    if (seconds == 0) {
        return u"Off"_s;
    }
    if (seconds % 60 == 0) {
        return u"%1 min"_s.arg(seconds / 60);
    }
    return seconds < 60 ? u"%1 s"_s.arg(seconds) : u"%1 min %2 s"_s.arg(seconds / 60).arg(seconds % 60);
}

struct Palette {
    const char *name;
    QStringList colors;
};

const QList<Palette> &palettes()
{
    static const QList<Palette> list = {
        {"Bigscreen", {u"#3d7bff"_s, u"#8f5bff"_s, u"#ff5fa2"_s, u"#35d0ba"_s}},
        {"Sunset", {u"#ff8a3d"_s, u"#ff5f6d"_s, u"#ffc24b"_s, u"#ff3d7f"_s}},
        {"Ocean", {u"#3dd6ff"_s, u"#3d7bff"_s, u"#6a5bff"_s, u"#35d0ba"_s}},
        {"Forest", {u"#3ddc84"_s, u"#2bb673"_s, u"#9be15d"_s, u"#35d0ba"_s}},
        {"White", {u"#ffffff"_s, u"#b8c4d6"_s}},
    };
    return list;
}

// The rows are listed section by section; `row` is always one of the section's. `warned`: there is a
// release that could not be installed.
const RowSpec &spec(int section, int row, bool warned)
{
    if (warned && section == UpdatesSection && row-- == 0) {
        return UpdateProblem;
    }
    int first = 0;
    while (Rows[first].section != section) {
        ++first;
    }
    return Rows[first + row];
}

int rowCount(int section, bool warned)
{
    int count = warned && section == UpdatesSection ? 1 : 0;
    for (const RowSpec &each : Rows) {
        count += each.section == section ? 1 : 0;
    }
    return count;
}

bool isOk(int key)
{
    return key == Qt::Key_Return || key == Qt::Key_Enter || key == Qt::Key_Select;
}

bool isBack(int key)
{
    return key == Qt::Key_Escape || key == Qt::Key_Back || key == Qt::Key_Backspace;
}

// Numbers from the service and from the steps here may differ in the last bits.
bool same(const QJsonValue &a, const QJsonValue &b)
{
    return a.isDouble() && b.isDouble() ? std::abs(a.toDouble() - b.toDouble()) < 1e-6 : a == b;
}

// An item of a sub-page.
QVariantMap entry(const QString &label, bool selected, bool destructive)
{
    return {{u"label"_s, label}, {u"selected"_s, selected}, {u"destructive"_s, destructive}};
}

QJsonValue numberValue(const NumberSpec &spec, double value)
{
    value = std::clamp(std::round(value / spec.step) * spec.step, spec.low, spec.high);
    value = std::round(value * 10000) / 10000;
    return spec.whole ? QJsonValue(qint64(std::llround(value))) : QJsonValue(value);
}

// "the session is locked" -> "The session is locked".
QString sentence(QString text)
{
    if (!text.isEmpty()) {
        text[0] = text.at(0).toUpper();
    }
    return text;
}

QString compact(const QJsonValue &value)
{
    return QString::fromUtf8(value.isArray() ? QJsonDocument(value.toArray()).toJson(QJsonDocument::Compact)
                                             : QJsonDocument(value.toObject()).toJson(QJsonDocument::Compact));
}
}

SettingsModel::SettingsModel(QObject *parent)
    : QObject(parent)
{
    m_sender.setSingleShot(true);
    m_sender.setInterval(350);
    connect(&m_sender, &QTimer::timeout, this, &SettingsModel::flush);
    // The service ends the microphone test by itself 2 s after it was last asked for.
    m_renew.setInterval(1000);
    connect(&m_renew, &QTimer::timeout, this, [this] {
        Q_EMIT request(u"TestMicrophone"_s, {true});
    });
}

QList<QVariantMap> SettingsModel::layout()
{
    QList<QVariantMap> rows;
    for (const RowSpec &each : Rows) {
        rows.append({{u"section"_s, each.section}, {u"key"_s, QLatin1String(each.key)}, {u"kind"_s, QLatin1String(each.kind)}});
    }
    return rows;
}

QVariantList SettingsModel::sections() const
{
    QVariantList list;
    const bool warning = warned();
    for (const SectionSpec &each : Sections) {
        const char *icon = warning && &each == &Sections[UpdatesSection] ? WarningIcon : each.icon;
        list.append(QVariantMap{{u"key"_s, QLatin1String(each.key)}, {u"title"_s, QLatin1String(each.title)}, {u"icon"_s, QLatin1String(icon)}});
    }
    return list;
}

QString SettingsModel::rowKey() const
{
    return QLatin1String(spec(m_section, m_row, warned()).key);
}

QString SettingsModel::rowKind() const
{
    return QLatin1String(spec(m_section, m_row, warned()).kind);
}

QJsonValue SettingsModel::value(const QString &key) const
{
    if (key == QLatin1String("automatic_updates")) {
        return m_updates.value(u"automatic"_s); // the update timer, not a setting
    }
    return valueIn(m_settings, key);
}

QJsonValue SettingsModel::valueIn(const QJsonObject &settings, const QString &key)
{
    // One row for two settings: off, or on in one of the modes.
    if (key == QLatin1String("wake_word")) {
        return settings.value(u"wake_word_enabled"_s).toBool() ? settings.value(u"wake_word_mode"_s) : QJsonValue(u"off"_s);
    }
    return settings.value(key);
}

QList<SettingsModel::Choice> SettingsModel::choicesFor(const QString &key) const
{
    QList<Choice> list;
    if (const NumberSpec *spec = number(key)) {
        const int count = qRound((spec->high - spec->low) / spec->step);
        for (int i = 0; i <= count; ++i) {
            const QJsonValue each = numberValue(*spec, spec->low + i * spec->step);
            list.append({format(*spec, each.toDouble()), each});
        }
    } else if (key == QLatin1String("wake_word")) {
        list = {{u"Off"_s, u"off"_s}, {u"On this TV"_s, u"local"_s}, {u"Home Assistant (streams all sound)"_s, u"home_assistant"_s}};
    } else if (key == QLatin1String("wake_word_model")) {
        list = {{u"Okay Nabu"_s, u"okay_nabu"_s}, {u"Hey Jarvis"_s, u"hey_jarvis"_s}, {u"Hey Mycroft"_s, u"hey_mycroft"_s}, {u"Alexa"_s, u"alexa"_s}};
    } else if (key == QLatin1String("follow_up")) {
        list = {{u"Press the button to answer"_s, u"press"_s}, {u"Listen once after the question"_s, u"auto"_s}};
    } else if (key == QLatin1String("motion")) {
        list = {{u"Full"_s, u"full"_s}, {u"Reduced"_s, u"reduced"_s}, {u"None"_s, u"none"_s}};
    } else if (key == QLatin1String("colors")) {
        for (const Palette &palette : palettes()) {
            list.append({QLatin1String(palette.name), QJsonArray::fromStringList(palette.colors)});
        }
        list.append({u"Type your own colours…"_s, u"custom"_s});
    } else if (key == QLatin1String("pipeline")) {
        QString preferred;
        for (const QJsonValue &item : m_pipelines) {
            if (item[u"id"_s].toString() == m_preferred) {
                preferred = item[u"name"_s].toString();
            }
        }
        list.append({preferred.isEmpty() ? u"Preferred"_s : u"Preferred (%1)"_s.arg(preferred), QJsonValue::Null});
        for (const QJsonValue &item : m_pipelines) {
            const QJsonObject pipeline = item.toObject();
            list.append({pipeline.value(u"name"_s).toString(), pipeline.value(u"id"_s)});
        }
    } else if (key == QLatin1String("microphone")) {
        list.append({u"Default"_s, QJsonValue::Null});
        for (const QJsonValue &item : m_microphones) {
            const QJsonObject microphone = item.toObject();
            list.append({microphone.value(u"description"_s).toString(), microphone.value(u"name"_s)});
        }
    }
    if (key == QLatin1String("pipeline") || key == QLatin1String("microphone")) {
        // A choice saved earlier that is not offered now (Home Assistant away, device unplugged).
        const QJsonValue current = value(key);
        bool listed = false;
        for (const Choice &each : std::as_const(list)) {
            listed = listed || each.value == current;
        }
        if (!listed && current.isString()) {
            list.append({current.toString(), current});
        }
    }
    return list;
}

QString SettingsModel::label(const QString &key, const QJsonValue &value) const
{
    if (const NumberSpec *spec = number(key)) {
        return value.isDouble() ? format(*spec, value.toDouble()) : QString();
    }
    if (value.isBool()) {
        return value.toBool() ? u"On"_s : u"Off"_s;
    }
    for (const Choice &each : choicesFor(key)) {
        if (same(each.value, value)) {
            return each.label;
        }
    }
    if (key == QLatin1String("colors") && value.isArray()) {
        return u"Your own (%1 colours)"_s.arg(value.toArray().size());
    }
    return QString();
}

QString SettingsModel::display(const QString &key) const
{
    if (key == QLatin1String("address")) {
        if (!m_address.isEmpty()) {
            return u"%1 (not saved)"_s.arg(m_address);
        }
        const QString saved = m_homeAssistant.value(u"address"_s).toString();
        return saved.isEmpty() ? u"Not set"_s : saved;
    }
    if (key == QLatin1String("token")) {
        if (!m_token.isEmpty()) {
            return u"Typed, not saved"_s;
        }
        return m_homeAssistant.value(u"token_saved"_s).toBool() ? u"Saved"_s : u"Not set"_s;
    }
    if (key == QLatin1String("test_connection")) {
        // The version of the Home Assistant it is connected to.
        return m_state.value(u"home_assistant"_s)[u"connected"_s].toBool() ? m_homeAssistant.value(u"version"_s).toString() : QString();
    }
    if (key == QLatin1String("remote_button")) {
        return u"Press or hold"_s;
    }
    const QStringList updates{u"installed"_s, u"staged"_s, u"last_check"_s, u"automatic_updates"_s};
    return updates.contains(key) ? updateText(key) : label(key, value(key));
}

QString SettingsModel::updateText(const QString &key) const
{
    if (key == QLatin1String("installed")) {
        return m_updates.value(u"installed"_s).toString(u"Unknown"_s);
    }
    if (key == QLatin1String("staged")) {
        return m_updates.value(u"staged"_s)[u"version"_s].toString(u"None"_s);
    }
    if (key == QLatin1String("last_check")) {
        const QDateTime checked = QDateTime::fromString(m_updates.value(u"checked"_s).toString(), Qt::ISODate);
        if (!checked.isValid()) {
            return u"Never"_s;
        }
        const QHash<QString, QString> results{{u"current"_s, u"Up to date"_s},
                                              {u"updated"_s, u"Updated"_s},
                                              {u"deferred"_s, u"Waiting"_s},
                                              {u"skipped-bad"_s, u"Skipped a release that failed here"_s},
                                              {u"failed"_s, u"Failed"_s}};
        const QString when = QLocale().toString(checked.toLocalTime(), u"d MMM HH:mm"_s);
        const QString result = results.value(m_updates.value(u"result"_s).toString());
        return result.isEmpty() ? when : when + u" · "_s + result;
    }
    const QJsonValue automatic = value(key);
    return automatic.isBool() ? label(key, automatic) : u"Unknown"_s;
}

QJsonObject SettingsModel::updateProblem() const
{
    return m_updates.value(u"problem"_s).toObject();
}

bool SettingsModel::warned() const
{
    return !updateProblem().isEmpty();
}

QString SettingsModel::updateWarning() const
{
    // What the updater records (update.py, status()), in words for the television.
    static const QHash<QString, QString> reasons{{u"programs"_s, u"its on-screen program cannot run on this TV"_s},
                                                 {u"build"_s, u"its on-screen program could not be built on this TV"_s},
                                                 {u"no-build"_s, u"it is not made for this TV's system"_s},
                                                 {u"download"_s, u"it could not be downloaded"_s},
                                                 {u"verification"_s, u"what was downloaded is not what was released"_s},
                                                 {u"install"_s, u"its installer failed"_s},
                                                 {u"services"_s, u"the assistant could not be restarted with it"_s},
                                                 {u"unhealthy"_s, u"it did not work here, so the version before is back"_s}};
    const QJsonObject problem = updateProblem();
    const QString said = u"Update to %1 was not installed"_s.arg(problem.value(u"version"_s).toString());
    const QString reason = reasons.value(problem.value(u"kind"_s).toString());
    return reason.isEmpty() ? said : said + u": "_s + reason;
}

QVariantList SettingsModel::rows() const
{
    QVariantList list;
    const bool warning = warned();
    for (int i = 0; i < rowCount(m_section, warning); ++i) {
        const RowSpec &each = spec(m_section, i, warning);
        const QString key = QLatin1String(each.key);
        if (&each == &UpdateProblem) {
            list.append(QVariantMap{{u"key"_s, key},
                                    {u"label"_s, updateWarning()},
                                    {u"kind"_s, QLatin1String(each.kind)},
                                    {u"hint"_s, sentence(updateProblem().value(u"details"_s).toString())},
                                    {u"value"_s, QString()},
                                    {u"icon"_s, QLatin1String(WarningIcon)},
                                    {u"enabled"_s, true}});
            continue;
        }
        const QString kind = QLatin1String(each.kind);
        list.append(QVariantMap{{u"key"_s, key},
                                {u"label"_s, QLatin1String(each.label)},
                                {u"kind"_s, kind == QLatin1String("number") ? u"stepper"_s : kind},
                                {u"hint"_s, hintOf(key, QLatin1String(each.help))},
                                {u"value"_s, display(key)},
                                {u"enabled"_s, true}});
    }
    return list;
}

QString SettingsModel::hintOf(const QString &key, const QString &help) const
{
    // Why the staged release waits, and what the last check said.
    const QString reason = m_updates.value(u"staged"_s)[u"reason"_s].toString();
    if (key == QLatin1String("staged") && !reason.isEmpty()) {
        return reason == QLatin1String("busy") ? u"Waiting until nothing is showing"_s : u"Could not be switched to; tried again at the next check"_s;
    }
    // What is not known yet, and why.
    if (key == QLatin1String("installed") && !m_updates.value(u"installed"_s).isString()) {
        return u"The assistant has not said which version it runs"_s;
    }
    // Why nothing is shown while it works by voice.
    const QString overlay = m_state.value(u"unavailable"_s)[u"overlay"_s].toString();
    if (key == QLatin1String("installed") && !overlay.isEmpty()) {
        return u"The overlay is not running: "_s + overlay;
    }
    if (key == QLatin1String("automatic_updates") && !m_updates.value(u"automatic"_s).isBool()) {
        return u"systemd has not said whether the update timer is on"_s;
    }
    const QString said = m_updates.value(u"message"_s).toString();
    return key == QLatin1String("last_check") && !said.isEmpty() ? said : help;
}

QVariantList SettingsModel::items() const
{
    if (m_page == QLatin1String("confirm")) {
        return {entry(u"Cancel"_s, false, false), entry(m_confirmKey == QLatin1String("forget") ? u"Forget"_s : u"Reset all"_s, false, true)};
    }
    QVariantList list;
    if (m_page == QLatin1String("choices")) {
        const QString key = rowKey();
        const QString fallback = label(key, valueIn(m_defaults, key));
        list.append(entry(fallback.isEmpty() ? u"Default"_s : u"Default: "_s + fallback, false, false));
        const QList<Choice> all = choicesFor(key);
        for (const Choice &each : all) {
            list.append(entry(each.label, same(each.value, value(key)), false));
        }
    }
    return list;
}

QString SettingsModel::pageTitle() const
{
    if (m_page == QLatin1String("confirm")) {
        return m_confirmKey == QLatin1String("forget") ? u"Forget Home Assistant?"_s : u"Reset all settings?"_s;
    }
    if (m_page == QLatin1String("entry") && m_editKey == QLatin1String("colors")) {
        return u"Your own colours"_s;
    }
    const bool sub = m_page == QLatin1String("choices") || m_page == QLatin1String("entry");
    return sub ? QLatin1String(spec(m_section, m_row, warned()).label) : QString();
}

QString SettingsModel::pageHint() const
{
    if (m_page == QLatin1String("confirm")) {
        return m_confirmKey == QLatin1String("forget") ? u"Deletes the saved address and access token. Cancel is selected."_s
                                                       : u"A muted microphone stays muted. Cancel is selected."_s;
    }
    if (m_page == QLatin1String("entry") && m_editKey == QLatin1String("colors")) {
        return u"Two to six colours like #3d7bff, separated by commas; nothing for the default"_s;
    }
    if (m_page == QLatin1String("entry") && m_editKey == QLatin1String("token")) {
        return u"Home Assistant: your profile, Security, Long-lived access tokens"_s;
    }
    const bool sub = m_page == QLatin1String("choices") || m_page == QLatin1String("entry");
    return sub ? QLatin1String(spec(m_section, m_row, warned()).help) : QString();
}

QString SettingsModel::editPlaceholder() const
{
    if (m_editKey == QLatin1String("colors")) {
        return u"#3d7bff, #8f5bff"_s;
    }
    return m_editKey == QLatin1String("token") ? u"The access token"_s : u"https://homeassistant.local:8123"_s;
}

int SettingsModel::editHints() const
{
    int hints = Qt::ImhNoAutoUppercase | Qt::ImhNoPredictiveText;
    if (m_editKey == QLatin1String("address")) {
        hints |= Qt::ImhUrlCharactersOnly;
    } else if (m_editKey == QLatin1String("token")) {
        hints |= Qt::ImhSensitiveData | Qt::ImhHiddenText;
    }
    return hints;
}

QString SettingsModel::hint() const
{
    if (m_page == QLatin1String("sections")) {
        return u"Up/Down: section   OK or Right: open   Back: close"_s;
    }
    if (m_page == QLatin1String("choices")) {
        return u"Up/Down: move   OK: choose   Back: cancel"_s;
    }
    if (m_page == QLatin1String("entry") && m_entryButton >= 0) {
        return u"Left/Right: choose   OK: %1   Up: text field   Back: cancel"_s.arg(entryButtons().at(m_entryButton).toLower());
    }
    if (m_page == QLatin1String("entry") && m_keyboardShown) {
        return m_typed == m_baseline ? u"Type on the on-screen keyboard   Back: hide the keyboard"_s
                                     : u"Type on the on-screen keyboard   Enter: save   Back: hide the keyboard"_s;
    }
    if (m_page == QLatin1String("entry")) {
        return m_typed == m_baseline ? u"Type on a keyboard   OK: on-screen keyboard   Down: Save   Back: cancel"_s
                                     : u"Type on a keyboard   OK: save   Down: Save   Back: cancel"_s;
    }
    if (m_page == QLatin1String("confirm")) {
        return u"Up/Down: choose   OK: confirm   Back: cancel"_s;
    }
    // A value's default goes with what the keys do.
    const QString kind = rowKind();
    const QString fallback = label(rowKey(), valueIn(m_defaults, rowKey()));
    const QString suffix = fallback.isEmpty() ? QString() : u"   Default: "_s + fallback;
    if (kind == QLatin1String("switch")) {
        return u"OK: on/off   Left/Right: off/on   Back: sections"_s + suffix;
    }
    if (kind == QLatin1String("choice")) {
        return u"Left/Right: change   OK: all choices   Back: sections"_s + suffix;
    }
    if (kind == QLatin1String("number")) {
        return u"Left/Right: change (hold: faster)   OK: all values   Back: sections"_s + suffix;
    }
    if (kind == QLatin1String("text") || kind == QLatin1String("secret")) {
        return u"OK: type   Left or Back: sections"_s;
    }
    if (kind == QLatin1String("hold")) {
        return u"Hold OK: listen   Left or Back: sections"_s;
    }
    if (kind == QLatin1String("info")) {
        return u"Up/Down: move   Left or Back: sections"_s;
    }
    return u"OK: do it   Left or Back: sections"_s;
}

QVariantList SettingsModel::status() const
{
    const auto item = [](const QString &label, const QString &value) {
        return QVariantMap{{u"label"_s, label}, {u"value"_s, value}};
    };
    const QJsonObject ha = m_state.value(u"home_assistant"_s).toObject();
    const QJsonObject microphone = m_state.value(u"microphone"_s).toObject();
    QString haText = u"Not set up"_s;
    if (ha.value(u"connected"_s).toBool()) {
        haText = u"Connected"_s;
    } else if (ha.value(u"configured"_s).toBool()) {
        haText = u"Not reachable"_s;
    }
    QString micText = u"Ready"_s;
    if (microphone.value(u"muted"_s).toBool()) {
        micText = u"Muted"_s;
    } else if (!microphone.value(u"available"_s).toBool()) {
        micText = u"Not found"_s;
    }
    // Five, as in the other Bigscreen windows: the wake word, the voice assistant and the last
    // request are on their own rows.
    return {
        item(u"Version"_s, m_state.value(u"version"_s).toString(u"Unknown"_s)),
        item(u"Service"_s, m_running ? u"Running"_s : u"Not running"_s),
        item(u"Bridge"_s, m_bridge ? u"Running"_s : u"Not running"_s),
        item(u"Home Assistant"_s, haText),
        item(u"Microphone"_s, micText),
    };
}

bool SettingsModel::previewShown() const
{
    const bool page = m_page == QLatin1String("sections") || m_page == QLatin1String("rows") || m_page == QLatin1String("choices");
    return page && QLatin1String(Sections[m_section].key) == QLatin1String("look");
}

QVariantMap SettingsModel::preview() const
{
    QStringList colors;
    for (const QJsonValue &each : m_settings.value(u"colors"_s).toArray()) {
        colors.append(each.toString());
    }
    // Four edges: two colours go round twice, three once and a bit.
    for (qsizetype i = 0; !colors.isEmpty() && colors.size() < 4; ++i) {
        colors.append(colors.at(i));
    }
    QVariantMap preview;
    preview[u"colors"_s] = colors;
    preview[u"intensity"_s] = m_settings.value(u"intensity"_s).toDouble(0.8);
    preview[u"looping"_s] = m_settings.value(u"motion"_s).toString() == QLatin1String("full");
    preview[u"captions"_s] = m_settings.value(u"captions"_s).toBool(true);
    return preview;
}

int SettingsModel::motionMs() const
{
    const QString motion = m_settings.value(u"motion"_s).toString();
    return motion == QLatin1String("none") ? 0 : (motion == QLatin1String("reduced") ? 80 : 160);
}

double SettingsModel::overscan() const
{
    return m_settings.value(u"overscan"_s).toDouble(0.05);
}

double SettingsModel::textScale() const
{
    return m_settings.value(u"text_scale"_s).toDouble(1);
}

// Keys.

bool SettingsModel::key(int key, bool autoRepeat)
{
    if (!autoRepeat) {
        m_repeats = 0;
    }
    if (m_testing && !(isOk(key) && autoRepeat)) {
        stopTest();
    }
    const int delta = key == Qt::Key_Up ? -1 : (key == Qt::Key_Down ? 1 : 0);
    const bool sideways = key == Qt::Key_Left || key == Qt::Key_Right;
    const int side = key == Qt::Key_Left ? -1 : 1;
    if (m_page == QLatin1String("sections")) {
        if (delta != 0) {
            moveSection(delta);
        } else if (isOk(key) || key == Qt::Key_Right) {
            go(u"rows"_s);
        } else if (isBack(key)) {
            Q_EMIT closeRequested();
        } else {
            return false;
        }
    } else if (m_page == QLatin1String("rows")) {
        const QString kind = rowKind();
        const bool valueRow = kind == QLatin1String("switch") || kind == QLatin1String("number") || kind == QLatin1String("choice");
        if (delta != 0) {
            moveRow(delta);
        } else if (sideways && valueRow) {
            stepRow(side, autoRepeat);
        } else if (isOk(key)) {
            // A row that is only shown does nothing.
            if (!autoRepeat && kind != QLatin1String("info")) {
                activateRow();
            }
        } else if (isBack(key) || key == Qt::Key_Left) {
            go(u"sections"_s);
        } else {
            return false;
        }
    } else if (m_page == QLatin1String("entry")) {
        return entryKey(key);
    } else {
        const bool confirm = m_page == QLatin1String("confirm");
        if (delta != 0 || (sideways && confirm)) {
            m_item = std::clamp<int>(m_item + (delta != 0 ? delta : side), 0, items().size() - 1);
            Q_EMIT changed();
        } else if (isOk(key)) {
            chooseItem();
        } else if (isBack(key)) {
            go(u"rows"_s);
        } else {
            return false;
        }
    }
    return true;
}

void SettingsModel::release(int key, bool autoRepeat)
{
    if (isOk(key) && !autoRepeat && m_testing) {
        stopTest();
    }
}

void SettingsModel::moveSection(int delta)
{
    m_section = std::clamp(m_section + delta, 0, SectionCount - 1);
    // Back in a section: on the row it was left on.
    m_row = m_rowOf.value(m_section);
    m_message.clear();
    Q_EMIT changed();
}

void SettingsModel::moveRow(int delta)
{
    m_row = std::clamp(m_row + delta, 0, rowCount(m_section, warned()) - 1);
    m_rowOf[m_section] = m_row;
    Q_EMIT changed();
}

void SettingsModel::stepRow(int delta, bool autoRepeat)
{
    const QString key = rowKey();
    if (const NumberSpec *spec = number(key)) {
        // Faster while the key is held: one more step every four repeats, up to five.
        const int stride = autoRepeat ? qMin(1 + m_repeats++ / 4, 5) : 1;
        change({{key, numberValue(*spec, value(key).toDouble() + delta * spec->step * stride)}}, false);
        return;
    }
    if (rowKind() == QLatin1String("switch")) {
        // Left is off, Right is on.
        if (value(key).toBool() != (delta > 0)) {
            pick(key, delta > 0);
        }
        return;
    }
    QList<Choice> list = choicesFor(key);
    list.removeIf([](const Choice &each) {
        return each.value == QJsonValue(u"custom"_s);
    });
    int index = -1;
    for (int i = 0; i < list.size(); ++i) {
        index = same(list.at(i).value, value(key)) ? i : index;
    }
    const int count = int(list.size());
    pick(key, list.at(((index + delta) % count + count) % count).value);
}

void SettingsModel::activateRow()
{
    const QString key = rowKey();
    const QString kind = rowKind();
    if (kind == QLatin1String("switch")) {
        pick(key, !value(key).toBool());
    } else if (kind == QLatin1String("number") || kind == QLatin1String("choice")) {
        // The list opens on the current value; the first item is the default.
        const QList<Choice> list = choicesFor(key);
        int item = 0;
        for (int i = 0; i < list.size(); ++i) {
            item = same(list.at(i).value, value(key)) ? i + 1 : item;
        }
        go(u"choices"_s, item);
    } else if (kind == QLatin1String("text")) {
        openEntry(key, m_address.isEmpty() ? m_homeAssistant.value(u"address"_s).toString() : m_address);
    } else if (kind == QLatin1String("secret")) {
        openEntry(key, QString());
    } else if (kind == QLatin1String("danger")) {
        m_confirmKey = key;
        // Cancel first, and focused.
        go(u"confirm"_s, 0);
    } else if (kind == QLatin1String("hold")) {
        startTest();
    } else if (key == QLatin1String("update_now")) {
        setMessage(u"Looking for an update…"_s);
        Q_EMIT request(u"UpdateNow"_s, {});
    } else if (key == QLatin1String("test_connection")) {
        m_busy = true;
        setMessage(u"Logging in to Home Assistant…"_s);
        Q_EMIT request(u"TestConnection"_s, {m_address, m_token});
    } else {
        execute({{u"command"_s, u"activate"_s}, {u"source"_s, u"remote"_s}});
    }
}

void SettingsModel::chooseItem()
{
    const QString key = rowKey();
    const int item = m_item;
    const bool confirm = m_page == QLatin1String("confirm");
    go(u"rows"_s);
    if (confirm && item == 1 && m_confirmKey == QLatin1String("forget")) {
        m_address.clear();
        m_token.clear();
        m_busy = true;
        Q_EMIT request(u"ForgetHomeAssistant"_s, {});
    } else if (confirm && item == 1) {
        reset({});
    } else if (!confirm && item == 0) {
        // The first item: the default, as the service has it.
        reset(key == QLatin1String("wake_word") ? QJsonArray{u"wake_word_enabled"_s, u"wake_word_mode"_s} : QJsonArray{key});
    } else if (!confirm) {
        pick(key, choicesFor(key).at(item - 1).value);
    }
}

void SettingsModel::pick(const QString &key, const QJsonValue &chosen)
{
    if (key == QLatin1String("muted")) {
        execute({{u"command"_s, u"set_muted"_s}, {u"muted"_s, chosen.toBool()}});
        m_settings[key] = chosen;
        Q_EMIT changed();
    } else if (key == QLatin1String("automatic_updates")) {
        m_updates[u"automatic"_s] = chosen;
        Q_EMIT request(u"SetAutomaticUpdates"_s, {chosen.toBool()});
        Q_EMIT changed();
    } else if (key == QLatin1String("wake_word")) {
        QJsonObject values{{u"wake_word_enabled"_s, chosen.toString() != QLatin1String("off")}};
        if (chosen.toString() != QLatin1String("off")) {
            values[u"wake_word_mode"_s] = chosen;
        }
        if (chosen.toString() == QLatin1String("home_assistant")) {
            setMessage(u"Home Assistant mode sends all sound to Home Assistant all the time, and shows a dot while it does"_s);
        }
        change(values, true);
    } else if (chosen == QJsonValue(u"custom"_s)) {
        QStringList colors;
        for (const QJsonValue &each : value(key).toArray()) {
            colors.append(each.toString());
        }
        openEntry(key, colors.join(u", "_s));
    } else {
        change({{key, chosen}}, true);
    }
}

void SettingsModel::change(const QJsonObject &values, bool now)
{
    for (auto it = values.begin(); it != values.end(); ++it) {
        m_settings[it.key()] = it.value();
        m_pending[it.key()] = it.value();
    }
    Q_EMIT changed();
    if (now) {
        flush();
    } else {
        m_sender.start();
    }
}

void SettingsModel::reset(const QJsonArray &keys)
{
    for (const QJsonValue &each : keys) {
        m_pending.remove(each.toString());
    }
    if (keys.isEmpty()) {
        m_pending = {}; // all of them
    }
    Q_EMIT request(u"Reset"_s, {compact(keys)});
}

void SettingsModel::flush()
{
    m_sender.stop();
    if (!m_pending.isEmpty()) {
        Q_EMIT request(u"Configure"_s, {compact(m_pending)});
        m_pending = {};
    }
}

void SettingsModel::execute(const QJsonObject &command)
{
    QJsonObject request = command;
    request[u"id"_s] = u"settings-"_s + QUuid::createUuid().toString(QUuid::WithoutBraces);
    Q_EMIT this->request(u"Execute"_s, {compact(request)});
}

void SettingsModel::openEntry(const QString &key, const QString &text)
{
    m_editKey = key;
    m_editText = text;
    go(u"entry"_s);
}

QStringList SettingsModel::entryButtons() const
{
    // No colours of its own are the default colours; an address or a token is never empty.
    if (m_editKey == QLatin1String("colors")) {
        return {u"Save"_s, u"Clear"_s, u"Cancel"_s};
    }
    return {u"Save"_s, u"Cancel"_s};
}

int SettingsModel::entryButton() const
{
    return m_entryButton;
}

bool SettingsModel::keyboardShown() const
{
    return m_keyboardShown;
}

QRectF SettingsModel::keyboardRect() const
{
    return m_keyboardShown ? m_keyboardRect : QRectF();
}

// The text entry. On the field: OK (Select) opens or closes the on-screen keyboard; Return or
// Enter does too while the text is as it was when the field got the focus, and saves once it has
// changed (a keyboard's Enter, the on-screen keyboard's Enter); Down or Tab goes to the buttons;
// Back or Escape closes the on-screen keyboard first, then leaves without saving. Every other key
// (letters, Left and Right for the caret, Backspace) is the field's. On the buttons: Left/Right
// (Tab) choose, Up (Backtab) returns to the field, OK presses, Back leaves.
bool SettingsModel::entryKey(int key)
{
    const bool enter = key == Qt::Key_Return || key == Qt::Key_Enter;
    const bool back = key == Qt::Key_Escape || key == Qt::Key_Back;
    if (m_entryButton < 0) {
        if (key == Qt::Key_Select || (enter && m_typed == m_baseline)) {
            showKeyboard(!m_keyboardShown);
        } else if (enter) {
            save();
        } else if (key == Qt::Key_Down || key == Qt::Key_Tab) {
            focusEntry(0);
        } else if (back && m_keyboardShown) {
            showKeyboard(false);
        } else if (back) {
            go(u"rows"_s);
        } else {
            return key == Qt::Key_Up;
        }
        return true;
    }
    const QString button = entryButtons().at(m_entryButton);
    if (key == Qt::Key_Left || key == Qt::Key_Right || key == Qt::Key_Tab) {
        focusEntry(std::clamp<int>(m_entryButton + (key == Qt::Key_Left ? -1 : 1), 0, entryButtons().size() - 1));
    } else if (key == Qt::Key_Up || key == Qt::Key_Backtab) {
        focusEntry(-1);
    } else if (isOk(key) && button == QLatin1String("Save")) {
        save();
    } else if (isOk(key) && button == QLatin1String("Clear")) {
        // An empty field, to type new colours or to save the default ones.
        m_editText.clear();
        m_typed.clear();
        Q_EMIT fieldReset();
        focusEntry(-1);
    } else if (isOk(key) || isBack(key)) {
        go(u"rows"_s);
    } else {
        return key == Qt::Key_Down;
    }
    return true;
}

void SettingsModel::focusEntry(int button)
{
    // The on-screen keyboard belongs to the field; the field starts over from its text.
    if (button >= 0 && m_keyboardShown) {
        showKeyboard(false);
    }
    m_entryButton = button;
    m_baseline = m_typed;
    Q_EMIT changed();
    Q_EMIT focusChanged();
}

void SettingsModel::showKeyboard(bool shown)
{
    m_keyboardShown = shown;
    Q_EMIT keyboardRequested(shown);
    Q_EMIT changed();
}

void SettingsModel::keyboardHidden()
{
    if (m_keyboardShown) {
        m_keyboardShown = false;
        Q_EMIT changed();
    }
}

void SettingsModel::setKeyboardRect(const QRectF &rect)
{
    m_keyboardRect = rect;
    Q_EMIT changed();
}

void SettingsModel::edited(const QString &text)
{
    if (m_page != QLatin1String("entry")) {
        return;
    }
    const bool before = m_typed != m_baseline;
    m_typed = text;
    // OK saves once the text has changed: the hint says so.
    if (before != (m_typed != m_baseline)) {
        Q_EMIT changed();
    }
}

void SettingsModel::save()
{
    // A refused text stays; OK on it unchanged opens the keyboard again.
    if (!submitText(m_typed)) {
        m_baseline = m_typed;
        Q_EMIT changed();
    }
}

bool SettingsModel::submitText(const QString &text)
{
    const QString typed = text.trimmed();
    const QString key = m_editKey;
    if (typed.isEmpty() && key != QLatin1String("colors")) {
        setMessage(u"Nothing was typed"_s);
        return false;
    }
    go(u"rows"_s);
    if (key == QLatin1String("colors")) {
        QJsonArray colors;
        for (const QString &each : typed.split(QLatin1Char(','))) {
            if (!each.trimmed().isEmpty()) {
                colors.append(each.trimmed());
            }
        }
        // Empty: the default colours. The service checks the rest.
        if (colors.isEmpty()) {
            reset({key});
        } else {
            change({{key, colors}}, true);
        }
    } else if (key == QLatin1String("address")) {
        m_address = typed;
        if (m_token.isEmpty() && !m_homeAssistant.value(u"token_saved"_s).toBool()) {
            setMessage(u"Now type the access token"_s);
        } else {
            saveCredentials(m_address, m_token);
        }
    } else {
        m_token = typed;
        saveCredentials(m_address, m_token);
    }
    return true;
}

void SettingsModel::saveCredentials(const QString &address, const QString &token)
{
    m_busy = true;
    setMessage(u"Logging in to Home Assistant…"_s);
    Q_EMIT request(u"SaveCredentials"_s, {address, token});
}

void SettingsModel::startTest()
{
    m_testing = true;
    m_level = 0;
    Q_EMIT levelChanged();
    Q_EMIT request(u"TestMicrophone"_s, {true});
    m_renew.start();
    setMessage(u"Speak now: the bar shows how loud the microphone hears you"_s);
}

void SettingsModel::stopTest()
{
    m_testing = false;
    m_renew.stop();
    m_level = 0;
    Q_EMIT levelChanged();
    Q_EMIT request(u"TestMicrophone"_s, {false});
    setMessage(QString());
}

void SettingsModel::go(const QString &page, int item)
{
    // The on-screen keyboard goes with the text entry, and so does the text (a token typed into it
    // is held only until it is saved, by submitText).
    if (m_keyboardShown) {
        showKeyboard(false);
    }
    if (page != QLatin1String("entry")) {
        m_editText.clear();
    }
    m_page = page;
    m_item = item;
    m_entryButton = -1;
    m_typed = m_editText;
    m_baseline = m_editText;
    m_message.clear();
    Q_EMIT changed();
    Q_EMIT focusChanged();
    Q_EMIT fieldReset();
}

void SettingsModel::setMessage(const QString &message)
{
    m_message = message;
    Q_EMIT changed();
}

void SettingsModel::refresh()
{
    Q_EMIT request(u"GetSettings"_s, {});
}

// From the service.

void SettingsModel::applySnapshot(const QJsonObject &result)
{
    const bool wasConnected = m_state.value(u"home_assistant"_s)[u"connected"_s].toBool();
    m_settings = result.value(u"settings"_s).toObject();
    for (auto it = m_pending.begin(); it != m_pending.end(); ++it) {
        m_settings[it.key()] = it.value(); // not sent yet: what the person sees stays
    }
    m_defaults = result.value(u"defaults"_s).toObject();
    m_state = result.value(u"state"_s).toObject();
    m_homeAssistant = result.value(u"home_assistant"_s).toObject();
    const bool wasWarned = warned();
    const QJsonValue checked = m_updates.value(u"checked"_s);
    m_updates = result.value(u"updates"_s).toObject();
    if (m_updates.value(u"checked"_s) != checked) {
        m_message.clear(); // an update run has ended: it is not about to install any more
    }
    if (const int by = int(warned()) - int(wasWarned); by != 0) {
        // The warning came or went above the updates' rows: the focus stays on the row it is on. Who was
        // not there yet starts at the top.
        const bool inside = m_section == UpdatesSection && m_page != QLatin1String("sections");
        if (inside || m_rowOf.contains(UpdatesSection)) {
            m_rowOf[UpdatesSection] = std::max(0, (inside ? m_row : m_rowOf.value(UpdatesSection)) + by);
            m_row = m_rowOf.value(m_section);
        }
    }
    if (m_state.value(u"home_assistant"_s)[u"connected"_s].toBool() && !wasConnected) {
        Q_EMIT request(u"Pipelines"_s, {});
    }
}

void SettingsModel::replied(const QString &method, const QJsonObject &reply)
{
    const bool ok = reply.value(u"ok"_s).toBool();
    const QJsonObject result = reply.value(u"result"_s).toObject();
    const QString problem = sentence(reply.value(u"error"_s)[u"message"_s].toString());
    if (method == QLatin1String("TestConnection") || method == QLatin1String("SaveCredentials") || method == QLatin1String("ForgetHomeAssistant")) {
        m_busy = false;
    }
    if (method == QLatin1String("TestMicrophone") && !ok) {
        m_testing = false;
        m_renew.stop();
    }
    if (!ok) {
        setMessage(problem.isEmpty() ? u"The assistant did not answer"_s : problem);
        if (method == QLatin1String("Configure") || method == QLatin1String("Reset") || method == QLatin1String("Execute")
            || method == QLatin1String("SetAutomaticUpdates")) {
            refresh(); // show what really is set
        }
        return;
    }
    if (method == QLatin1String("GetSettings")) {
        applySnapshot(result);
    } else if (method == QLatin1String("Pipelines")) {
        m_pipelines = result.value(u"pipelines"_s).toArray();
        m_preferred = result.value(u"preferred"_s).toString();
    } else if (method == QLatin1String("Microphones")) {
        m_microphones = result.value(u"microphones"_s).toArray();
    } else if (method == QLatin1String("Configure") || method == QLatin1String("Reset")) {
        applySnapshot({{u"settings"_s, result.value(u"settings"_s)},
                       {u"defaults"_s, m_defaults},
                       {u"state"_s, m_state},
                       {u"home_assistant"_s, m_homeAssistant},
                       {u"updates"_s, m_updates}});
    } else if (method == QLatin1String("TestConnection") || method == QLatin1String("SaveCredentials")) {
        const QString version = result.value(u"version"_s).toString();
        QString text = method == QLatin1String("SaveCredentials") ? u"Saved. "_s : QString();
        text += version.isEmpty() ? u"Home Assistant accepted the token"_s : u"Home Assistant %1 accepted the token"_s.arg(version);
        if (result.contains(u"warning"_s)) {
            text += u". Warning: "_s + result.value(u"warning"_s).toString();
        }
        if (method == QLatin1String("SaveCredentials")) {
            m_address.clear();
            m_token.clear();
            refresh();
        }
        m_message = text;
    } else if (method == QLatin1String("ForgetHomeAssistant")) {
        m_message = u"Home Assistant is forgotten"_s;
        refresh();
    } else if (method == QLatin1String("UpdateNow")) {
        m_message = u"The update has started: it installs as soon as nothing is showing"_s;
        refresh();
    } else if (method == QLatin1String("SetAutomaticUpdates")) {
        refresh();
    } else if (method == QLatin1String("Execute") && result.isEmpty()) {
        m_message = u"Listening: say something"_s;
    } else if (method == QLatin1String("Execute")) {
        refresh();
    }
    Q_EMIT changed();
}

void SettingsModel::setServiceRunning(bool running)
{
    m_running = running;
    if (running) {
        m_message.clear();
        refresh();
        Q_EMIT request(u"Microphones"_s, {});
    } else {
        m_state = {};
        m_message = u"The assistant is not running"_s;
        m_testing = false;
        m_renew.stop();
    }
    Q_EMIT changed();
}

void SettingsModel::setBridgePresent(bool present)
{
    m_bridge = present;
    Q_EMIT changed();
}

void SettingsModel::setLevel(qreal level)
{
    if (m_testing) {
        m_level = std::clamp(level, 0.0, 1.0);
        Q_EMIT levelChanged();
    }
}
