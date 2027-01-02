#!/bin/sh
# packaging/ci/suite.sh DIR: downloads the files of the suite's release named in suite.txt into DIR and
# checks them. Nothing of the suite is part of what is released here; its checks are.
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$1"
version=$(sed -n 's/^version //p' "$here/suite.txt")
releases=https://github.com/Plasma-Bigscreen-Suite/plasma-bigscreen-suite/releases
grep -E '^[0-9a-f]{64}  ' "$here/suite.txt" >"$1/SHA256SUMS"
cd "$1"
while read -r _ name; do
    curl -fsSL --retry 3 --max-time 120 -o "$name" "$releases/download/v$version/$name"
done <SHA256SUMS
sha256sum -c SHA256SUMS
