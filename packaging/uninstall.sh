#!/bin/sh
# Remove Plasma Assist for the current user: stop it, and remove its units, its D-Bus activation
# file, its link handler, its launcher, every release and its state (the volumes it still had to
# put back). The settings and the Home Assistant
# credentials in ~/.config/plasma-assist are kept.
set -eu

data=${XDG_DATA_HOME:-$HOME/.local/share}/plasma-assist
config=${XDG_CONFIG_HOME:-$HOME/.config}/plasma-assist
state=${XDG_STATE_HOME:-$HOME/.local/state}/plasma-assist
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
activation=${XDG_DATA_HOME:-$HOME/.local/share}/dbus-1/services/org.bigscreen.Assist.service
applications=${XDG_DATA_HOME:-$HOME/.local/share}/applications

# shellcheck source=packaging/services.sh
. "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/services.sh"
# Without systemd the suite stops them, unless it runs this and has done so.
if [ -f "$data/services.json" ] && [ "$called" -eq 0 ]; then
    for unit in plasma-assist-update.timer plasma-assist.service; do
        if suite_knows "$unit" && ! run_suite service disable "$unit"; then
            echo "Could not stop $unit; installed files were kept. Fix the service error and retry uninstall.sh." >&2
            exit 1
        fi
    done
fi
for unit in plasma-assist-update.timer plasma-assist.service; do
    if [ -f "$units/$unit" ] && ! systemctl --user disable --now "$unit"; then
        echo "Could not stop $unit; installed files were kept. Fix the user service error and retry uninstall.sh." >&2
        exit 1
    fi
done
rm -f "$units/plasma-assist.service" "$units/plasma-assist-update.service" "$units/plasma-assist-update.timer"
[ -f "$data/services.json" ] || systemctl --user daemon-reload 2>/dev/null || true
rm -f "$activation" "$applications/plasma-assist.desktop" \
    "$applications/plasma-assist-settings.desktop" "$HOME/.local/bin/plasma-assist"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$applications" || true
fi
rm -rf "$data" "$state"

echo "Plasma Assist is removed."
if [ -d "$config" ]; then
    echo "Your settings and Home Assistant credentials are kept in $config; remove that folder to forget them."
fi
