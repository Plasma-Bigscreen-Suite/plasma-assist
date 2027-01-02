#!/bin/sh
# Install or upgrade Plasma Assist for the current user, from a release (get.sh passes its files)
# or from a checkout:
#
#   sh packaging/install.sh                   install this checkout, enable and (re)start it
#   sh packaging/install.sh --wheel FILE      install this wheel instead of the checkout
#   sh packaging/install.sh --overlay FILE    unpack the overlay from this tarball
#   sh packaging/install.sh --stage-only      prepare the release beside the running one, switch nothing
#   sh packaging/install.sh --no-start        install, but start nothing
#   sh packaging/install.sh --no-auto-update  do not look for a newer release once a day
#   sh packaging/install.sh --uninstall       remove it again (the settings are kept)
#
# Nothing here needs root. Each release goes into its own folder; the switch to it is one symlink.
# Re-running never touches settings.json or credentials.json.
# Exit status 3: the libraries have no build for this computer, so trying again changes nothing.
# Exit status 4: this release would take away an overlay that works, as its programs cannot be had here.
# Trying again changes that only when something else is installed here; a build that failed is in
# state/build-failed.
#
# The overlay and the settings window are compiled. Whether the release's fit this computer is read from
# the files (fits.awk) before any of them is run; when they do not, they are built here from the source
# this script came with. Without them the assistant works by voice, but a release that has none never
# replaces one whose programs work. Into the file PLASMA_ASSIST_REPORT names, if any, goes one line: why
# this release cannot be installed. The updater writes it into its record. In the release's
# share/plasma-assist, BUILT_HERE or NO_OVERLAY says why its programs were built here or are missing.
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
source_dir=$(dirname -- "$here")
wheel=
overlay=
stage_only=0
start=1
auto_update=1
while [ $# -gt 0 ]; do
    case "$1" in
        --wheel) [ $# -ge 2 ] || { echo "--wheel needs a file" >&2; exit 2; }; wheel=$2; shift ;;
        --overlay) [ $# -ge 2 ] || { echo "--overlay needs a file" >&2; exit 2; }; overlay=$2; shift ;;
        --stage-only) stage_only=1 ;;
        --no-start) start=0 ;;
        --no-auto-update) auto_update=0 ;;
        --uninstall) exec sh "$here/uninstall.sh" ;;
        -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

data=${XDG_DATA_HOME:-$HOME/.local/share}/plasma-assist
config=${XDG_CONFIG_HOME:-$HOME/.config}/plasma-assist
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
releases=$data/releases
case "$data" in
    *'|'*|*'&'*|*'\'*) echo "Cannot install under $data" >&2; exit 1 ;;
esac

command -v python3 >/dev/null 2>&1 || { echo "install.sh needs python3" >&2; exit 1; }
python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 12))' || {
    echo "Plasma Assist needs Python 3.12 or newer" >&2; exit 1; }
# shellcheck source=packaging/services.sh
. "$here/services.sh"
# What a staged release will run under is found out when it is switched to (activate.sh).
[ "$stage_only" -eq 1 ] || choose_services

if [ -n "$wheel" ]; then
    name=$(basename -- "$wheel")
    version=${name#plasma_assist-}
    version=${version%%-*}
    package=$wheel
else
    version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$source_dir/pyproject.toml" | head -n 1)
    package=$source_dir
fi
case "$version" in
    ''|*[!0-9A-Za-z.+-]*) echo "Cannot tell the version of the package to install" >&2; exit 1 ;;
esac
release=$releases/$version
current=$(readlink "$data/current" 2>/dev/null || true)

# The service refuses to start while other users can read this folder, where the credentials go:
# create it private, and make one that holds no credentials yet private. Credentials others could
# already read are left alone, with a warning: the person has to look at that.
if [ ! -d "$config" ]; then
    (umask 077 && mkdir -p "$config")
elif [ ! -e "$config/credentials.json" ]; then
    chmod 700 "$config"
elif [ -n "$(find "$config" -maxdepth 1 \( -path "$config" -o -name credentials.json \) -perm /077)" ]; then
    echo "Warning: $config or its credentials.json can be read by other users, so the assistant" >&2
    echo "will not start. Check them, then: chmod 700 $config && chmod 600 $config/credentials.json" >&2
fi

# The parts of the lock beside the package; `tv` is what every television gets.
locks=$source_dir/src/plasma_assist/requirements
# Whether the release in this folder runs on this computer's Python: a system update may have brought
# another one, which finds nothing of what was installed for the last.
loads() { folder=$1; shift; "$folder/venv/bin/python" -I -m plasma_assist.loads "$@"; }

# The optional parts, kept across releases: the wake word always, and what `plasma-assist setup` added.
extras=wakeword
if [ -f "$config/extras" ]; then
    for extra in $(grep -E '^[a-z_]+$' "$config/extras" || true); do
        case " tv build $extras " in *" $extra "*) continue ;; esac
        [ ! -f "$locks/$extra.txt" ] || extras="$extras $extra"
    done
fi
# Whether the person uses this part: then a release does not replace one that has it until it has it too.
in_use() {
    [ "$1" = wakeword ] || return 0
    python3 -I - "$config/settings.json" <<'EOF'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as file:
        settings = json.load(file)
    local = settings.get("wake_word_mode", "local") != "home_assistant"
    sys.exit(not (settings.get("wake_word_enabled") is True and local))
except (OSError, ValueError, AttributeError):
    sys.exit(1)
EOF
}
# What is wrong with an installed release: nothing printed when it loads with its optional parts, but
# for those that were found not to work here when it was installed (its file `unavailable`).
problem() {
    parts=
    for extra in $extras; do
        grep -qsx "$extra" "$1/unavailable" || parts="$parts $extra"
    done
    # shellcheck disable=SC2086 # the list is split on purpose
    if ! missing=$(loads "$1" $parts 2>/dev/null); then
        echo "does not load on this Python"
    elif [ -n "$missing" ]; then
        echo "lacks an optional part"
    fi
}

# The compiled programs: the overlay and the settings window.
rules=$here/fits.awk
# shellcheck source=packaging/programs.sh
. "$here/programs.sh"
# True when the dot-separated version $1 is at least $2.
ver_ge() {
    a=$1
    b=$2
    while [ -n "$a$b" ]; do
        x=${a%%.*}
        y=${b%%.*}
        if [ "$a" = "$x" ]; then a=; else a=${a#*.}; fi
        if [ "$b" = "$y" ]; then b=; else b=${b#*.}; fi
        x=$(printf '%s' "$x" | tr -cd '0-9')
        y=$(printf '%s' "$y" | tr -cd '0-9')
        [ "${x:-0}" -gt "${y:-0}" ] && return 0
        [ "${x:-0}" -lt "${y:-0}" ] && return 1
    done
    return 0
}
# The version of an installed library, from the file its soname points to (libQt6Core.so.6 ->
# libQt6Core.so.6.12.1); empty when that is not known. Only glibc has the cache that is asked, and
# musl's program of the same name makes links instead.
runtime_version() {
    [ -e "${PLASMA_ASSIST_ROOT:-}/etc/ld.so.cache" ] || return 0
    path=$(PATH=$PATH:/sbin:/usr/sbin ldconfig -p 2>/dev/null | awk -v lib="$1" '$1 == lib { print $NF; exit }')
    [ -n "$path" ] || return 0
    real=$(readlink -f "$path")
    case "$real" in *.so.*) printf '%s\n' "${real##*.so.}" ;; esac
}
# The Qt the programs will run with.
runtime_qt() {
    runtime_version libQt6Core.so.6 | grep . && return 0
    ! have qtpaths6 || { qtpaths6 --qt-version 2>/dev/null && return 0; }
    # Qt's tools have other names or are not installed: the newest version its library defines.
    minor=$(fits --highest libQt6Core.so.6 Qt_6. 2>/dev/null) && echo "6.$minor"
    return 0
}
# Why the release's own programs in $1 do not fit: what their files say, and the versions they were built
# with (BUILD-INFO). Nearly all of Qt's symbols are named Qt_6, whichever release brought them, and
# LayerShellQt's have no versions at all.
unsuitable() {
    said=$(misfit "$1")
    [ -z "$said" ] || { echo "$said"; return; }
    [ -f "$1/BUILD-INFO" ] || return 0
    for library in "qt Qt" "layer-shell-qt LayerShellQt"; do
        needed=$(sed -n "s/^${library% *} \([0-9][0-9.]*\)\$/\1/p" "$1/BUILD-INFO" 2>/dev/null)
        [ -n "$needed" ] || continue
        case "$library" in
            qt*) found=$(runtime_qt) ;;
            *) found=$(runtime_version libLayerShellQtInterface.so.6) ;;
        esac
        # Unknown: then the library is there (misfit), and the self-test decides.
        [ -z "$found" ] || ver_ge "$found" "$needed" ||
            { echo "they were built with ${library#* } $needed and this system has $found"; return; }
    done
}
# Runs a step of the build. For an update: with only what is left of the processors, and all of the steps
# together for two hours at most, until $deadline.
deadline=
gently() {
    [ "$stage_only" -eq 1 ] && [ -n "$deadline" ] || { "$@"; return; }
    left=$((deadline - $(date +%s)))
    [ "$left" -gt 0 ] || return 124
    ! have nice || set -- nice -n 19 "$@"
    python3 -I "$here/limited.py" "$left" "$@"
}
# Whether program $2 of $1 starts here; only after misfit had nothing to say. Every symbol is looked up
# at once: fits.awk compares versions only.
starts() {
    gently env LD_BIND_NOW=1 QT_QPA_PLATFORM=offscreen "$1/bin/$2" --self-test >/dev/null 2>&1
}
# Whether the release in $1 has program $2 and it works here.
works() { [ -x "$1/bin/$2" ] && [ -z "$(misfit "$1")" ] && starts "$1" "$2"; }
# The same for an installed release whose program would be taken away: also one that only starts when its
# symbols are looked up as they are used, and one that runs at this moment, whatever fits.awk reads.
proven() {
    [ -x "$1/bin/$2" ] || return 1
    if [ -z "$(misfit "$1")" ]; then
        starts "$1" "$2" && return
        QT_QPA_PLATFORM=offscreen "$1/bin/$2" --self-test >/dev/null 2>&1 && return
    fi
    showing "$1"
}

# How to install what building needs, in the words of the package manager that is here. The names
# are in capabilities.toml, by family; without a package manager it knows, what is needed is named
# with each project's address.
package_lines() {
    family=
    prefix=
    after=
    if have nixos-rebuild; then
        family=nix
        command="add to environment.systemPackages in your NixOS configuration, then run nixos-rebuild switch:"
    elif [ -e "${PLASMA_ASSIST_ROOT:-}/run/ostree-booted" ]; then
        family=rpm-fedora
        if have rpm-ostree; then
            command="as root: rpm-ostree install"
            after="then restart the computer"
        else
            command="add these packages to your image definition, rebuild the image and switch to it:"
        fi
    elif have transactional-update; then
        family=rpm-suse
        command="as root: transactional-update pkg install"
        after="then restart the computer"
    elif have zypper; then family=rpm-suse command="as root: zypper install"
    elif have dnf; then family=rpm-fedora command="as root: dnf install"
    elif have apk; then family=apk command="as root: apk add"
    elif have apt || have apt-get; then family=deb command="as root: apt install"
    elif have pacman; then family=pacman command="as root: pacman -S --needed"
    elif have xbps-install; then family=xbps command="as root: xbps-install -S"
    elif have emerge; then family=portage command="as root: emerge --ask"
    elif have nix; then family=nix prefix="nixpkgs#" command="nix profile install"
    fi
    if [ -z "$family" ]; then
        echo "  install these with your system's package manager, or build them from source:"
        sed -n -e 's/^title = "\(.*\)"$/    \1:/p' -e 's/^source = "\(.*\)"$/      \1/p' "$here/capabilities.toml"
        return
    fi
    names=$(sed -n "s/^$family = \"\(.*\)\"\$/$prefix\1/p" "$here/capabilities.toml" | tr '\n' ' ')
    echo "  $command ${names% }"
    [ -z "$after" ] || echo "  $after"
}

# The nightly update runs this, not a person: the updater says so, and for one from before that, systemd
# names the process it started.
nightly() {
    [ -z "${PLASMA_ASSIST_NIGHTLY:-}" ] || return 0
    case "${SYSTEMD_EXEC_PID:-}" in ''|*[!0-9]*) return 1 ;; esac
    case "$(tr '\0' ' ' 2>/dev/null <"${PLASMA_ASSIST_ROOT:-}/proc/$SYSTEMD_EXEC_PID/cmdline")" in
        *"/plasma-assist update "*) return 0 ;;
    esac
    return 1
}
# A release whose programs could not be built here, and why, for the updates of what is installed.
failed_build=$data/state/build-failed
build_failed() {
    [ -n "$current" ] || return 0
    mkdir -p "$data/state"
    printf '%s\n%s\n' "$version" "$1" >"$failed_build"
}
again="They are built again only for Update now, an installation by hand or a newer release."

# Everything about the programs happens in $work, beside the releases, where programs may be run.
work=
clean_up() {
    [ -z "$work" ] || rm -rf "$work"
    rm -rf "$release.new"
}
# Where working programs of this release are (a folder with bin/, or `build`: nowhere yet, they have to
# be built), why they are not the release's own, and why there cannot be any.
programs=
reason=
lacking=
find_programs() {
    if [ "$current" = "$release" ] && works "$release" plasma-assist-overlay; then
        programs=$release
        return
    fi
    if [ -n "$overlay" ]; then
        mkdir "$work/prebuilt"
        tar -xzf "$overlay" -C "$work/prebuilt" || { echo "$overlay cannot be unpacked." >&2; exit 1; }
        reason=$(unsuitable "$work/prebuilt")
        if [ -z "$reason" ]; then
            if starts "$work/prebuilt" plasma-assist-overlay; then
                programs=$work/prebuilt
                return
            fi
            reason="the release's overlay does not start here"
        else
            reason="the release's programs cannot be used: $reason"
        fi
    else
        reason="no overlay in this install"
    fi
    if [ "$current" = "$release" ] && proven "$release" plasma-assist-overlay; then
        programs=$release
    elif [ "$stage_only" -eq 1 ] && [ "$(head -n 1 "$failed_build" 2>/dev/null)" = "$version" ] && nightly; then
        lacking="building them failed here before. $again"
    elif ! have awk || ! have od; then
        lacking="awk and od are needed to check any before it is started"
    elif ! have cmake || ! { have c++ || have g++; }; then
        lacking="cmake and a C++ compiler are needed to build them here"
    elif [ -z "${CMAKE_GENERATOR:-}" ] && ! have make && ! have ninja; then
        lacking="make or ninja is needed to build them here"
    else
        programs=build
    fi
}
# Runs the first step of the build, which finds what it needs; $programs stays `build` when it did.
# Without a tool or a development package this is where it ends, which is no failed build: with them it
# is made.
configure_programs() {
    generator=
    [ -n "${CMAKE_GENERATOR:-}" ] || have make || generator="-G Ninja"
    deadline=$(($(date +%s) + ${PLASMA_ASSIST_BUILD_SECONDS:-7200}))
    ended=0
    # shellcheck disable=SC2086 # the option and its argument
    gently cmake $generator -S "$source_dir/overlay" -B "$work/build" -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_TESTING=OFF -DASSIST_NEEDS_SHADER=ON -DASSIST_VERSION="$version" >"$work/log" 2>&1 || ended=$?
    [ "$ended" -ne 0 ] || return 0
    tail -n 20 "$work/log" >&2
    programs=
    if [ "$ended" -eq 124 ] && [ "$stage_only" -eq 1 ]; then
        lacking=$slow
        build_failed "$lacking. $again"
        return
    fi
    lacking="the build could not be configured (are the development packages of Qt, its shader tools and LayerShellQt installed?)"
}
slow="the build took too long"
# Builds the programs into $work/built, or sets `lacking`.
build_programs() {
    programs=
    jobs=$(nproc 2>/dev/null || echo 2)
    if [ "$stage_only" -eq 1 ]; then
        # An update, and somebody may be watching: half of the processors, four at most.
        jobs=$((jobs / 2))
        [ "$jobs" -ge 1 ] || jobs=1
        [ "$jobs" -le 4 ] || jobs=4
    fi
    echo "Building the overlay of Plasma Assist $version from source (this takes a few minutes)"
    # Already now: a computer can run out of memory. Ended in good order (it is switched off) it did
    # not fail.
    build_failed "building them here did not finish. $again"
    trap 'rm -f "$failed_build"; exit 1' HUP INT TERM
    wrong_build=
    if ! gently cmake --build "$work/build" -j "$jobs" >>"$work/log" 2>&1; then
        wrong_build="the build failed"
    elif ! gently cmake --install "$work/build" --prefix "$work/built" >>"$work/log" 2>&1; then
        wrong_build="the build could not be installed"
    elif misfits=$(misfit "$work/built") && [ -n "$misfits" ]; then
        # The service would not start it either.
        wrong_build="of the programs it built, $misfits"
    elif ! starts "$work/built" plasma-assist-overlay; then
        wrong_build="the overlay it built does not start"
    fi
    trap 'exit 1' HUP INT TERM
    if [ -n "$wrong_build" ]; then
        [ "$stage_only" -eq 0 ] || [ "$(date +%s)" -lt "$deadline" ] || wrong_build=$slow
        tail -n 20 "$work/log" >&2
        deadline=
        lacking=$wrong_build
        build_failed "$lacking. $again"
        return
    fi
    deadline=
    rm -f "$failed_build"
    programs=$work/built
}
# Whether program $1 works in the release that runs, which installing another one would take away.
loses() { [ -n "$current" ] && [ "$current" != "$release" ] && proven "$current" "$1"; }
# Without the program $1: ends here when that would take a working one away.
without() {
    ! loses "$1" || {
        running=$(basename -- "$current")
        {
            echo "Plasma Assist $version cannot be installed: $reason, and $lacking."
            echo "The installed $running has a $1 that works, so $running stays; nothing was switched."
            echo "To build the programs here, install the tools once:"
            package_lines
        } >&2
        if [ -n "${PLASMA_ASSIST_REPORT:-}" ]; then
            lines=$(package_lines | tr -s ' \n' ' ')
            lines=${lines# }
            echo "$reason, and $lacking. To build them here, install the tools once: ${lines% }" >"$PLASMA_ASSIST_REPORT"
        fi
        exit 4
    }
}
say_without() {
    echo "The overlay could not be installed ($reason, and $lacking)."
    echo "The assistant works by voice without visuals. To have them, install the tools once:"
    package_lines
    echo "Then run this installer again."
}
# Puts the programs, or the reason why there are none, into the release folder $1.
place_programs() {
    about=$1/share/plasma-assist
    mkdir -p "$about"
    if [ -z "$programs" ]; then
        echo "$reason, and $lacking" >"$about/NO_OVERLAY"
        return
    fi
    if [ "$programs" != "$1" ]; then
        rm -rf "$1/bin.new"
        cp -R "$programs/bin" "$1/bin.new"
        # The settings window needs more of Qt than the overlay.
        # (What is kept because it runs at this moment, whatever fits.awk reads, is not tried.)
        if [ -x "$1/bin.new/plasma-assist-settings" ] && [ -z "$(misfit "$programs")" ] &&
            ! starts "$programs" plasma-assist-settings; then
            rm -f "$1/bin.new/plasma-assist-settings"
            echo "The settings window does not run here; use plasma-assist setup and the settings file."
        fi
        rm -rf "${1:?}/bin"
        mv "$1/bin.new" "$1/bin"
        rm -rf "$1/bin.unfit"
        [ ! -f "$programs/BUILD-INFO" ] || cp "$programs/BUILD-INFO" "$1/BUILD-INFO"
    fi
    rm -f "$about/NO_OVERLAY" "$about/BUILT_HERE"
    if [ "$programs" = "$work/built" ]; then
        echo "$reason" >"$about/BUILT_HERE"
        echo "Built the overlay for this computer ($reason)."
    elif [ "$programs" != "$1" ] && [ -f "$programs/share/plasma-assist/BUILT_HERE" ]; then
        cp "$programs/share/plasma-assist/BUILT_HERE" "$about/BUILT_HERE"
    fi
}

mkdir -p "$releases"
trap clean_up EXIT
trap 'exit 1' HUP INT TERM
work=$(mktemp -d "$data/install.XXXXXX")
find_programs
# Before anything is fetched: what building needs may be missing.
[ "$programs" != build ] || configure_programs

wrong=
[ "$current" != "$release" ] || [ ! -d "$release" ] || wrong=$(problem "$release")
if [ "$current" = "$release" ] && [ -d "$release" ] && [ -z "$wrong" ]; then
    echo "Plasma Assist $version is already installed."
    # A part that is missing or does not run here any more is installed again, as far as that is possible.
    if [ "$programs" != "$release" ]; then
        echo "Its overlay is missing or does not run here; installing that again."
        [ "$programs" != build ] || build_programs
        if [ -n "$programs" ]; then place_programs "$release"; else say_without; fi
    fi
else
    # Before anything is fetched: a release without a part that works now is not installed.
    [ -n "$programs" ] || without plasma-assist-overlay
    [ -z "$wrong" ] || echo "The installed $version $wrong; installing it again."
    echo "Installing Plasma Assist $version into $release"
    staging=$release.new
    rm -rf "$staging"
    mkdir -p "$staging"

    uv=$(command -v uv 2>/dev/null || true)
    [ -n "$uv" ] || { [ -x "$HOME/.local/bin/uv" ] && uv=$HOME/.local/bin/uv; } || true
    if [ -n "$uv" ]; then
        "$uv" venv --quiet --python python3 "$staging/venv"
        pip_install() { "$uv" pip install --quiet --python "$staging/venv/bin/python" "$@"; }
    else
        python3 -m venv "$staging/venv"
        pip_install() { "$staging/venv/bin/pip" install --quiet "$@"; }
    fi
    # Exactly the versions that were tested: no file whose hash is not in the lock, nothing compiled
    # here. The package itself then goes in without an index, so nothing else is fetched.
    said=$staging/said
    locked() {
        failed=0
        pip_install --require-hashes --only-binary :all: -r "$locks/$1.txt" >"$said" 2>&1 || failed=1
        cat "$said" >&2
        return $failed
    }
    # Whether what was just refused has no build for this computer (processor, C library or Python). uv
    # says so. pip says the same when it cannot reach the index, so it is asked for the same files for
    # a computer that has them: when it finds those, only this computer's are missing.
    no_build() {
        ! grep -q "has no usable wheels" "$said" || return 0
        [ -z "$uv" ] && grep -q "No matching distribution found" "$said" || return 1
        pip_install --dry-run --no-deps --target "$staging/other" --implementation cp --python-version 3.12 \
            --platform manylinux_2_35_x86_64 --platform manylinux_2_28_x86_64 \
            --platform manylinux_2_17_x86_64 --platform manylinux2014_x86_64 \
            --require-hashes --only-binary :all: -r "$locks/$1.txt" >/dev/null 2>&1
    }
    give_up() { rm -rf "$staging"; echo "$1" >&2; exit "${2:-1}"; }

    if ! locked tv; then
        no_build tv || give_up "The package could not be installed."
        # The nightly update leaves this release out from now on, also that of a release before this one.
        if [ "$stage_only" -eq 1 ]; then
            mkdir -p "$data/state"
            echo "v$version no-build" >> "$data/state/bad-versions"
        fi
        computer=$(echo 'import platform as p; print(p.machine(), p.architecture()[0] + ",", "Python", p.python_version())' | python3 -I -)
        give_up "Plasma Assist $version has no build for this computer ($computer). \
It needs a 64-bit Intel or AMD, ARM or RISC-V system and Python 3.12 to 3.15. Nothing was switched." 3
    fi
    if { [ -z "$wheel" ] && ! locked build; } ||
        ! pip_install --no-deps --no-index --no-build-isolation "$package"; then
        give_up "The package could not be installed."
    fi
    repair=
    for extra in $extras; do
        if locked "$extra"; then
            continue
        elif no_build "$extra"; then
            echo "The optional part $extra has no build for this computer." >&2
        elif in_use "$extra"; then
            give_up "The optional part $extra, which is in use, could not be installed; nothing was switched."
        else
            repair="$repair $extra"
            echo "Warning: the optional part $extra could not be installed; the button still works." >&2
            echo "To have it, run the installer again." >&2
        fi
    done
    # Nothing is switched to what this Python cannot load. Of the optional parts it says which do not work.
    # shellcheck disable=SC2086 # the list is split on purpose
    loads "$staging" $extras ||
        give_up "Plasma Assist $version does not load on this Python; nothing was switched."
    # Those are not tried again with this release, but for what could not be fetched.
    for extra in $extras; do
        case " $repair " in *" $extra "*) continue ;; esac
        [ -z "$(loads "$staging" "$extra")" ] || echo "$extra" >> "$staging/unavailable"
    done
    rm -f "$said"

    # The overlay and the settings window: the release's when they run here, else a build from the source,
    # else none.
    if [ "$programs" = build ]; then
        build_programs
        [ -n "$programs" ] || without plasma-assist-overlay
    fi
    place_programs "$staging"
    [ -n "$programs" ] || say_without
    if [ -n "$programs" ] && [ ! -x "$staging/bin/plasma-assist-settings" ]; then
        reason="its settings window does not start here"
        lacking="building it here would not change that"
        without plasma-assist-settings
    fi

    # pip and uv write the venv's own Python into its scripts' first lines: the staging folder's,
    # which is renamed below. Point them at the release's, or no script runs after the switch.
    for script in "$staging"/venv/bin/*; do
        # Not in a program: uv's Python may be one.
        if [ -f "$script" ] && [ ! -L "$script" ] && [ "$(head -c 4 "$script" | tail -c 3)" != ELF ] &&
            grep -qsF "$staging/venv/" "$script"; then
            sed -i "s|$staging/venv/|$release/venv/|g" "$script"
        fi
    done

    mkdir -p "$staging/share/plasma-assist"
    cp -R "$source_dir/packaging" "$staging/share/plasma-assist/packaging"
    cp "$source_dir/get.sh" "$staging/share/plasma-assist/get.sh"
    # Out of the way rather than removed, so a release that is replaced is there until the new one is.
    rm -rf "$release.old"
    [ ! -d "$release" ] || mv "$release" "$release.old"
    mv "$staging" "$release" || { [ ! -d "$release.old" ] || mv "$release.old" "$release"; exit 1; }
    rm -rf "$release.old"
fi

if [ "$stage_only" -eq 1 ]; then
    echo "Staged $release; nothing was switched."
    exit 0
fi
# Whether the nightly update that is here was switched off: in Assist Settings, with systemctl or with
# --no-auto-update. Only an installation from nothing turns it on. After --no-start the timer is off
# too, but so is the service.
switched_off() {
    case "$services" in
        systemd) ;;
        suite)
            suite_knows plasma-assist-update.timer || return 1
            case "$answer" in *'"enabled":false'*) return 0 ;; *) return 1 ;; esac
            ;;
        *) return 1 ;;
    esac
    [ -f "$units/plasma-assist-update.timer" ] || return 1
    case "$(systemctl --user is-enabled plasma-assist-update.timer 2>/dev/null)" in
        disabled|masked*) ;;
        *) return 1 ;;
    esac
    [ "$(systemctl --user is-enabled plasma-assist.service 2>/dev/null)" = enabled ]
}
stays_off=0
if [ "$start" -eq 1 ] && [ "$auto_update" -eq 1 ] && switched_off; then stays_off=1; fi
PLASMA_ASSIST_SERVICES=$services sh "$release/share/plasma-assist/packaging/activate.sh" "$release"

# The suite starts the services itself when this script has ended, and sees whether they stay up.
[ "$called" -eq 0 ] || exit 0
if [ "$services" = none ]; then
    echo "It was installed WITHOUT its services: nothing here starts it at login or updates it at night,"
    echo "because no systemd user manager answers and the suite's command (bigscreen-suite) cannot do it."
    echo "  To have both, install the suite, which can run services without systemd, then run this again:"
    echo "    curl -fsSL https://github.com/Plasma-Bigscreen-Suite/plasma-bigscreen-suite/releases/latest/download/get.sh | sh"
    echo "  When this system does use systemd, run this again from a terminal in your desktop session."
    echo "  Until then, in your session: PLASMA_ASSIST_OVERLAY=$data/current/bin/plasma-assist-overlay \\"
    echo "    PLASMA_ASSIST_SETTINGS=$data/current/bin/plasma-assist-settings $data/current/venv/bin/plasma-assist-voice"
    echo "  and to update: $HOME/.local/bin/plasma-assist update"
    exit 0
fi
if [ "$services" = suite ]; then
    timer_on="bigscreen-suite service auto-update plasma-assist-update.timer on"
    timer_off="bigscreen-suite service auto-update plasma-assist-update.timer off"
    service_on="bigscreen-suite service enable plasma-assist.service && bigscreen-suite service start plasma-assist.service"
    control() { run_suite service "$@"; }
else
    timer_on="systemctl --user enable --now plasma-assist-update.timer"
    timer_off="systemctl --user disable --now plasma-assist-update.timer"
    service_on="systemctl --user enable --now plasma-assist"
    control() {
        if [ "${2##*.}" = timer ]; then systemctl --user "$1" --now "$2"; else systemctl --user "$@"; fi
    }
fi
if [ "$start" -eq 1 ]; then
    if [ "$stays_off" -eq 1 ]; then
        echo "Its nightly update is switched off and stays off. To turn it on, use Assist Settings or:"
        echo "    $timer_on"
    elif [ "$auto_update" -eq 1 ]; then
        control enable plasma-assist-update.timer
        echo "Plasma Assist installs new versions by itself, at night, when it is idle. Turn that off with:"
        echo "    $timer_off"
    else
        control disable plasma-assist-update.timer 2>/dev/null || true
    fi
    control enable plasma-assist.service
    control restart plasma-assist.service
    echo "Started. Next: plasma-assist setup"
else
    echo "Installed. Start it with: $service_on"
fi
