#!/bin/sh
# DeskPilot for Linux: installs or updates DeskPilot for the person who runs it.
#
#   sh install.sh               from the folder of the unpacked zip, or by itself: then it downloads the latest release
#   sh install.sh --uninstall   removes the program; chats, settings and projects stay
#
# Everything is in ~/.local/opt/deskpilot, with a Python of its own, so an update of the system's Python cannot break
# it. Chats and settings (~/.local/share/DeskpilotWeb) and projects are never touched. A new version is made ready
# beside the old one and takes its place at the very end. If something fails before that, the old one still works.
set -eu

REPO=https://github.com/shuhdonk/DeskPilot
UV=https://github.com/astral-sh/uv/releases/latest/download
PYTHON=3.12
VOICE=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
VOICE_SUMS="6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb  kokoro-v1.0.int8.onnx
bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d  voices-v1.0.bin"
ROOT="$HOME/.local/opt/deskpilot"
SHARE="${XDG_DATA_HOME:-$HOME/.local/share}"
MENU="$SHARE/applications/deskpilot.desktop"

say() { printf '\n%s\n' "$*"; }
stop() { printf '\nDeskPilot: %s\n' "$*" >&2; exit 1; }

ask() {     # a question that can be answered with y; no when nobody can answer
    [ "$TTY" = yes ] || return 1
    printf '\n%s [y/N] ' "$1"
    read -r reply || return 1
    case "$reply" in [yY]*) return 0 ;; esac
    return 1
}

is_open() {     # this person's own Python with web_main.py, not an editor that shows the file
    for f in $(grep -lszx 'web_main\.py' /proc/[0-9]*/cmdline); do
        [ -O "$f" ] || continue
        case "$(tr '\0' '\n' < "$f" 2>/dev/null | head -n 1)" in python*|*/python*) return 0 ;; esac
    done
    return 1
}

only_one() {    # a second installer at the same time would remove what the first one is making
    exec 9> "$ROOT/.lock"
    if command -v flock >/dev/null 2>&1; then flock -n 9 || [ $? != 1 ] || { WORK=""; stop "this installer is already running."; }; fi
}

wait_until_closed() {
    while is_open; do
        [ "$TTY" = yes ] || stop "it is open. Close it and run this again."
        printf '\nDeskPilot is open. Close it, then press Enter. '
        read -r reply || stop "it is still open."
    done
}

finished() {
    code=$?
    trap - EXIT
    if [ -n "$NEW" ]; then rm -rf "$NEW"; fi
    if [ -n "$WORK" ]; then rm -rf "$WORK"; fi
    if [ "$code" != 0 ]; then
        printf '\nNot finished. It stopped at: %s\n' "$STEP" >&2
        if [ "$READY" = yes ]; then echo "DeskPilot itself is installed. It starts with: sh $ROOT/deskpilot.sh" >&2
        elif [ -f "$ROOT/deskpilot.sh" ]; then echo "The DeskPilot that was installed before still works." >&2; fi
        echo "Run the same command again after fixing it. If you need help, copy the text above." >&2
    fi
    exit "$code"
}

packages() {
    if command -v pacman >/dev/null 2>&1; then
        want="curl tar gcc portaudio nss libsecret wl-clipboard xcb-util-cursor xcb-util-wm xcb-util-keysyms xcb-util-image xcb-util-renderutil libxkbcommon-x11"
        missing=$(pacman -T $want || true)
        install="pacman -S --needed --noconfirm"
        hint="If a file was not found, update the system first: sudo pacman -Syu"
    elif command -v dnf >/dev/null 2>&1; then
        want="curl tar gcc portaudio-devel nss libsecret wl-clipboard xcb-util-cursor xcb-util-wm xcb-util-keysyms xcb-util-image xcb-util-renderutil libxkbcommon-x11"
        missing=$(for p in $want; do rpm -q --whatprovides "$p" >/dev/null 2>&1 || echo "$p"; done)
        install="dnf install -y"
        hint=""
    elif command -v apt-get >/dev/null 2>&1; then
        want="curl ca-certificates tar gcc libc6-dev portaudio19-dev libnss3 libsecret-tools wl-clipboard libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-xinerama0 libxkbcommon-x11-0 libopengl0"
        missing=$(for p in $want; do dpkg-query -W -f='${Status}\n' "$p" 2>/dev/null | grep -q '^install ok installed' || echo "$p"; done)
        install="apt-get install -y"
        hint="If a package was not found, run this first: sudo apt-get update"
    else
        say "This Linux has no pacman, dnf or apt, so this script cannot install system packages here."
        echo "DeskPilot needs: curl, tar, a C compiler, PortAudio with its header files, NSS, secret-tool and the xcb-util libraries."
        for p in curl tar cc; do command -v "$p" >/dev/null 2>&1 || stop "$p is missing."; done
        return 0
    fi
    missing=$(echo $missing)
    if [ -z "$missing" ]; then echo "Everything is there."; return 0; fi
    echo "Missing: $missing"
    command -v sudo >/dev/null 2>&1 || stop "sudo is missing. Run this as root, then start again: $install $missing"
    echo "Your password is needed for this step only."
    case "$install" in apt-get*) sudo apt-get update || echo "Not every package list could be read. Going on with the others." ;; esac
    sudo $install $missing || stop "the system packages could not be installed. $hint"
}

fetch() { curl -fL --retry 3 --progress-bar -o "$2" "$1" || stop "could not download $1"; }

get_uv() {      # Astral's uv: brings the Python and installs the parts
    case "$(uname -m)" in
        x86_64|amd64) arch=x86_64 ;;
        aarch64|arm64) arch=aarch64 ;;
        *) stop "there is no ready-made Python for this processor ($(uname -m))." ;;
    esac
    name="uv-$arch-unknown-linux-gnu"
    fetch "$UV/$name.tar.gz" "$WORK/$name.tar.gz"
    fetch "$UV/$name.tar.gz.sha256" "$WORK/uv.sha256"
    (cd "$WORK" && sha256sum -c uv.sha256 >/dev/null) || stop "the download of uv is damaged. Try again."
    tar -xzf "$WORK/$name.tar.gz" -C "$WORK"
    mkdir -p "$ROOT/tools"
    mv "$WORK/$name/uv" "$ROOT/tools/uv.new"
    chmod +x "$ROOT/tools/uv.new"
    mv -f "$ROOT/tools/uv.new" "$ROOT/tools/uv"
}

get_program() {     # leaves the program's files in $SOURCE
    if [ -n "$SOURCE" ]; then return 0; fi
    page=$(curl -fsSL -o /dev/null -w '%{url_effective}' "$REPO/releases/latest") || stop "GitHub cannot be reached."
    version=${page##*/v}
    case "$version" in ""|*[!0-9.]*) stop "the latest version could not be found at $REPO/releases" ;; esac
    zip="DeskPilot-$version-linux.zip"
    fetch "$REPO/releases/download/v$version/$zip" "$WORK/$zip"
    fetch "$REPO/releases/download/v$version/DeskPilot-$version-SHA256SUMS.txt" "$WORK/sums"
    grep " [ *]*$zip\$" "$WORK/sums" > "$WORK/sum" || stop "there is no checksum for $zip"
    (cd "$WORK" && sha256sum -c sum >/dev/null) || stop "the download is damaged. Try again."
    SOURCE="$WORK/program"
    "$PY" -m zipfile -e "$WORK/$zip" "$SOURCE"
}

get_voice() {       # for read aloud. It stays for later updates, and DeskPilot works without it
    there="$ROOT/kokoro_models"
    for data in "$HOME/DeskpilotWeb" "$SHARE/DeskpilotWeb"; do
        own=""      # any model and any voices that DeskPilot can use
        for f in kokoro-v0_19.onnx kokoro-v1.0.int8.onnx kokoro-v1.0.onnx; do if [ -f "$data/kokoro_models/$f" ]; then own=1; fi; done
        for f in voices-v1.0.bin af_heart.json; do if [ -n "$own" ] && [ -f "$data/kokoro_models/$f" ]; then return 0; fi; done
    done
    printf '%s\n' "$VOICE_SUMS" > "$WORK/voice.sums" || return 0
    if (cd "$there" && sha256sum -c "$WORK/voice.sums") >/dev/null 2>&1; then return 0; fi
    echo "Getting the voice for read aloud (120 MB)"
    if (mkdir "$WORK/voice" && cd "$WORK/voice" && for f in kokoro-v1.0.int8.onnx voices-v1.0.bin; do
            curl -fL --retry 3 --progress-bar -o "$f" "$VOICE/$f" || exit 1; done; sha256sum -c "$WORK/voice.sums" >/dev/null 2>&1) \
            && mkdir -p "$there" && mv -f "$WORK/voice"/* "$there/"; then :
    else
        echo "The voice could not be installed. Everything but read aloud works. Run the installer again to get it."
    fi
}

program_folders() {     # DeskPilot folders that were installed by hand before there was this script
    find "$HOME" -maxdepth 5 \( -path "$ROOT" -o -path "$HOME/.cache" -o -name node_modules -o -name _agents \) -prune \
        -o -type f -name web_main.py -print 2>/dev/null | while IFS= read -r f; do
        if [ -f "${f%/*}/deskpilot.py" ] && [ -x "${f%/*}/.venv/bin/python" ]; then printf '%s\n' "${f%/*}"; fi
    done
}

own_files() {       # what the installer did not put into this version folder, or what was changed there later
    (
        cd "$1"
        if [ ! -f .installed ]; then echo "(its list of files is missing)"; exit 0; fi
        find . \( -path ./.venv -o -name __pycache__ \) -prune -o ! -type d -print | grep -Fvxf .installed || true
        find . \( -path ./.venv -o -name __pycache__ \) -prune -o -type f -newer .installed -print
    ) | sort -u | head -n 5
}

bring_projects() {      # all folders in one call: the one that was used last goes first
    list=$(program_folders; for old in "$ROOT"/app-*; do if [ "$old" != "$now" ]; then printf '%s\n' "$old"; fi; done)
    set -f; IFS='
'
    set -- $list
    unset IFS; set +f
    [ $# = 0 ] || "$now/.venv/bin/python" "$now/project_folder.py" "$@" </dev/null || echo "Not everything could be copied. It is still in the old folder."
}

put() { cp "$1" "$2.new"; mv -f "$2.new" "$2"; }

menu_entry() {
    mkdir -p "${1%/*}"
    cat > "$1.new" <<END
[Desktop Entry]
Type=Application
Name=DeskPilot
Comment=AI assistant and coding workspace
Exec="$ROOT/deskpilot.sh"
Icon=$ROOT/deskpilot.png
Terminal=false
Categories=Development;Utility;
StartupNotify=true
StartupWMClass=DeskPilot
END
    chmod +x "$1.new"
    mv -f "$1.new" "$1"
}

refresh_menu() {
    for tool in update-desktop-database; do
        command -v $tool >/dev/null 2>&1 && $tool "$SHARE/applications" >/dev/null 2>&1 || true
    done
    for tool in kbuildsycoca6 kbuildsycoca5; do
        if command -v $tool >/dev/null 2>&1; then $tool >/dev/null 2>&1 || true; break; fi
    done
}

desktop_folder() {
    folder=$(xdg-user-dir DESKTOP 2>/dev/null || true)
    if [ -n "$folder" ] && [ "$folder" != "$HOME" ] && [ "$folder" != "$HOME/" ] && [ -d "$folder" ]; then printf '%s\n' "$folder"; fi
}

uninstall() {
    [ -d "$ROOT" ] || stop "it is not installed in $ROOT"
    [ -f "$ROOT/deskpilot.sh" ] || [ -d "$ROOT/tools" ] || stop "$ROOT was not made by this script, so it stays."
    only_one
    wait_until_closed
    for old in "$ROOT"/app-*; do
        [ -d "$old" ] || continue
        mine=$(own_files "$old")
        [ -z "$mine" ] || stop "these files in $old are not part of DeskPilot. Move them away first:
$mine"
    done
    exec 9>&-
    rm -rf "$ROOT"
    rm -f "$MENU"
    desk=$(desktop_folder)
    if [ -n "$desk" ]; then rm -f "$desk/deskpilot.desktop"; fi
    refresh_menu
    data="$HOME/DeskpilotWeb"; [ -d "$data" ] || data="$SHARE/DeskpilotWeb"
    say "DeskPilot is removed. Your chats and settings are still in $data, and your projects where they were."
}

main() {
    TTY=no; READY=no; NEW=""; WORK=""; SOURCE=""; STEP="the start"
    [ "$(uname -s)" = Linux ] || stop "this installer is for Linux."
    [ "$(id -u)" != 0 ] || stop "run it as yourself, without sudo. It asks for your password when it needs it."
    case "$HOME" in /*) ;; *) stop "your home folder is unknown." ;; esac
    case "$ROOT" in *[\"\$\`\\%]*) stop "the name of your home folder has a character that a menu entry cannot hold." ;; esac
    # Piped from curl, this script is the input: questions have to come from the terminal.
    if [ -t 0 ]; then TTY=yes
    elif [ -t 1 ] && (: < /dev/tty) 2>/dev/null; then exec < /dev/tty; TTY=yes
    else exec < /dev/null; fi

    case "${1:-}" in
        "") ;;
        --uninstall) uninstall; return 0 ;;
        *) stop "unknown option $1. Known: --uninstall" ;;
    esac
    case "$0" in *.sh)
        here=$(cd "$(dirname "$0")" && pwd)
        if [ -f "$here/web_main.py" ] && [ -f "$here/requirements.txt" ]; then SOURCE="$here"; fi ;;
    esac

    trap finished EXIT
    trap 'exit 130' INT TERM HUP
    wait_until_closed
    first=yes; if [ -f "$MENU" ]; then first=no; fi

    STEP="the free disk space"
    mkdir -p "$ROOT"
    only_one
    free=$(df -Pk "$ROOT" | awk 'NR==2 {print int($4/1048576)}')
    [ "$free" -ge 5 ] || stop "it needs about 5 GB of free space in your home folder while it installs. There are $free GB."
    rm -rf "$ROOT"/download.*                                   # left by a computer that was switched off
    WORK=$(mktemp -d "$ROOT/download.XXXXXX")

    STEP="the system packages"; say "1 of 5  Checking the system packages"
    packages

    STEP="Python"; say "2 of 5  Getting Python $PYTHON for DeskPilot"
    get_uv
    export UV_CACHE_DIR="$ROOT/cache" UV_PYTHON_INSTALL_DIR="$ROOT/python" UV_NO_CONFIG=1
    unset VIRTUAL_ENV PYTHONPATH PYTHONHOME || true
    "$ROOT/tools/uv" python install --no-bin "$PYTHON"
    PY=$("$ROOT/tools/uv" python find --managed-python --no-project "$PYTHON")

    STEP="the DeskPilot files"; say "3 of 5  Getting DeskPilot"
    get_program
    for f in web_main.py deskpilot.py requirements.txt run.sh install.sh deskpilot.png project_folder.py; do
        [ -f "$SOURCE/$f" ] || stop "$f is missing in the DeskPilot files. This script needs version 1.5.0 or newer."
    done
    version=$(sed -n 's/^VERSION *= *"\([0-9.]*\)".*/\1/p' "$SOURCE/deskpilot.py" | head -n 1)
    [ -n "$version" ] || stop "these files have no version number."
    NEW="$ROOT/app-$version-$(date +%Y%m%d%H%M%S)"
    mkdir "$WORK/app"
    # Only the program: an unpacked folder that was used before can also hold projects and an old .venv.
    (cd "$SOURCE" && tar -cf - *.py *.html *.png *.sh *.md requirements.txt ui next) | (cd "$WORK/app" && tar -xmf -)
    rm -f "$WORK/app/MEMORY.md"
    (cd "$WORK/app" && find . ! -type d -print > .installed)    # an update removes these and nothing else
    mv "$WORK/app" "$NEW"

    STEP="the Python parts"; say "4 of 5  Installing the parts DeskPilot needs (about 1 GB the first time)"
    cp "$NEW/requirements.txt" "$WORK/requirements.txt"
    if [ -e /proc/driver/nvidia/version ]; then
        echo "nvidia-cudnn-cu12" >> "$WORK/requirements.txt"      # dictation on the graphics card needs both
    else
        grep -v '^nvidia-' "$NEW/requirements.txt" > "$WORK/requirements.txt"
    fi
    "$ROOT/tools/uv" venv --quiet --seed --managed-python --python "$PYTHON" "$NEW/.venv"
    "$ROOT/tools/uv" pip install --python "$NEW/.venv/bin/python" -r "$WORK/requirements.txt"
    STEP="the check of the parts"
    "$NEW/.venv/bin/python" -c 'import tkinter; tkinter.Tcl(); import openai, webview, dbus_next, pyaudio; from PyQt6 import QtWebEngineWidgets' ||
        stop "a part does not work. The line above names the library that is missing."
    plugin=$(find "$NEW/.venv" -name libqxcb.so | head -n 1)
    if [ -n "$plugin" ] && ldd "$plugin" | grep 'not found' >&2; then stop "the window system library above is missing."; fi

    get_voice

    STEP="the menu entry"; say "5 of 5  Adding DeskPilot to the menu"
    wait_until_closed
    put "$NEW/deskpilot.png" "$ROOT/deskpilot.png"
    put "$NEW/install.sh" "$ROOT/install.sh"
    cat > "$ROOT/deskpilot.sh.new" <<END
#!/bin/sh
cd "\$(dirname "\$0")" && exec sh "./${NEW##*/}/run.sh" "\$@"
END
    chmod +x "$ROOT/deskpilot.sh.new"
    mv -f "$ROOT/deskpilot.sh.new" "$ROOT/deskpilot.sh"        # from here on the new version is the one that starts
    now="$NEW"; NEW=""; READY=yes
    menu_entry "$MENU"
    desk=$(desktop_folder)
    if [ -n "$desk" ]; then
        if [ -f "$desk/deskpilot.desktop" ] || { [ "$first" = yes ] && ask "Put an icon on the desktop too?"; }; then
            menu_entry "$desk/deskpilot.desktop"
        fi
    fi
    refresh_menu

    STEP="the projects of an older DeskPilot folder"
    bring_projects
    for old in "$ROOT"/app-*; do
        if [ "$old" = "$now" ] || [ ! -d "$old" ]; then continue; fi
        mine=$(own_files "$old")
        if [ -z "$mine" ]; then rm -rf "$old"
        else printf '\n%s stays, because of files that are not part of DeskPilot:\n%s\n' "$old" "$mine"; fi
    done
    "$ROOT/tools/uv" cache prune >/dev/null 2>&1 || true

    say "DeskPilot $version is installed. You'll find it in the start menu."
    echo "Start it from a terminal:  sh ~/.local/opt/deskpilot/deskpilot.sh"
    echo "Update it later:           sh ~/.local/opt/deskpilot/install.sh"
    echo "Remove it:                 sh ~/.local/opt/deskpilot/install.sh --uninstall"
}

main "$@"; exit
