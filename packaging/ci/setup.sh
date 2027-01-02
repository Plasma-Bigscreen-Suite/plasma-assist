#!/bin/sh
# Prepares the CI container (Fedora, pinned by digest in ci.yml) to check and test the overlay:
#
#   sh packaging/ci/setup.sh lint    the formatter and Qt's QML linter
#   sh packaging/ci/setup.sh test    everything the overlay and its tests need
#
# Runs as root inside the container only. The release is not built here but on
# packaging/ci/setup-release.sh, whose C library is as old as the television's.
set -eu

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

# python3.12 is the television's Python: the tools and the service under test run on it.
packages="python3.12 findutils qt6-qtdeclarative-devel"
case "${1:-}" in
    lint) ;;
    test)
        packages="$packages cmake ninja-build gcc-c++ git procps-ng dbus-daemon
            qt6-qtbase-devel qt6-qtshadertools-devel qt6-qtwayland layer-shell-qt-devel
            xorg-x11-server-Xvfb mesa-dri-drivers mesa-libGL" ;; # OpenGL for the tests, without a screen
    *) echo "Usage: setup.sh lint|test" >&2; exit 2 ;;
esac
# shellcheck disable=SC2086 # the list is split on purpose
dnf -y -q install --setopt=install_weak_deps=False $packages

# The formatter and the coverage tool are pinned, so their results do not move with the image.
python3.12 -m venv /opt/ci-tools
/opt/ci-tools/bin/pip install --quiet -r "$here/requirements.txt"
ln -sf /opt/ci-tools/bin/clang-format /opt/ci-tools/bin/gcovr /usr/local/bin/

# Distributions keep qmllint outside PATH, each in its own place: Qt says where.
qtpaths=$(command -v qtpaths6 || command -v qtpaths-qt6)
bins=$("$qtpaths" --query QT_HOST_BINS)
test -x "$bins/qmllint" || { echo "No qmllint in $bins" >&2; exit 1; }
ln -sf "$bins/qmllint" /usr/local/bin/qmllint
echo "Qt $("$qtpaths" --qt-version), $(clang-format --version), $(gcovr --version | head -n 1)"
