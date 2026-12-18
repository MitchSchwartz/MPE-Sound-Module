#!/bin/bash
# Native client binaries: build-if-missing only when the tree can be written.
#
# The start-mpe-* scripts used to compile into native/ whenever the binary was
# missing. In an image the code tree is read-only, and a compile attempt there
# fails halfway with a compiler error that does not say why. So: build when the
# directory is writable (today's behaviour on a git checkout), and otherwise
# refuse with a message that names the cause and the fix.

# mpe_native_require NAME BIN BUILDER
#   NAME     label for messages (mpe-peak-meter)
#   BIN      expected binary path
#   BUILDER  build script, run with --required when BIN is missing
mpe_native_require() {
    local name="$1" bin="$2" builder="$3" dir
    dir="$(dirname "$bin")"
    if [ ! -x "$bin" ]; then
        if [ ! -w "$dir" ]; then
            echo "$name: $bin is missing and $dir is not writable (read-only code tree)." >&2
            echo "$name: not building at start. Build it into the image, or run $builder --required on a writable checkout." >&2
            return 1
        fi
        if ! command -v make >/dev/null 2>&1; then
            echo "$name: $bin is missing and this unit has no compiler (an image in dev mode)." >&2
            echo "$name: scripts/dev-mode.sh deploy copies it from the image when native/$name matches the image's sources." >&2
            return 1
        fi
        "$builder" --required || return 1
    fi
    if [ ! -x "$bin" ]; then
        echo "$name: binary missing after build" >&2
        return 1
    fi
}

# mpe_native_dir_writable DIR — true when a rebuild may write into DIR.
mpe_native_dir_writable() {
    [ -w "$1" ]
}
