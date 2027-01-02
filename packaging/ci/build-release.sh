#!/bin/sh
# Build the assets of release VERSION into OUT, from the committed tree (HEAD):
#
#   sh packaging/ci/build-release.sh VERSION OUT
#
#   plasma_assist-VERSION-py3-none-any.whl    the service and the command
#   plasma-assist-VERSION-x86_64.tar.gz       the overlay: bin/plasma-assist-overlay and BUILD-INFO
#   plasma-assist-VERSION-source.tar.gz       the tree, for install.sh and a build of the overlay
#   get.sh, SHA256SUMS
#
# Needs git, python3 with venv, cmake (CMAKE_GENERATOR picks the generator), Qt 6 and
# LayerShellQt (packaging/ci/setup-release.sh installs them in CI). IMAGE_DIGEST and
# LAYER_SHELL_QT_VERSION, when set, are written into BUILD-INFO. Writes nothing outside OUT and a
# temporary folder.
set -eu

[ $# -eq 2 ] || { echo "Usage: build-release.sh VERSION OUT" >&2; exit 2; }
version=$1
out=$2
case "$version" in
    ''|*[!0-9A-Za-z.-]*) echo "Not a version: $version" >&2; exit 2 ;;
esac
# In a container the checkout belongs to another user; git refuses it unless told it is safe.
root=$(git -c "safe.directory=*" rev-parse --show-toplevel)
mkdir -p "$out"
out=$(CDPATH= cd -- "$out" && pwd)
if [ -n "$(ls -A "$out")" ]; then
    echo "$out is not empty" >&2
    exit 1
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/plasma-assist-release.XXXXXX")
trap 'rm -rf "$work"' EXIT
tree=$work/stage/plasma-assist-$version

mkdir -p "$tree"
git -C "$root" -c "safe.directory=$root" archive HEAD | tar -x -C "$tree"
python3 "$tree/packaging/ci/stamp_version.py" "$tree/pyproject.toml" "$version"

python3 -m venv "$work/b"
"$work/b/bin/pip" install --quiet build
"$work/b/bin/python" -m build --wheel --outdir "$out" "$tree"

cmake -S "$tree/overlay" -B "$work/bo" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DASSIST_VERSION="$version" -DCMAKE_CXX_FLAGS=-DQT_NO_VERSION_TAGGING
cmake --build "$work/bo"
DESTDIR= cmake --install "$work/bo" --prefix "$work/pkg"
QT_QPA_PLATFORM=offscreen "$work/pkg/bin/plasma-assist-overlay" --self-test
reported=$("$work/pkg/bin/plasma-assist-overlay" --version)
[ "$reported" = "$version" ] || { echo "The overlay reports $reported, not $version" >&2; exit 1; }

layershell=${LAYER_SHELL_QT_VERSION:-$(dpkg-query -W -f '${Version}' liblayershellqtinterface-dev 2>/dev/null || echo unknown)}
{
    echo "version $version"
    echo "qt $(qtpaths6 --qt-version 2>/dev/null || echo unknown)"
    echo "layer-shell-qt $layershell"
    echo "image ${IMAGE_DIGEST:-none}"
} > "$work/pkg/BUILD-INFO"

tar -czf "$out/plasma-assist-$version-x86_64.tar.gz" -C "$work/pkg" .
tar -czf "$out/plasma-assist-$version-source.tar.gz" -C "$work/stage" "plasma-assist-$version"
cp "$root/get.sh" "$out/get.sh"
(cd "$out" && sha256sum -- * > SHA256SUMS)
ls -l "$out"
