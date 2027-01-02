#!/bin/sh
# Install or upgrade Plasma Assist from its latest release, with one line:
#
#   curl -fsSL https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/latest/download/get.sh | sh
#
# Options are passed on to the release's install.sh, after "sh -s --":
#
#   curl -fsSL .../get.sh | sh -s -- --no-auto-update
#
# PLASMA_ASSIST_VERSION=v1.2.3 installs that release instead of the latest.
# Nothing here runs as root. Every file is checked against the release's SHA256SUMS first.
set -eu

# All of it is in a function, so a download that stops halfway runs nothing.
main() {
    repo=Plasma-Bigscreen-Suite/plasma-assist
    tag=${PLASMA_ASSIST_VERSION:-}

    for tool in curl tar python3; do
        command -v "$tool" >/dev/null 2>&1 || { echo "get.sh needs $tool" >&2; exit 1; }
    done

    if [ -z "$tag" ]; then
        # The page of the latest release redirects to that release, whose address ends in its tag.
        page=$(curl -fsSL -o /dev/null -w '%{url_effective}' "https://github.com/$repo/releases/latest") || page=
        case "$page" in
            */releases/tag/*) tag=${page##*/} ;;
            *) echo "Cannot find the latest release of $repo. Is this computer online?" >&2; exit 1 ;;
        esac
    fi
    version=${tag#v}
    case "$version" in
        ''|*[!0-9A-Za-z.+-]*) echo "Not a release: $tag" >&2; exit 1 ;;
    esac

    work=$(mktemp -d "${TMPDIR:-/tmp}/plasma-assist.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    wheel=plasma_assist-$version-py3-none-any.whl
    overlay=plasma-assist-$version-x86_64.tar.gz
    source=plasma-assist-$version-source.tar.gz

    echo "Downloading Plasma Assist $version"
    for asset in SHA256SUMS "$wheel" "$overlay" "$source"; do
        curl -fsSL -o "$work/$asset" "https://github.com/$repo/releases/download/$tag/$asset" || {
            echo "Cannot download $asset of release $tag." >&2; exit 1; }
    done

    # With Python, which the assistant needs anyway: sha256sum's options differ between systems.
    # -I: never a module of the directory this runs in.
    checked=0
    python3 -I - "$work" "$wheel" "$overlay" "$source" <<'PY' || checked=$?
import hashlib, os, sys
folder, *names = sys.argv[1:]
with open(os.path.join(folder, "SHA256SUMS")) as stream:
    lines = [line.split() for line in stream]
listed = {line[1].lstrip("*"): line[0].lower() for line in lines if len(line) == 2}
if not set(names) <= set(listed):
    sys.exit(3)
for name in names:
    with open(os.path.join(folder, name), "rb") as stream:
        if hashlib.sha256(stream.read()).hexdigest() != listed[name]:
            sys.exit(1)
PY
    case "$checked" in
        0) ;;
        3) echo "The release's checksums do not cover all three files. Nothing was installed." >&2; exit 1 ;;
        *) echo "The downloaded files do not match the release's checksums. Nothing was installed." >&2; exit 1 ;;
    esac

    mkdir "$work/source"
    tar -xzf "$work/$source" -C "$work/source" --strip-components=1
    sh "$work/source/packaging/install.sh" --wheel "$work/$wheel" --overlay "$work/$overlay" "$@"
}

main "$@"
