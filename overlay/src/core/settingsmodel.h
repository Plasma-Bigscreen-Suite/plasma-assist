#pragma once

#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QObject>
#include <QRectF>
#include <QTimer>
#include <QVariantList>
#include <QVariantMap>

// The settings window's model and its navigation, for a remote with six keys: Up, Down, Left,
// Right, OK and Back. The window has a column of sections, the selected section's rows, and
// sub-pages (the values of a choice, a text entry, a confirmation). Every key goes to key(); this
// class decides what it does, so the view (qml/Settings.qml) only shows what is exposed here.
// Nothing here talks to D-Bus: what the service must do is sent as `request(method, arguments)` (a
// method of org.bigscreen.Assist.Local, or "Execute"), and its answer comes back through replied().
//
// Pages: "sections", "rows", and the sub-pages "choices", "entry" and "confirm". Back leaves a
// sub-page without applying, then goes from the rows to the sections, then closes the window.
//
// The access token is write-only: it is held here from the moment it is typed until it is saved,
// and no property ever shows it.
//
// The text entry has the text field and buttons under it. The on-screen keyboard is asked for only
// by OK on the field (keyboardRequested), never by the focus alone, so a keyboard attached to the
// television types straight in; the window (settingsapp.cpp) passes the request to Qt's input
// method and tells this model when the keyboard was closed and which part of the window it covers.
class SettingsModel : public QObject
{
    Q_OBJECT
    // The sections {"key", "title", "icon"} and the selected one. The updates' icon is a warning while
    // a release could not be installed.
    Q_PROPERTY(QVariantList sections READ sections NOTIFY changed)
    Q_PROPERTY(int section READ section NOTIFY changed)
    Q_PROPERTY(QString page READ page NOTIFY changed)
    // The selected section's rows {"key", "label", "hint", "value", "kind", "enabled"}. Kinds:
    // "switch", "choice", "stepper", "text", "secret", "action", "hold", "danger". A release that could
    // not be installed has a row of its own above the updates', the only one with an "icon".
    Q_PROPERTY(QVariantList rows READ rows NOTIFY changed)
    Q_PROPERTY(int row READ row NOTIFY changed)
    // A sub-page: its title, one line about it, its items {"label", "selected", "destructive"} and
    // the focused item.
    Q_PROPERTY(QString pageTitle READ pageTitle NOTIFY changed)
    Q_PROPERTY(QString pageHint READ pageHint NOTIFY changed)
    Q_PROPERTY(QVariantList items READ items NOTIFY changed)
    Q_PROPERTY(int item READ item NOTIFY changed)
    // The text entry: the text it opens with (fieldReset() asks the view to put it in), whether it
    // is the token, example text and Qt::InputMethodHints for the on-screen keyboard.
    Q_PROPERTY(QString editText READ editText NOTIFY changed)
    Q_PROPERTY(bool editSecret READ editSecret NOTIFY changed)
    Q_PROPERTY(QString editPlaceholder READ editPlaceholder NOTIFY changed)
    Q_PROPERTY(int editHints READ editHints NOTIFY changed)
    // The entry's buttons under the field ("Save", "Clear" where an empty value means something,
    // "Cancel") and the one with the focus; -1 while the text field has it.
    Q_PROPERTY(QStringList entryButtons READ entryButtons NOTIFY changed)
    Q_PROPERTY(int entryButton READ entryButton NOTIFY changed)
    // Whether the on-screen keyboard was asked for, and the part of the window it covers while it
    // is (empty otherwise, or when the input method does not say).
    Q_PROPERTY(bool keyboardShown READ keyboardShown NOTIFY changed)
    Q_PROPERTY(QRectF keyboardRect READ keyboardRect NOTIFY changed)
    // What OK, Back, Left and Right do now, for the hint bar.
    Q_PROPERTY(QString hint READ hint NOTIFY changed)
    // The last result or problem, one line; cleared on every page change.
    Q_PROPERTY(QString message READ message NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool serviceRunning READ serviceRunning NOTIFY changed)
    // Lines {"label", "value"}: version, service, bridge, Home Assistant, voice assistant,
    // microphone, wake word, the last turn.
    Q_PROPERTY(QVariantList status READ status NOTIFY changed)
    Q_PROPERTY(bool testing READ testing NOTIFY changed)
    Q_PROPERTY(qreal level READ level NOTIFY levelChanged)
    // The overlay as it would look with these settings, shown with the Look section.
    Q_PROPERTY(bool previewShown READ previewShown NOTIFY changed)
    Q_PROPERTY(QVariantMap preview READ preview NOTIFY changed)
    // The window follows the motion, overscan and text size settings too.
    Q_PROPERTY(int motionMs READ motionMs NOTIFY changed)
    Q_PROPERTY(double overscan READ overscan NOTIFY changed)
    Q_PROPERTY(double textScale READ textScale NOTIFY changed)

public:
    explicit SettingsModel(QObject *parent = nullptr);

    QVariantList sections() const;
    int section() const { return m_section; }
    QString page() const { return m_page; }
    QVariantList rows() const;
    int row() const { return m_row; }
    QString pageTitle() const;
    QString pageHint() const;
    QVariantList items() const;
    int item() const { return m_item; }
    QString editText() const { return m_editText; }
    bool editSecret() const { return m_editKey == QLatin1String("token"); }
    QString editPlaceholder() const;
    int editHints() const;
    QStringList entryButtons() const;
    int entryButton() const;
    bool keyboardShown() const;
    QRectF keyboardRect() const;
    QString hint() const;
    QString message() const { return m_message; }
    bool busy() const { return m_busy; }
    bool serviceRunning() const { return m_running; }
    QVariantList status() const;
    bool testing() const { return m_testing; }
    qreal level() const { return m_level; }
    bool previewShown() const;
    QVariantMap preview() const;
    // How long a transition takes, from the `motion` setting: 160 ms, half of it, or none.
    int motionMs() const;
    double overscan() const;
    double textScale() const;

    // A key from the remote (Qt::Key); `autoRepeat` while it is held. True when it was used.
    Q_INVOKABLE bool key(int key, bool autoRepeat = false);
    // A key let go of: the microphone test runs while OK is held.
    Q_INVOKABLE void release(int key, bool autoRepeat = false);
    // Save in the text entry. False (and a message) when nothing was typed; the entry stays open.
    Q_INVOKABLE bool submitText(const QString &text);
    // The text field's text, after every change. Kept only while the entry is open.
    Q_INVOKABLE void edited(const QString &text);
    // From the input method: the on-screen keyboard was closed (by its own key), and the part of
    // the window it covers.
    void keyboardHidden();
    void setKeyboardRect(const QRectF &rect);

    // From the service.
    void replied(const QString &method, const QJsonObject &reply);
    void setServiceRunning(bool running);
    void setBridgePresent(bool present);
    void setLevel(qreal level);
    // Waits this long after the last Left or Right on a number before sending it (for tests).
    void setSendDelay(int ms) { m_sender.setInterval(ms); }

    // What the rows of every section are, in order: {"section", "key", "kind"}; without the warning.
    static QList<QVariantMap> layout();

Q_SIGNALS:
    void changed();
    // The page changed: the view gives the keys back to the window, or to the text entry.
    void focusChanged();
    void levelChanged();
    void request(const QString &method, const QVariantList &arguments);
    // Show (true) or hide the on-screen keyboard.
    void keyboardRequested(bool shown);
    // The view puts editText into the text field.
    void fieldReset();
    void closeRequested();

private:
    struct Choice {
        QString label;
        QJsonValue value;
    };

    QString rowKey() const;
    QString rowKind() const;
    QString display(const QString &key) const;
    QString updateText(const QString &key) const;
    // The release that could not be installed {"version", "kind", "details"}; empty when there is none.
    QJsonObject updateProblem() const;
    bool warned() const;
    QString updateWarning() const;
    QString hintOf(const QString &key, const QString &help) const;
    QString label(const QString &key, const QJsonValue &value) const;
    QList<Choice> choicesFor(const QString &key) const;
    QJsonValue value(const QString &key) const;
    static QJsonValue valueIn(const QJsonObject &settings, const QString &key);

    void moveSection(int delta);
    void moveRow(int delta);
    void stepRow(int delta, bool autoRepeat);
    void activateRow();
    void chooseItem();
    void pick(const QString &key, const QJsonValue &chosen);
    void change(const QJsonObject &values, bool now);
    void reset(const QJsonArray &keys);
    void execute(const QJsonObject &command);
    void openEntry(const QString &key, const QString &text);
    bool entryKey(int key);
    void focusEntry(int button);
    void showKeyboard(bool shown);
    void save();
    void saveCredentials(const QString &address, const QString &token);
    void startTest();
    void stopTest();
    void go(const QString &page, int item = 0);
    void setMessage(const QString &message);
    void refresh();
    void flush();
    void applySnapshot(const QJsonObject &result);

    int m_section = 0;
    QString m_page = QStringLiteral("sections");
    int m_row = 0;
    QHash<int, int> m_rowOf;
    int m_item = 0;
    int m_repeats = 0;
    QString m_editKey;
    QString m_editText;
    // The text entry: the focused button (-1: the field), the on-screen keyboard, the field's text
    // now, and its text when the field last got the focus or was last saved (OK saves only a
    // changed text; on an unchanged one it opens the keyboard).
    int m_entryButton = -1;
    bool m_keyboardShown = false;
    QRectF m_keyboardRect;
    QString m_typed;
    QString m_baseline;
    QString m_confirmKey;
    QString m_message;
    bool m_busy = false;
    bool m_running = false;
    bool m_bridge = false;
    bool m_testing = false;
    qreal m_level = 0;

    QJsonObject m_settings;
    QJsonObject m_defaults;
    QJsonObject m_state;
    QJsonObject m_homeAssistant;
    QJsonObject m_updates;
    QJsonObject m_pending;
    QJsonArray m_pipelines;
    QString m_preferred;
    QJsonArray m_microphones;
    QString m_address; // typed, not saved yet
    QString m_token; // typed, not saved yet; never shown
    QTimer m_sender;
    QTimer m_renew;
};
