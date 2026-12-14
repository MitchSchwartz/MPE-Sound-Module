#!/bin/bash
# shellcheck shell=bash
# Credential shapes that must never leave a device: GitHub tokens, Tailscale auth
# keys, PEM/OpenSSH private keys. One copy, used by the state capture
# (scripts/provision/capture-external-state.sh) and the release leak scan
# (scripts/image/make-release.sh). An extended regex for grep -E.
# shellcheck disable=SC2034  # read by the scripts that source this file
MPE_SECRET_REGEX='ghp_|github_pat_|tskey-|tskey-auth|BEGIN .*PRIVATE KEY'
