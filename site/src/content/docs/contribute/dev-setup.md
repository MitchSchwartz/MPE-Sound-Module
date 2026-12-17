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

To try the touch interface in a window on your computer:

```bash
python3 -m py_compile touch_patch_browser.py patch_browser/backlight.py
MPE_TOUCH_WINDOWED=1 python3 touch_patch_browser.py
```

Set `MPE_TOUCH_EVDEV=0` there if touches go missing: it uses SDL's pointer input instead of reading a touch panel directly.

The working rules for this repo, including what must never be committed, are in [`AGENTS.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/AGENTS.md).
