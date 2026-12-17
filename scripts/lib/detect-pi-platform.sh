#!/usr/bin/env bash
# Detect Raspberry Pi board family from device tree.
# shellcheck shell=bash
#
# Usage:
#   source scripts/lib/detect-pi-platform.sh
#   mpe_detect_pi_platform   # prints: pi4 | pi5 | unknown
#
# MPE_PLATFORM=pi4|pi5 (set by a script's --platform argument) answers without
# reading the device tree. An offline image build (MPE_OFFLINE_BUILD=1,
# scripts/lib/offline-build.sh) never reads it: the build host's device tree, if
# it has one, is not the target's.

# shellcheck source=SCRIPTDIR/offline-build.sh
source "$(dirname "${BASH_SOURCE[0]}")/offline-build.sh"

# MPE_DT_MODEL_FILE: test hook (a fake device-tree model file).
mpe_pi_model_string() {
    mpe_offline && return 0
    tr -d '\0' < "${MPE_DT_MODEL_FILE:-/proc/device-tree/model}" 2>/dev/null || true
}

mpe_detect_pi_platform() {
    local model
    case "${MPE_PLATFORM:-}" in
        pi4 | pi5) echo "$MPE_PLATFORM"; return 0 ;;
    esac
    model="$(mpe_pi_model_string)"
    case "$model" in
        *"Raspberry Pi 5"*) echo pi5 ;;
        *"Raspberry Pi 4"*) echo pi4 ;;
        *) echo unknown ;;
    esac
}

mpe_is_raspberry_pi() {
    local model
    case "${MPE_PLATFORM:-}" in
        pi4 | pi5) return 0 ;;
    esac
    model="$(mpe_pi_model_string)"
    case "$model" in
        *Raspberry\ Pi*) return 0 ;;
        *) return 1 ;;
    esac
}

# Git branch for appliance deploys — split by board until Pi 5 merges to main.
mpe_appliance_git_ref() {
    local plat="${1:-}"
    local repo_root="${2:-}"
    if [ -z "$plat" ]; then
        plat="$(mpe_detect_pi_platform)"
    fi
    if [ -z "$repo_root" ]; then
        repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
    fi
    local ref_file="$repo_root/config/platform/appliance-git-ref.${plat}"
    if [ -f "$ref_file" ]; then
        grep -v '^#' "$ref_file" | grep -v '^[[:space:]]*$' | head -1
        return 0
    fi
    if [ -f "$repo_root/config/platform/appliance-git-ref" ]; then
        grep -v '^#' "$repo_root/config/platform/appliance-git-ref" | grep -v '^[[:space:]]*$' | head -1
        return 0
    fi
    echo main
}
