#!/bin/sh
# Prepares the release container (ubuntu:24.04, pinned by digest in ci.yml) to build the release
# files and to install and start them. Runs as root inside the container only.
#
# Ubuntu 24.04 is what the television runs underneath, so its C and C++ libraries are the newest
# the programs may need. Its own archive has no recent enough Qt or LayerShellQt: Qt comes from the
# Qt SDK, LayerShellQt from its tagged source, both in the versions the television has.
# ci.yml checks the resulting limits after the build; raise them together, on purpose.
set -eu

qt_version=6.12.0
# Tag v6.8.4 of layer-shell-qt, and v6.30.0 of extra-cmake-modules, the oldest it accepts.
layer_shell_version=6.8.4
layer_shell_commit=034a61bc3d1dce51906803eeaa8752abff4c297c
ecm_commit=68483132b87f4d7b953aec94ef51d1234d41f937
# LayerShellQt builds on Qt 6.12's private Wayland headers, which need Wayland 1.24 or newer;
# Ubuntu 24.04 has 1.22. The released programs do not link Wayland.
wayland_version=1.24.0
wayland_sha256=82892487a01ad67b334eca83b54317a7c86a03a89cfadacfef5211f11a5d0536

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
qt=/opt/qt/$qt_version/gcc_64

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential ca-certificates curl git meson \
    ninja-build pkg-config python3 python3-venv xz-utils dbus-daemon libdbus-1-3 libegl-dev \
    libexpat1-dev libffi-dev libfontconfig1-dev libfreetype-dev libgl-dev libglib2.0-0t64 \
    libxkbcommon-dev wayland-protocols >/dev/null

# Ubuntu 24.04's cmake is too old for extra-cmake-modules.
python3 -m venv /opt/sdk-tools
/opt/sdk-tools/bin/pip install --quiet -r "$here/sdk.txt"
ln -sf /opt/sdk-tools/bin/cmake /usr/local/bin/cmake
(cd /tmp && /opt/sdk-tools/bin/aqt install-qt linux desktop "$qt_version" linux_gcc_64 \
    -m qtshadertools -O /opt/qt)

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

curl -fsSL --retry 3 -o "$work/wayland.tar.xz" \
    "https://gitlab.freedesktop.org/wayland/wayland/-/releases/$wayland_version/downloads/wayland-$wayland_version.tar.xz"
echo "$wayland_sha256  $work/wayland.tar.xz" | sha256sum -c -
tar -xJf "$work/wayland.tar.xz" -C "$work"
meson setup "$work/wayland" "$work/wayland-$wayland_version" --prefix "$qt" --libdir lib \
    --buildtype release -Ddocumentation=false -Ddtd_validation=false -Dtests=false
ninja -C "$work/wayland" install
export PKG_CONFIG_PATH="$qt/lib/pkgconfig"

# fetch PROJECT COMMIT: that commit of a KDE project, into $work/PROJECT. From KDE's GitHub mirror:
# invent.kde.org answers GitHub's runners with 403.
fetch() {
    git init -q "$work/$1"
    git -C "$work/$1" fetch -q --depth 1 "https://github.com/KDE/$1" "$2"
    git -C "$work/$1" checkout -q FETCH_HEAD
}
fetch extra-cmake-modules "$ecm_commit"
cmake -S "$work/extra-cmake-modules" -B "$work/ecm" -G Ninja -DBUILD_TESTING=OFF \
    -DCMAKE_INSTALL_PREFIX="$work/prefix"
cmake --install "$work/ecm" >/dev/null
fetch layer-shell-qt "$layer_shell_commit"
cmake -S "$work/layer-shell-qt" -B "$work/lsq" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_TESTING=OFF -DCMAKE_PREFIX_PATH="$qt;$work/prefix" -DCMAKE_INSTALL_PREFIX="$qt" \
    -DKDE_INSTALL_LIBDIR=lib -DKDE_INSTALL_USE_QT_SYS_PATHS=ON
cmake --build "$work/lsq"
cmake --install "$work/lsq" >/dev/null

# Where the loader looks: the installed programs carry no path of their own, as on a television.
chmod -R a+rX /opt/qt
echo "$qt/lib" > /etc/ld.so.conf.d/plasma-assist-qt.conf
ldconfig

ln -sf "$qt/bin/qtpaths6" /usr/local/bin/qtpaths6
if [ -n "${GITHUB_ENV:-}" ]; then
    {
        echo "CMAKE_PREFIX_PATH=$qt"
        echo "LAYER_SHELL_QT_VERSION=$layer_shell_version"
    } >> "$GITHUB_ENV"
fi
echo "Qt $(qtpaths6 --qt-version) and LayerShellQt $layer_shell_version installed"
