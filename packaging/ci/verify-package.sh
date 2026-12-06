#!/bin/sh
# Install the release files in OUT the way get.sh does on a television, and run them:
#
#   sh packaging/ci/verify-package.sh OUT VERSION
#
# Runs as root in the CI container after build-release.sh. The files are checked against
# SHA256SUMS, the source tarball is unpacked and its install.sh installs the wheel and the prebuilt
# overlay as an ordinary user with a fresh home and umask 002. systemctl, xdg-mime and
# update-desktop-database are stand-ins that only record their arguments (there is no user session
# here). Then the installed launcher must report VERSION, and the installed service must start on a
# private bus, with the installed overlay and stand-ins for the PipeWire tools, until it says that
# it is running, and end cleanly on SIGTERM.
set -eu

[ $# -eq 2 ] || { echo "Usage: verify-package.sh OUT VERSION" >&2; exit 2; }
out=$(CDPATH='' cd -- "$1" && pwd)
version=$2
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
user=assist-ci

work=$(mktemp -d "${TMPDIR:-/tmp}/plasma-assist-verify.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/release" "$work/source" "$work/stubs" "$work/home" "$work/tmp"
cp "$out"/* "$work/release/"
(cd "$work/release" && sha256sum -c SHA256SUMS)
tar -xzf "$work/release/plasma-assist-$version-source.tar.gz" -C "$work/source" --strip-components=1
for tool in systemctl xdg-mime update-desktop-database; do
    cp "$root/tests/fixtures/install/stub-tool.sh" "$work/stubs/$tool"
done
cp "$root"/tests/fixtures/bin/pw-* "$root/tests/fixtures/bin/wpctl" "$work/stubs/"
echo '{"volumes": {}, "nodes": [], "sources": []}' > "$work/pw.json"
chmod 755 "$work" "$work"/stubs/*
chmod -R a+rX "$work"
id "$user" >/dev/null 2>&1 || useradd --create-home "$user"
chown "$user" "$work/home" "$work/tmp" "$work/pw.json"
touch "$work/calls.log"
chown "$user" "$work/calls.log"

# as_user COMMAND...: as the ordinary user, with nothing from this environment but these.
as_user() {
    runuser -u "$user" -- env -i PATH="$work/stubs:/usr/bin:/bin" HOME="$work/home" LANG=C.UTF-8 \
        TMPDIR="$work/tmp" STUB_LOG="$work/calls.log" STUB_PW_STATE="$work/pw.json" "$@"
}

echo "== install"
# The single quotes are for the inner shell, which sets umask 002 as on a television.
# shellcheck disable=SC2016
output=$(as_user sh -c 'umask 002 && exec sh "$0" "$@"' "$work/source/packaging/install.sh" \
    --wheel "$work/release/plasma_assist-$version-py3-none-any.whl" \
    --overlay "$work/release/plasma-assist-$version-x86_64.tar.gz" 2>&1) || { echo "$output"; exit 1; }
echo "$output"
case "$output" in
    *"Built the overlay"*|*"could not be installed"*)
        echo "The release's own overlay was not installed" >&2; exit 1 ;;
esac
data=$work/home/.local/share/plasma-assist
release=$data/releases/$version
test "$(readlink "$data/current")" = "$release"
test "$(stat -c %a "$work/home/.config/plasma-assist")" = 700

echo "== the launcher"
reported=$(as_user "$work/home/.local/bin/plasma-assist" version)
[ "$reported" = "$version" ] || { echo "The launcher reports $reported, not $version" >&2; exit 1; }
as_user "$release/bin/plasma-assist-overlay" --version

echo "== the service, on a private bus"
log=$work/tmp/voice.log
# The single quotes are for the inner shell, which runs on the private bus.
# shellcheck disable=SC2016
as_user QT_QPA_PLATFORM=offscreen PLASMA_ASSIST_OVERLAY="$release/bin/plasma-assist-overlay" \
    dbus-run-session -- sh -c '
        "$0" >"$1" 2>&1 &
        voice=$!
        tries=0
        until grep -q "is running" "$1"; do
            kill -0 "$voice" 2>/dev/null || { cat "$1"; echo "The service ended" >&2; exit 1; }
            tries=$((tries + 1))
            [ "$tries" -lt 300 ] || { cat "$1"; echo "The service did not start" >&2; exit 1; }
            sleep 0.2
        done
        kill -TERM "$voice"
        wait "$voice" || { cat "$1"; echo "The service did not end cleanly" >&2; exit 1; }
        cat "$1"
    ' "$data/current/venv/bin/plasma-assist-voice" "$log"
echo "Plasma Assist $version installs from its release files and starts"
