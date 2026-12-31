#!/bin/sh
# Run the test functions of a QtTest program at the same time, each in a process of its own:
#
#   sh each.sh PROGRAM
#
# For a program that mostly waits, such as for animations. Prints every function's output and time;
# fails when one of them fails.
set -eu

[ $# -eq 1 ] || { echo "Usage: each.sh PROGRAM" >&2; exit 2; }
functions=$("$1" -functions | tr -d '()')
[ -n "$functions" ] || { echo "$1 has no test functions" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

for function in $functions; do
    (
        status=0
        "$1" "$function" >"$work/$function.log" 2>&1 || status=$?
        echo "$status" >"$work/$function.status"
    ) &
done
wait

failed=0
for function in $functions; do
    cat "$work/$function.log"
    status=$(cat "$work/$function.status")
    echo "time: $function $(sed -n 's/^Totals:.* //p' "$work/$function.log"), status $status"
    [ "$status" = 0 ] || failed=1
done
exit "$failed"
