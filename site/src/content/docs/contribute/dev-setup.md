---
title: Dev setup
description: Run the tests and try the touch screen on your computer.
type: how-to
sidebar:
  order: 1
---

Clone the repo and run the test suite before opening a pull request:

```bash
python3 -m unittest discover -s tests -q
```

To try the touch interface in a window on your computer, run `MPE_TOUCH_WINDOWED=1 python3 touch_patch_browser.py`.

The working rules for this repo, including what must never be committed, are in [`AGENTS.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/AGENTS.md).
