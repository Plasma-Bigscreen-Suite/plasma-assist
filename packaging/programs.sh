# Whether the compiled programs of a release may run here. Sourced by install.sh and activate.sh, which
# say in $rules where fits.awk is.
# shellcheck shell=sh disable=SC2154

have() { command -v "$1" >/dev/null 2>&1; }
# Runs fits.awk, which compares programs with this system by reading them. Arguments: its last ones.
fits() {
    for tool in tar od awk sh; do
        path=$(command -v "$tool") && set -- "$path" "$@"
    done
    LC_ALL=C awk -f "$rules" "$@"
}
# Why the programs in $1/bin do not fit this system; empty when nothing speaks against them. They are
# read, not run: another processor's or C library's program must not be started, and not under a
# compatibility layer or an emulator either.
misfit() {
    { have awk && have od; } || { echo "they cannot be checked without awk and od"; return; }
    reasons=$(fits -- "$1"/bin/* 2>&1) && return
    echo "they do not fit this system: $(printf '%s\n' "$reasons" | awk -F '\t' '
        { printf "%s%s", (NR > 1 ? "; " : ""), (NF > 1 ? $2 : $0) }')"
}
# Whether the overlay of the release in $1 is running, and stays: one that crashes is started again and
# again. The kernel names the program of each process; of one that an emulator runs, that is the emulator.
showing() {
    program=$(readlink -f "$1/bin/plasma-assist-overlay") && [ -n "$program" ] || return 1
    # shellcheck disable=SC2012 # one call for all of them; what is looked for has no odd characters
    runs() {
        ls -l "${PLASMA_ASSIST_ROOT:-}"/proc/[0-9]*/exe 2>/dev/null | PROGRAM=$program awk '
            BEGIN { want = " -> " ENVIRON["PROGRAM"] }
            substr($0, length($0) - length(want) + 1) == want { sub(/\/exe -> .*/, ""); sub(/.*\//, ""); print }'
    }
    seen=$(runs)
    [ -n "$seen" ] || return 1
    sleep 2
    for process in $(runs); do
        case " $(echo "$seen" | tr '\n' ' ') " in *" $process "*) return 0 ;; esac
    done
    return 1
}
