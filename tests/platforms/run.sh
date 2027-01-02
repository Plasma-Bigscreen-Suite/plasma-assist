#!/bin/sh
# The installer and the updater on another system than the one the release is built for, with the real
# programs and packages:
#
#   run.sh aarch64 INPUTS RESULTS    on an aarch64 machine with docker, from the repository
#
# Fedora 45 on aarch64, where none of the release's compiled programs can run. INPUTS has the release
# files of version 0.0.0 (build-release.sh); RESULTS gets the JUnit files. Any attempt to start an
# x86_64 program is written down by the kernel's binfmt_misc, whoever makes it. The image is pinned by
# digest. The rest of the file runs inside: `inside` as root, the tests as the person tv.
set -eu

platform=$1
[ "$platform" = aarch64 ] || { echo "run.sh: aarch64, not $platform" >&2; exit 2; }
image=fedora:45@sha256:a7d72ba2745b100a3351087472e5ee7b2450af7cf331e7673007e3817612839c

tests() {
    name=$1
    shift
    runuser -u tv -- env HOME=/home/tv SAID=/home/tv/said.txt TRAP_LOG=/var/tmp/x86-exec.log INPUTS=/inputs PYTHONDONTWRITEBYTECODE=1 \
        /opt/tests/bin/python -m pytest -p no:cacheprovider -v --junitxml "/results/$name.xml" \
        tests/platforms/test_aarch64.py "$@"
}

if [ "$2" = inside ]; then
    cd /src
    dnf install -y -q --setopt=install_weak_deps=False python3 dbus-daemon git-core gawk tar gzip util-linux \
        findutils procps-ng shadow-utils qt6-qtdeclarative qt6-qtwayland layer-shell-qt dejavu-sans-fonts
    useradd --create-home --uid 1000 tv
    git config --system --add safe.directory '*'
    python3 -m venv /opt/tests
    /opt/tests/bin/pip install --quiet pytest pytest-asyncio

    # As under an emulator, something starts: this, which only writes it down.
    cat >/usr/local/bin/x86-trap <<'TRAP'
#!/bin/sh
echo "$*" >>/var/tmp/x86-exec.log
echo "x86-trap: an x86_64 program was started: $1" >&2
exit 126
TRAP
    chmod 755 /usr/local/bin/x86-trap
    : >/var/tmp/x86-exec.log
    chmod 666 /var/tmp/x86-exec.log
    trap=/proc/sys/fs/binfmt_misc
    [ -e "$trap/register" ] || mount -t binfmt_misc none "$trap"
    for entry in "$trap"/*x86_64*; do [ ! -e "$entry" ] || echo -1 >"$entry"; done
    printf '%s' ':x86-64-trap:M::\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\x3e\x00:\xff\xff\xff\xff\xff\xfe\xfe\x00\xff\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff:/usr/local/bin/x86-trap:' \
        >"$trap/register"

    # Before there is anything to build with; then the line it named, as it is but for the question a
    # person would answer.
    tests first -k nothing_to_build_with
    line=$(sed -n 's/^  as root: //p' /home/tv/said.txt)
    echo "+ $line"
    shaders=qt6-qtshadertools-devel
    echo "$line" | sed -e 's/ install / install -y -q /' -e "s/ $shaders / /" | sh -e
    if rpm -q "$shaders"; then echo "$shaders is installed already; nothing would be seen" >&2; exit 1; fi
    tests second -k without_shader_tools
    dnf install -y -q "$shaders"
    tests third -k 'not nothing_to_build_with and not without_shader_tools'
    exit
fi

inputs=$(realpath "$2")
results=$(realpath "$3")
chmod 777 "$results"
docker run --rm --privileged --volume "$PWD:/src:ro" --volume "$inputs:/inputs:ro" --volume "$results:/results" \
    "$image" sh /src/tests/platforms/run.sh "$platform" inside
