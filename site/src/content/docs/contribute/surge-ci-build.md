---
title: The Surge build in CI
description: How the release image gets its Surge XT binary, and how to fetch or rebuild it.
type: reference
sidebar:
  order: 5
---

The release image doesn't take its `surge-xt-cli` from a Pi. GitHub Actions builds it in [`.github/workflows/surge-build.yml`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/.github/workflows/surge-build.yml).

## What it builds

- The commit in `config/platform/surge-commit`.
- On a native arm64 runner (`ubuntu-24.04-arm`), inside a Debian Trixie container pinned by digest: the same Debian release the module runs.
- With the same packages as `install-pi5-day0-tier1.sh` and the same command a Pi build uses: `scripts/build-surge.sh --arch a76 --commit <sha>`, so the CMake flags and `-mcpu=cortex-a76` match. The container step is `scripts/ci/surge-build-in-container.sh`.
- `scripts/install-surge-from-build.sh` then writes the provenance file.

Before uploading, the job checks that `file` reports aarch64, that `--version` carries the short commit, and that the provenance file names the same commit, `cortex-a76` and the binary's sha256.

## Get the binary

The binary and `surge-xt-cli.provenance` are uploaded as the artifact `surge-xt-cli-a76`. Artifacts lose the executable bit, so run `chmod 755` on the binary after you download it.

To run the build by hand:

```bash
gh workflow run surge-build.yml
```

Other workflows call it with `uses: ./.github/workflows/surge-build.yml` and read the commit from `needs.<job>.outputs.commit`.

## Caching

The binary is cached as `surge-xt-cli-<commit>-a76`. GitHub drops a cache that hasn't been used for 7 days, and a tag build can't read the cache made on `dev`.

On a miss the job builds again. The run's summary then records the build time, size and sha256, and the log shows `df -h` before and after.
