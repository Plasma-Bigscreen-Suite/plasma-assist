#!/bin/sh
# Stands in for every outside tool in the installer tests: records "name arguments" in STUB_LOG and
# acts just enough for the scripts to go on. Copied under each tool's name.
#
#   python3 -I -c ...         exits STUB_PYTHON_EXIT (the version check)
#   python3 -I - ...          the real Python, STUB_REAL_PYTHON (the checksums); so for limited.py
#   python3 -m venv DIR       makes DIR/bin with pip, python and plasma-assist stand-ins; each
#                             names DIR/bin/python on its second line, as pip's scripts name the
#                             venv's Python in their first
#   uv venv ... DIR           the same
#   pip / uv pip install      fails for the lock of an optional part when STUB_EXTRAS_FAIL is set,
#                             for an argument that ends in STUB_PIP_FAIL, or always when that is 1
#                             for the lock STUB_NO_BUILD it says that there is no wheel for this computer;
#                             pip then finds them for another one (--dry-run), unless STUB_OFFLINE is set
#   venv/bin/python -I -m plasma_assist.loads   exits STUB_LOADS_EXIT; says so of the part STUB_NOT_LOADING
#   plasma-assist-overlay     --self-test exits STUB_SELF_TEST_EXIT
#   plasma-assist-settings    --self-test exits STUB_SETTINGS_SELF_TEST_EXIT
#   cmake                     configure exits STUB_CMAKE_EXIT after STUB_CONFIGURE_SECONDS, --build STUB_BUILD_EXIT after
#                             STUB_BUILD_SECONDS; --install --prefix P puts a working overlay into P/bin
#   systemctl                 is-enabled says what STUB_TIMER is for the timer, and enabled for the service
#   uname                     -m says STUB_MACHINE, x86_64 by default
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
    [ "${STUB_PIP_FAIL:-}" != 1 ] || exit 1
    for arg in "$@"; do
        [ -z "${STUB_PIP_FAIL:-}" ] || case "$arg" in *"$STUB_PIP_FAIL") exit 1 ;; esac
        case "$arg" in */wakeword.txt|*/partials.txt) [ -z "${STUB_EXTRAS_FAIL:-}" ] || exit 1 ;; esac
        [ -z "${STUB_NO_BUILD:-}" ] || case "$arg" in
            */"$STUB_NO_BUILD") case " $* " in *" --dry-run "*) exit "${STUB_OFFLINE:-0}" ;; esac
                [ "$tool" = uv ] && [ -z "${STUB_OFFLINE:-}" ] && echo "x==1 has no usable wheels" >&2
                [ "$tool" = pip ] && echo "ERROR: No matching distribution found for x==1" >&2
                exit 1 ;;
        esac
    done
    exit 0
}

case "$tool" in
    python3)
        case "${1:-}" in
            -I) case "$2" in -|*/limited.py) exec "$STUB_REAL_PYTHON" "$@" ;; esac
                exit "${STUB_PYTHON_EXIT:-0}" ;;
            -m) [ "$2" = venv ] && make_venv "$3"; exit 0 ;;
        esac ;;
    python)
        case " $* " in *" ${STUB_NOT_LOADING:-nothing} "*) echo "$STUB_NOT_LOADING is not available here" ;; esac
        exit "${STUB_LOADS_EXIT:-0}" ;;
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
            --build)
                [ -z "${STUB_BUILD_SECONDS:-}" ] || sleep "$STUB_BUILD_SECONDS"
                exit "${STUB_BUILD_EXIT:-0}" ;;
            --install)
                mkdir -p "$4/bin"
                printf '#!/bin/sh\necho "built-overlay $*" >> "$STUB_LOG"\nexit 0\n' > "$4/bin/plasma-assist-overlay"
                chmod +x "$4/bin/plasma-assist-overlay"
                exit 0 ;;
            *)
                [ -z "${STUB_CONFIGURE_SECONDS:-}" ] || sleep "$STUB_CONFIGURE_SECONDS"
                exit "${STUB_CMAKE_EXIT:-0}" ;;
        esac ;;
    systemctl)
        case "$*" in
            *"is-enabled plasma-assist-update.timer") echo "${STUB_TIMER:-enabled}" ;;
            *"is-enabled plasma-assist.service") echo enabled ;;
        esac ;;
    uname) echo "${STUB_MACHINE:-x86_64}" ;;
    nproc) echo "${STUB_PROCESSORS:-8}" ;;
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
