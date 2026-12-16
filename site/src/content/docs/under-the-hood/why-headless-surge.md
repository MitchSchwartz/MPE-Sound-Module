---
title: Why headless Surge
description: Why the module runs one synth without its GUI, and why it isn't built on Zynthian.
type: explanation
sidebar:
  order: 2
---

Surge XT runs without its graphical interface: no desktop, nothing to draw, more of the Pi left for sound. MPE is always on, so there's nothing to reconfigure after a patch change.

Zynthian is a multi-engine workstation. Keeping MPE on through its general-purpose preset system has been a known problem, and this project avoids it by doing one thing. The longer answer is the first question in [`FAQ.md`](https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/FAQ.md).
