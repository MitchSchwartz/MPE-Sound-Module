#!/bin/bash
# Native client binaries for dev mode on the image.
#
# Dev mode runs the app from a git checkout on /state. The native binaries
# (native/<name>/<name>) are gitignored, and the image has no compiler, so the
# start scripts could neither find nor build them: mpe-fx-host and
# mpe-peak-meter restarted every few seconds, and sl-watchdog with them for want
# of the meter's state file (2026-12-17, about 8,000 restarts).
#
# The image's own tree still holds binaries built from its sources. Where the
# checkout's native/<name> is identical to the image's, that binary is the right
# one: copy it in. Where the sources differ, a copied binary would run old code
# under a new name, so remove any binary there and say why the client cannot
# start until an image carries the change.

# mpe_dev_seed_native IMAGE_TREE CHECKOUT [OWNER]
mpe_dev_seed_native() {
    local image="$1" checkout="$2" owner="${3:-}" dir name src dst
    if [ ! -d "$image/native" ]; then
        echo "dev-mode: no image tree at $image; native clients not copied" >&2
        return 0
    fi
    for dir in "$image"/native/*/; do
        dir="${dir%/}"
        name="${dir##*/}"
        src="$dir/$name"
        dst="$checkout/native/$name/$name"
        [ -x "$src" ] && [ -d "$checkout/native/$name" ] || continue
        if diff -rq -x "$name" -x '*.o' "$dir" "$checkout/native/$name" >/dev/null 2>&1; then
            if ! cmp -s "$src" "$dst" 2>/dev/null; then
                cp "$src" "$dst"
                chmod 0755 "$dst"
                echo "dev-mode: $name copied from the image (sources match)"
            fi
            # Newer than its sources, so the start scripts' staleness checks pass.
            touch "$dst"
            if [ -n "$owner" ] && [ "$(id -u)" = 0 ]; then chown "$owner:" "$dst"; fi
        else
            rm -f "$dst"
            echo "dev-mode: native/$name differs from the image's, and the unit has no compiler; $name will not start until an image carries the change" >&2
        fi
    done
    return 0
}
