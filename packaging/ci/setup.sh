#!/bin/sh
# Prepares the CI container (ubuntu:24.04 plus the KDE neon user archive) to build and test the
# overlay. Runs as root inside the container only.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
fingerprint=444DABCF3667D0283F894EDDE6D4736255751E5D

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends ca-certificates gpg >/dev/null

# The committed key must be the one whose fingerprint is written here.
found=$(gpg --show-keys --with-colons "$here/neon-archive.asc" | awk -F: '$1 == "fpr" { print $10; exit }')
if [ "$found" != "$fingerprint" ]; then
    echo "neon-archive.asc has fingerprint $found, expected $fingerprint" >&2
    exit 1
fi
install -D -m 0644 "$here/neon-archive.asc" /etc/apt/keyrings/neon-archive.asc
echo "deb [signed-by=/etc/apt/keyrings/neon-archive.asc] http://archive.neon.kde.org/user noble main" \
    > /etc/apt/sources.list.d/neon.list
apt-get update -qq

packages="build-essential cmake ninja-build git python3 python3-venv dbus-daemon gcovr clang-format
qt6-base-dev qt6-declarative-dev qt6-shadertools qt6-wayland liblayershellqtinterface-dev"
if apt-cache show qt6-shadertools-dev >/dev/null 2>&1; then
    packages="$packages qt6-shadertools-dev"
fi
# shellcheck disable=SC2086 # the list is split on purpose
apt-get install -y -qq --no-install-recommends $packages >/dev/null
echo "Qt $(qtpaths6 --qt-version 2>/dev/null || echo unknown) installed"
