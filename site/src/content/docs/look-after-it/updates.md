---
title: Updates
description: How to bring a module up to date.
type: how-to
sidebar:
  order: 1
---

Today a module is updated from git: pull the latest `main` on the Pi, then run `./scripts/configure-pi-paths.sh --local --force` so the services match. Your settings in `/etc/mpe/mpe.env` are kept.

Updates are moving to signed images that install beside the running system and roll back if the new one fails to start. That work is described in [`docs/IMAGE-LAYOUT.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/IMAGE-LAYOUT.md); branches and promotion are in [`docs/GIT-WORKFLOW.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/docs/GIT-WORKFLOW.md).

This page will become the update guide once the images are public.
