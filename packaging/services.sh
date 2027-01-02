# shellcheck shell=sh
# What runs the services. Read by install.sh, activate.sh and uninstall.sh, which have set `data`,
# `units` and `suite_command`. `services` is then
#   systemd  its user manager: unit files and systemctl, as it always was
#   suite    `bigscreen-suite service`, which does what systemctl would on any other system
#   none     nothing here; the person is told so
# services.json in the data folder is the record that it is not systemd, and its "backend" which of the
# other two; the updater and the service read it too (suite docs/contracts.md, section 19).
suite_command=$HOME/.local/bin/bigscreen-suite
# 1 when the suite runs this (it says on what): it starts and stops the services itself.
called=0
[ -z "${BIGSCREEN_SERVICE_BACKEND:-}" ] || called=1
# 1 when systemd has them and it was asked that it gives them up.
leaving=0

# Runs the suite's command, for a minute at most: one that hangs must not keep an installation.
run_suite() {
    "$suite_command" "$@" &
    asked=$!
    (
        sleep "${PLASMA_ASSIST_SUITE_SECONDS:-60}"
        kill -9 "$asked"
    ) >/dev/null 2>&1 &
    watch=$!
    ended=0
    wait "$asked" || ended=$?
    kill "$watch" 2>/dev/null || true
    return "$ended"
}
# How the suite answers for unit $1: 0 it is up, 3 it is not, 4 it does not know it, else it cannot say
# (a suite from before `service`), or nothing the suite could start runs it here (9).
suite_status() {
    answer=$(run_suite service status "$1" --json 2>/dev/null) && code=0 || code=$?
    answer=$(printf '%s' "$answer" | tr -d ' \t\n')
    case "$answer" in
        *'"backend":"none"'*|*'"backend":"systemd-user"'*) return 9 ;;
    esac
    return "$code"
}
suite_knows() {
    [ -x "$suite_command" ] || return 1
    suite_status "$1" && code=0 || code=$?
    [ "$code" = 0 ] || [ "$code" = 3 ]
}
# Without a word from the suite: what was written down. Unit files that are there stay in use.
recorded_services() {
    if [ -f "$units/plasma-assist.service" ] || [ ! -f "$data/services.json" ]; then
        echo systemd
        return
    fi
    case "$(tr -d ' \t\n' <"$data/services.json")" in
        *'"backend":"none"'*) if suite_knows plasma-assist.service; then echo suite; else echo none; fi ;;
        *) echo suite ;;
    esac
}
# For an installation: sets `services`, or ends here with nothing changed. What an installation has,
# stays: a shell in a container, over ssh or under su may not see it, and neither may a suite that runs
# there. Leaving systemd takes the word of the person, as in the suite: the exact name of what runs the
# services instead, or auto, which never means none.
choose_services() {
    wanted=${BIGSCREEN_SERVICE_BACKEND:-}
    if [ -f "$units/plasma-assist.service" ]; then
        case "$wanted:${BIGSCREEN_SUITE_SERVICE_BACKEND:-}" in
            systemd-user:*|:*) ;;
            "$wanted:$wanted") leaving=1 ;;
            none:*) wanted=refused ;;
            *:auto) leaving=1 ;;
            *) wanted=refused ;;
        esac
        if [ "$wanted" = refused ]; then
            {
                echo "systemd runs the services of this installation, and BIGSCREEN_SERVICE_BACKEND is $BIGSCREEN_SERVICE_BACKEND."
                echo "Nothing was changed. To take them from systemd on purpose:"
                echo "  BIGSCREEN_SUITE_SERVICE_BACKEND=$BIGSCREEN_SERVICE_BACKEND bigscreen-suite install"
            } >&2
            exit 1
        fi
        if [ "$leaving" -eq 0 ]; then
            services=systemd
            command -v systemctl >/dev/null 2>&1 && return
            {
                echo "systemd runs the services of this installation, and there is no systemctl here."
                echo "Nothing was changed. If this system has no systemd any more, let the suite take them over:"
                echo "  BIGSCREEN_SUITE_SERVICE_BACKEND=auto bigscreen-suite install"
            } >&2
            exit 1
        fi
    fi
    if [ "$called" -eq 1 ]; then
        case "$wanted" in
            systemd-user) services=systemd ;;
            none) services=none ;;
            *) services=suite ;;
        esac
    elif [ -f "$data/services.json" ] && suite_knows plasma-assist.service; then
        services=suite
    elif systemctl --user show-environment >/dev/null 2>&1; then
        services=systemd
    elif [ -x "$suite_command" ]; then
        suite_status plasma-assist.service && code=0 || code=$?
        case "$code" in
            0|3|4) services=suite ;;
            *) services=none ;;
        esac
    else
        services=none
    fi
}
# Stops the units and takes them out of systemd, before anything of theirs is removed: a unit whose file
# is gone cannot be disabled, and its links stay. Without a manager that answers, the links go by hand.
leave_systemd() {
    if systemctl --user show-environment >/dev/null 2>&1; then
        for unit in plasma-assist-update.timer plasma-assist.service; do
            [ ! -f "$units/$unit" ] || systemctl --user disable --now "$unit" || {
                echo "Could not disable $unit; systemd keeps the services, and nothing was switched." >&2
                exit 1
            }
        done
    fi
    for link in "$units"/*.wants/plasma-assist.service "$units"/*.wants/plasma-assist-update.timer; do
        [ -L "$link" ] || continue
        rm -f "$link"
        rmdir "${link%/*}" 2>/dev/null || true
    done
}
