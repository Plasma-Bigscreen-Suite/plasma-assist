#!/bin/sh
# Make RELEASE the one that runs: point `current` at it in one step, write the launcher, and copy
# the units, the D-Bus activation file, the link handler and the settings launcher from it. Without
# systemd services.json takes the place of the units. It starts and stops nothing, but for services that
# systemd gives up. install.sh says in PLASMA_ASSIST_SERVICES what runs them (services.sh); otherwise it
# stays what it is.
#
#   sh activate.sh ~/.local/share/plasma-assist/releases/1.2.3
#
# Keeps the release it switched away from (a process may still be running from it, and the
# updater goes back to it when the new one is unhealthy); removes the ones before that.
set -eu

[ $# -eq 1 ] || { echo "Usage: activate.sh RELEASE" >&2; exit 2; }
release=$(CDPATH= cd -- "$1" 2>/dev/null && pwd) || { echo "No release at $1" >&2; exit 1; }
[ -x "$release/venv/bin/plasma-assist" ] || { echo "Not an installed release: $release" >&2; exit 1; }

data=${XDG_DATA_HOME:-$HOME/.local/share}/plasma-assist
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
activation=${XDG_DATA_HOME:-$HOME/.local/share}/dbus-1/services/org.bigscreen.Assist.service
applications=${XDG_DATA_HOME:-$HOME/.local/share}/applications
launcher=$HOME/.local/bin/plasma-assist
packaging=$release/share/plasma-assist/packaging
case "$data" in
    *'|'*|*'&'*|*'\'*) echo "Cannot install under $data" >&2; exit 1 ;;
esac

# This script's own folder: of a release before this one, only the files are used.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
rules=$here/fits.awk
# shellcheck source=packaging/programs.sh
. "$here/programs.sh"
# shellcheck source=packaging/services.sh
. "$here/services.sh"
services=${PLASMA_ASSIST_SERVICES:-$(recorded_services)}
if [ "$services" != systemd ] && [ ! -f "$packaging/services.json.in" ]; then
    echo "Plasma Assist $(basename -- "$release") runs under systemd only, which has no part here." >&2
    exit 1
fi
[ "$services" = systemd ] || [ ! -f "$units/plasma-assist.service" ] || leave_systemd
# The programs of the release in $1 are read before anything starts them: an earlier release's service
# starts what is in bin/, whatever it is. What does not fit this system is moved out of its way, and back
# when it does fit. One that is running now is left alone.
check_programs() {
    about=$1/share/plasma-assist
    if [ ! -d "$1/bin" ] && [ -d "$1/bin.unfit" ]; then
        mv "$1/bin.unfit" "$1/bin"
        rm -f "$about/NO_OVERLAY"
    fi
    [ -e "$1/bin/plasma-assist-overlay" ] || return 0
    unfit=$(misfit "$1")
    [ -n "$unfit" ] && ! showing "$1" || return 0
    rm -rf "$1/bin.unfit"
    mv "$1/bin" "$1/bin.unfit"
    mkdir -p "$about"
    echo "its programs are switched off: $unfit" >"$about/NO_OVERLAY"
    echo "The overlay of Plasma Assist $(basename -- "$1") is switched off: $unfit."
}
check_programs "$release"

previous=$(readlink "$data/current" 2>/dev/null || true)
ln -sfn "$release" "$data/current.new"
mv -T "$data/current.new" "$data/current"

# What this release needs, for the suite (its contracts.md, section 16). A link through `current`: going
# back to an earlier release brings back what that one had, which may be none.
ln -sfn current/share/plasma-assist/packaging/requirements.json "$data/requirements.json"

mkdir -p "$(dirname -- "$launcher")" "$applications"
printf '#!/bin/sh\nexec "%s/current/venv/bin/plasma-assist" "$@"\n' "$data" > "$launcher.new"
chmod 755 "$launcher.new"
mv -f "$launcher.new" "$launcher"

if [ "$services" = systemd ]; then
    mkdir -p "$units" "$(dirname -- "$activation")"
    # The units name the default data folder; another XDG_DATA_HOME is written into them.
    for unit in plasma-assist.service plasma-assist-update.service plasma-assist-update.timer; do
        if [ "$data" = "$HOME/.local/share/plasma-assist" ]; then
            cp "$packaging/systemd/$unit" "$units/$unit"
        else
            sed "s|%h/.local/share/plasma-assist|$data|g" "$packaging/systemd/$unit" > "$units/$unit"
        fi
    done
    cp "$packaging/dbus/org.bigscreen.Assist.service" "$activation"
    rm -f "$data/services.json"
else
    sed -e "s|@DATA@|$(printf '%s' "$data" | sed 's/"/\\\\"/g')|g" -e "s|@BACKEND@|$services|" \
        "$packaging/services.json.in" > "$data/services.json.new"
    mv -f "$data/services.json.new" "$data/services.json"
    # The bus could start the service through its unit only.
    rm -f "$units/plasma-assist.service" "$units/plasma-assist-update.service" \
        "$units/plasma-assist-update.timer" "$activation"
fi
sed "s|@LAUNCHER@|$launcher|" "$packaging/plasma-assist.desktop" > "$applications/plasma-assist.desktop"
# "Assist Settings" in the launcher, when this release has the settings window.
if [ -x "$release/bin/plasma-assist-settings" ]; then
    sed "s|@LAUNCHER@|$launcher|" "$packaging/plasma-assist-settings.desktop" \
        > "$applications/plasma-assist-settings.desktop"
else
    rm -f "$applications/plasma-assist-settings.desktop"
fi

[ "$services" != systemd ] || systemctl --user daemon-reload
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$applications" || true
fi
if command -v xdg-mime >/dev/null 2>&1; then
    xdg-mime default plasma-assist.desktop x-scheme-handler/plasma-assist || true
fi

# The one that ran already was made active again: which to go back to is not known here, so keep all.
[ "$previous" != "$release" ] || previous=
for old in "$data"/releases/*; do
    [ -n "$previous" ] || break
    [ -d "$old" ] || continue
    case "$old" in
        "$release"|"$previous"|*.new) ;;
        *) rm -rf "$old" ;;
    esac
done
# Those that are kept, before anything goes back to one of them, maybe with its own scripts.
for old in "$data"/releases/*; do
    case "$old" in
        "$release"|*.new|*.old) ;;
        *) [ ! -d "$old" ] || check_programs "$old" ;;
    esac
done
echo "Plasma Assist $(basename -- "$release") is the active release."
