#!/bin/sh
# Stands in for every outside tool in the installer tests: records "name arguments" in STUB_LOG and
# acts just enough for the scripts to go on. Copied under each tool's name.
#
#   python3 -c ...            exits STUB_PYTHON_EXIT (the version check)
#   python3 -m venv DIR       makes DIR/bin with pip, python and plasma-assist stand-ins; each
#                             names DIR/bin/python on its second line, as pip's scripts name the
#                             venv's Python in their first
#   uv venv ... DIR           the same
#   pip / uv pip install X    fails when X has extras and STUB_EXTRAS_FAIL is set, or always
#                             when STUB_PIP_FAIL is set
#   plasma-assist-overlay     --self-test exits STUB_SELF_TEST_EXIT
#   plasma-assist-settings    --self-test exits STUB_SETTINGS_SELF_TEST_EXIT
#   cmake                     configure exits STUB_CMAKE_EXIT; --install --prefix P puts a
#                             working overlay into P/bin
#   curl                      serves STUB_SERVED/<last part of the URL>; releases/latest
#                             redirects to tag STUB_LATEST
#   anything else             exits 0
tool=$(basename "$0")
echo "$tool $*" >> "$STUB_LOG"

make_venv() {
    mkdir -p "$1/bin"
    for name in pip python plasma-assist; do
        { head -n 1 "$0"; echo "# interpreter: $1/bin/python"; tail -n +2 "$0"; } > "$1/bin/$name"
        chmod +x "$1/bin/$name"
    done
    ln -s /nonexistent/python3 "$1/bin/python3"
}

pip_install() {
    [ -z "${STUB_PIP_FAIL:-}" ] || exit 1
    for arg in "$@"; do
        case "$arg" in *"["*) [ -z "${STUB_EXTRAS_FAIL:-}" ] || exit 1 ;; esac
    done
    exit 0
}

case "$tool" in
    python3)
        case "${1:-}" in
            -c) exit "${STUB_PYTHON_EXIT:-0}" ;;
            -m) [ "$2" = venv ] && make_venv "$3"; exit 0 ;;
        esac ;;
    uv)
        case "${1:-}" in
            venv) for last; do :; done; make_venv "$last"; exit 0 ;;
            pip) shift 2; pip_install "$@" ;;
        esac ;;
    pip)
        shift; pip_install "$@" ;;
    plasma-assist-overlay)
        [ "${1:-}" = --self-test ] && exit "${STUB_SELF_TEST_EXIT:-0}" ;;
    plasma-assist-settings)
        [ "${1:-}" = --self-test ] && exit "${STUB_SETTINGS_SELF_TEST_EXIT:-0}" ;;
    cmake)
        case "${1:-}" in
            --build) exit 0 ;;
            --install)
                mkdir -p "$4/bin"
                printf '#!/bin/sh\necho "built-overlay $*" >> "$STUB_LOG"\nexit 0\n' > "$4/bin/plasma-assist-overlay"
                chmod +x "$4/bin/plasma-assist-overlay"
                exit 0 ;;
            *) exit "${STUB_CMAKE_EXIT:-0}" ;;
        esac ;;
    curl)
        out=
        previous=
        url=
        for arg in "$@"; do
            [ "$previous" = -o ] && out=$arg
            previous=$arg
            url=$arg
        done
        case "$url" in
            https://github.com/Plasma-Bigscreen-Suite/plasma-assist/*) ;;
            *) exit 22 ;;
        esac
        case "$url" in
            */releases/latest)
                [ -n "${STUB_LATEST:-}" ] || { echo "https://github.com/login"; exit 0; }
                echo "https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/tag/$STUB_LATEST"
                exit 0 ;;
        esac
        [ -f "$STUB_SERVED/${url##*/}" ] || exit 22
        cp "$STUB_SERVED/${url##*/}" "$out"
        exit 0 ;;
esac
exit 0
