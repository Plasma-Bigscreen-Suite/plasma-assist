#pragma once

#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QObject>
#include <QTimer>
#include <QVariantList>
#include <QVariantMap>

// Everything the settings window shows and decides, driven by six keys: Up, Down, Left, Right, OK and
// Back. The window's QML only binds to these properties and passes key presses to press() and
// release(). Nothing here talks to D-Bus: what the service must do is sent as `request(method,
// arguments)` (a method of org.bigscreen.Assist.Local, or "Execute"), and its answer comes back
// through replied().
//
// Areas, from the outside in: "sections" (the left column), "rows" (the section's settings),
// and the sub-pages "choices" (a list to pick from), "editor" (text with the on-screen keyboard)
// and "confirm" (a question whose answer starts on Cancel). Back leaves a sub-page without
// applying, then goes from the rows to the sections, then closes the window.
//
// The access token is write-only: it is held here from the moment it is typed until it is saved,
// and no property ever shows it.
class SettingsModel : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QVariantList sections READ sections CONSTANT)
    Q_PROPERTY(int section READ section NOTIFY changed)
    Q_PROPERTY(QString area READ area NOTIFY changed)
    Q_PROPERTY(QVariantList rows READ rows NOTIFY changed)
    Q_PROPERTY(int row READ row NOTIFY changed)
    Q_PROPERTY(QVariantList choices READ choices NOTIFY changed)
    Q_PROPERTY(int choice READ choice NOTIFY changed)
    Q_PROPERTY(QString pageTitle READ pageTitle NOTIFY changed)
    Q_PROPERTY(QString editText READ editText NOTIFY changed)
    Q_PROPERTY(bool editSecret READ editSecret NOTIFY changed)
    Q_PROPERTY(int editHints READ editHints NOTIFY changed)
    Q_PROPERTY(QString confirmText READ confirmText NOTIFY changed)
    Q_PROPERTY(bool confirmYes READ confirmYes NOTIFY changed)
    Q_PROPERTY(QString hint READ hint NOTIFY changed)
    Q_PROPERTY(QString message READ message NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool serviceRunning READ serviceRunning NOTIFY changed)
    Q_PROPERTY(QVariantList status READ status NOTIFY changed)
    Q_PROPERTY(bool testing READ testing NOTIFY changed)
    Q_PROPERTY(qreal level READ level NOTIFY levelChanged)
    Q_PROPERTY(QVariantMap preview READ preview NOTIFY changed)
    Q_PROPERTY(int fade READ fade NOTIFY changed)

public:
    explicit SettingsModel(QObject *parent = nullptr);

    QVariantList sections() const;
    int section() const { return m_section; }
    QString area() const { return m_area; }
    QVariantList rows() const;
    int row() const { return m_row; }
    QVariantList choices() const;
    int choice() const { return m_choice; }
    QString pageTitle() const;
    QString editText() const { return m_editText; }
    bool editSecret() const { return m_editKey == QLatin1String("token"); }
    // Qt::InputMethodHints for the on-screen keyboard: a URL, a secret, or plain text.
    int editHints() const;
    QString confirmText() const;
    bool confirmYes() const { return m_confirmYes; }
    QString hint() const;
    QString message() const { return m_message; }
    bool busy() const { return m_busy; }
    bool serviceRunning() const { return m_running; }
    QVariantList status() const;
    bool testing() const { return m_testing; }
    qreal level() const { return m_level; }
    QVariantMap preview() const;
    // How long a transition takes, from the `motion` setting: 160 ms, half of it, or none.
    int fade() const;

    // A key, as Qt names it. True when it was used.
    Q_INVOKABLE bool press(int key, bool autoRepeat = false);
    Q_INVOKABLE void release(int key, bool autoRepeat = false);
    // OK in the text editor.
    Q_INVOKABLE void submit(const QString &text);

    // From the service.
    void replied(const QString &method, const QJsonObject &reply);
    void setServiceRunning(bool running);
    void setBridgePresent(bool present);
    void setLevel(qreal level);
    // Waits this long after the last Left or Right on a number before sending it (for tests).
    void setSendDelay(int ms) { m_sender.setInterval(ms); }

    // What the rows of every section are, in order: {"section", "key", "kind"}.
    static QList<QVariantMap> layout();

Q_SIGNALS:
    void changed();
    void levelChanged();
    void request(const QString &method, const QVariantList &arguments);
    void closeRequested();

private:
    struct Choice {
        QString label;
        QJsonValue value;
    };

    QString rowKey() const;
    QString rowKind() const;
    QString display(const QString &key) const;
    QString defaultText(const QString &key) const;
    QList<Choice> choicesFor(const QString &key) const;
    int currentChoice(const QString &key) const;
    QJsonValue value(const QString &key) const;

    bool pressRows(int key, bool autoRepeat);
    void moveRow(int delta);
    void stepRow(int delta, bool autoRepeat);
    void activateRow();
    void pick(const QString &key, const QJsonValue &chosen);
    void change(const QJsonObject &values, bool now);
    void execute(const QJsonObject &command);
    void openEditor(const QString &key, const QString &text);
    void saveCredentials(const QString &address, const QString &token);
    void startTest();
    void stopTest();
    void confirm();
    void setArea(const QString &area);
    void setMessage(const QString &message);
    void refresh();
    void flush();
    void applySnapshot(const QJsonObject &result);

    int m_section = 0;
    QString m_area = QStringLiteral("rows");
    int m_row = 0;
    QHash<int, int> m_rowOf;
    int m_choice = 0;
    QString m_editKey;
    QString m_editText;
    QString m_confirmKey;
    bool m_confirmYes = false;
    QString m_message;
    bool m_busy = false;
    bool m_running = false;
    bool m_bridge = false;
    bool m_testing = false;
    qreal m_level = 0;
    int m_repeats = 0;

    QJsonObject m_settings;
    QJsonObject m_defaults;
    QJsonObject m_state;
    QJsonObject m_homeAssistant;
    QJsonObject m_pending;
    QJsonArray m_pipelines;
    QString m_preferred;
    QJsonArray m_microphones;
    QString m_address; // typed, not saved yet
    QString m_token; // typed, not saved yet; never shown
    QTimer m_sender;
    QTimer m_renew;
};
