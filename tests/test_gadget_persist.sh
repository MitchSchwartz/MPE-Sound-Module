#!/usr/bin/env bash
# shellcheck disable=SC1091
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=../scripts/lib/gadget-persist.sh
source "$ROOT/scripts/lib/gadget-persist.sh"

fail() {
    echo "FAIL: $*" >&2
    exit 1
}

assert_persist() {
    local env_val="$1"
    local expect="$2"
    MPE_USB_GADGET_PERSIST="$env_val"
    if mpe_gadget_persist_enabled; then
        got=1
    else
        got=0
    fi
    [ "$got" = "$expect" ] || fail "persist($env_val) expected $expect got $got"
}

assert_bind() {
    local profile="$1"
    local persist="$2"
    local expect="$3"
    MPE_AUDIO_PROFILE="$profile"
    MPE_USB_GADGET_PERSIST="$persist"
    if mpe_gadget_should_bind; then
        got=1
    else
        got=0
    fi
    [ "$got" = "$expect" ] || fail "bind(profile=$profile persist=$persist) expected $expect got $got"
}

assert_persist 1 1
assert_persist yes 1
assert_persist 0 0
assert_persist off 0
unset MPE_USB_GADGET_PERSIST
assert_persist "" 1

assert_bind usb-host 0 1
assert_bind usb-host 1 1
assert_bind usb-host-session 0 1
assert_bind usb-host-session 1 1
assert_bind standalone 1 1
assert_bind standalone 0 0

# mpe_gadget_hw_configured: UDC present OR uncommented dr_mode=peripheral
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/udc-empty" "$T/udc-full"
touch "$T/udc-full/1000480000.usb"
printf 'otg_mode=1\n# dtoverlay=dwc2,dr_mode=host\n' >"$T/cfg-none"
printf '[pi5]\ndtoverlay=dwc2,dr_mode=peripheral\n' >"$T/cfg-periph"
printf '#dtoverlay=dwc2,dr_mode=peripheral\n' >"$T/cfg-commented"
assert_hw() {
    local udc="$1" cfg="$2" expect="$3"
    if MPE_UDC_DIR="$T/$udc" MPE_BOOT_CONFIG="$T/$cfg" mpe_gadget_hw_configured; then got=1; else got=0; fi
    [ "$got" = "$expect" ] || fail "hw_configured(udc=$udc cfg=$cfg) expected $expect got $got"
}
assert_hw udc-empty cfg-none 0
assert_hw udc-empty cfg-commented 0
assert_hw udc-empty cfg-periph 1
assert_hw udc-full cfg-none 1
assert_hw udc-missing cfg-none 0

# The overlay can live in the per-device fragment mpe-device.txt beside config.txt;
# it counts only when config.txt includes it. One directory per case, because the
# fragment is found next to the config.
mkcase() {  # NAME CONFIG FRAGMENT
    mkdir -p "$T/$1"
    printf '%b' "$2" >"$T/$1/config.txt"
    [ -z "$3" ] || printf '%b' "$3" >"$T/$1/mpe-device.txt"
}
INC='[all]\ninclude mpe-device.txt\n'
BLK='# BEGIN usb-gadget\n[pi5]\ndtoverlay=dwc2,dr_mode=peripheral\n[all]\n# END usb-gadget\n'
mkcase frag-included "otg_mode=1\n$INC" "$BLK"
mkcase frag-not-included "otg_mode=1\n" "$BLK"
mkcase frag-commented "otg_mode=1\n$INC" '#dtoverlay=dwc2,dr_mode=peripheral\n'
mkcase frag-include-commented "otg_mode=1\n#include mpe-device.txt\n" "$BLK"
mkcase frag-missing "otg_mode=1\n$INC" ""
assert_hw udc-empty frag-included/config.txt 1
assert_hw udc-empty frag-not-included/config.txt 0
assert_hw udc-empty frag-commented/config.txt 0
assert_hw udc-empty frag-include-commented/config.txt 0
assert_hw udc-empty frag-missing/config.txt 0

# Round trip through the real apply script: enable writes the fragment, a second
# run changes nothing, --remove takes it out, a new config.txt (an A/B slot's,
# which ships the include) still sees the overlay from the fragment.
mkdir -p "$T/bin" "$T/boot"
printf '#!/usr/bin/env bash\n[ "$1" = -u ] && { echo 0; exit 0; }\nexec /usr/bin/id "$@"\n' >"$T/bin/id"
chmod +x "$T/bin/id"
printf 'Raspberry Pi 5 Model B Rev 1.0\0' >"$T/model"
STOCK='# stock\ndtparam=audio=on\n[pi5]\notg_mode=1\n[all]\n'
printf '%b' "$STOCK" >"$T/boot/config.txt"
gadget() {
    PATH="$T/bin:$PATH" MPE_BOOT_DIR="$T/boot" MPE_STATE_MOUNTED=0 MPE_DT_MODEL_FILE="$T/model" \
        bash "$ROOT/scripts/apply-usb-gadget-config.sh" "$@"
}
hw() { if MPE_UDC_DIR="$T/udc-empty" MPE_BOOT_CONFIG="$T/boot/config.txt" mpe_gadget_hw_configured; then echo 1; else echo 0; fi; }
[ "$(hw)" = 0 ] || fail "round trip: configured before apply"
gadget >/dev/null || fail "apply failed"
[ "$(hw)" = 1 ] || fail "round trip: not detected after apply"
grep -q 'dr_mode=peripheral' "$T/boot/config.txt" && fail "the overlay went into config.txt, not the fragment"
[ "$(grep -c '^include mpe-device.txt$' "$T/boot/config.txt")" = 1 ] || fail "include line not added exactly once"
head -c "$(printf '%b' "$STOCK" | wc -c)" "$T/boot/config.txt" | cmp -s - <(printf '%b' "$STOCK") \
    || fail "config.txt's own lines changed"
cp "$T/boot/config.txt" "$T/cfg-after-1"
gadget | grep -q 'no change' || fail "second apply was not a no-op"
cmp -s "$T/boot/config.txt" "$T/cfg-after-1" || fail "second apply changed config.txt"
[ "$(grep -c '^include mpe-device.txt$' "$T/boot/config.txt")" = 1 ] || fail "include added twice"
gadget --verify >/dev/null || fail "--verify did not find the overlay in the fragment"
gadget --remove >/dev/null || fail "--remove failed"
[ "$(hw)" = 0 ] || fail "round trip: still detected after --remove"
cmp -s "$T/boot/config.txt" "$T/cfg-after-1" || fail "--remove touched config.txt"
gadget --verify >/dev/null 2>&1 && fail "--verify passed with no overlay"
gadget >/dev/null || fail "re-apply failed"
[ "$(hw)" = 1 ] || fail "round trip: not detected after re-apply"
printf '%b' "# a new slot's config.txt\n[all]\ninclude mpe-device.txt\n" >"$T/boot/config.txt"
[ "$(hw)" = 1 ] || fail "overlay lost when config.txt was replaced"

echo "OK test_gadget_persist.sh"
