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
        -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

data=${XDG_DATA_HOME:-$HOME/.local/share}/plasma-assist
config=${XDG_CONFIG_HOME:-$HOME/.config}/plasma-assist
releases=$data/releases
case "$data" in
    *'|'*|*'&'*|*'\'*) echo "Cannot install under $data" >&2; exit 1 ;;
esac

command -v python3 >/dev/null 2>&1 || { echo "install.sh needs python3" >&2; exit 1; }
python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 12))' || {
    echo "Plasma Assist needs Python 3.12 or newer" >&2; exit 1; }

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

wrong=
[ "$current" != "$release" ] || [ ! -d "$release" ] || wrong=$(problem "$release")
if [ "$current" = "$release" ] && [ -d "$release" ] && [ -z "$wrong" ]; then
    echo "Plasma Assist $version is already installed."
else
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

    # The overlay: the release's build when it runs here, else a build from the source, else none.
    self_test() { QT_QPA_PLATFORM=offscreen "$staging/bin/plasma-assist-overlay" --self-test >/dev/null 2>&1; }
    reason=
    if [ -n "$overlay" ]; then
        tar -xzf "$overlay" -C "$staging"
        self_test || reason="the release's overlay does not run with this computer's Qt"
    else
        reason="no overlay in this install"
    fi
    if [ -n "$reason" ]; then
        build=$(mktemp -d "${TMPDIR:-/tmp}/plasma-assist-build.XXXXXX")
        if command -v cmake >/dev/null 2>&1 &&
            cmake -S "$source_dir/overlay" -B "$build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
                -DASSIST_VERSION="$version" >"$build.log" 2>&1 &&
            cmake --build "$build" >>"$build.log" 2>&1 &&
            cmake --install "$build" --prefix "$staging" >>"$build.log" 2>&1 &&
            self_test; then
            echo "Built the overlay for this computer ($reason)."
            reason=
        fi
        rm -rf "$build" "$build.log"
    fi
    if [ -n "$reason" ]; then
        rm -rf "$staging/bin"
        echo "The overlay could not be installed ($reason, and it cannot be built here)."
        echo "The assistant works by voice without visuals."
    elif [ -x "$staging/bin/plasma-assist-settings" ] &&
        ! QT_QPA_PLATFORM=offscreen "$staging/bin/plasma-assist-settings" --self-test >/dev/null 2>&1; then
        rm -f "$staging/bin/plasma-assist-settings"
        echo "The settings window does not run here; use plasma-assist setup and the settings file."
    fi

    # pip and uv write the venv's own Python into its scripts' first lines: the staging folder's,
    # which is renamed below. Point them at the release's, or no script runs after the switch.
    for script in "$staging"/venv/bin/*; do
        if [ -f "$script" ] && [ ! -L "$script" ] && grep -qsIF "$staging/venv/" "$script"; then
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
sh "$release/share/plasma-assist/packaging/activate.sh" "$release"

if [ "$start" -eq 1 ]; then
    if [ "$auto_update" -eq 1 ]; then
        systemctl --user enable --now plasma-assist-update.timer
        echo "Plasma Assist installs new versions by itself, at night, when it is idle. Turn that off with:"
        echo "    systemctl --user disable --now plasma-assist-update.timer"
    else
        systemctl --user disable --now plasma-assist-update.timer 2>/dev/null || true
    fi
    systemctl --user enable plasma-assist.service
    systemctl --user restart plasma-assist.service
    echo "Started. Next: plasma-assist setup"
else
    echo "Installed. Start it with: systemctl --user enable --now plasma-assist"
fi
