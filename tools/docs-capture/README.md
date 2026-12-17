# docs-capture

Makes the docs site's screenshots and walkthrough clips from the real touch UI, off the device. It runs the UI on SDL's dummy video driver at 800×480, against a fixed fake library: named patches in folders, Surge plus Sampler A and B, and three controllers (Seaboard, LUMI, Keystation). It then drives it with scripted touches.

Nothing reaches the hardware or the network. The engine monitors, the display and the backlight are fakes. The patch loader is the real one, with Surge's OSC replaced by a recorder. Any socket send is refused, and every subprocess gets a canned answer instead of running.

## Run it

```bash
pip install pygame python-osc numpy   # and fonts-dejavu-core: the UI asks for DejaVu Sans
python3 tools/docs-capture/capture.py              # every shot
python3 tools/docs-capture/capture.py --only rack  # one shot (comma-separate several)
python3 tools/docs-capture/capture.py --list       # names and where each is written
```

Stills go to `site/src/assets/screens/`, clips to `site/public/walkthroughs/` (an MP4 and its poster PNG). `--out DIR` writes under another root, for a look before you overwrite. Clips need `ffmpeg`; `--no-clips` skips them.

Each shot runs in its own process from a fresh copy of the library, so shots can't affect each other. The clock is fake and moves exactly 1/30 s a frame, and the encoder settings are fixed. An unchanged shot comes out byte for byte the same, so regenerating everything only changes the files whose screen changed.

## Add a shot

Add a `Shot` to `SHOTS` in `shots.py`, then run it with `--only` and look at the result.

- Steps touch elements by name, looked up in the UI's own layout when the step runs: `("tap", "rack_cards.surge.patch_rect")`, `("press", "nav:Fingered Bass")`, `("hold", 0.8)`. `touch.py` lists the steps and the name forms.
- A still runs its steps, waits for the screen to settle, and saves the last frame. `crop` cuts it to one element.
- `markup` marks named elements, never with sentences. `("outline", name)` draws a thin white outline round one. `("label", n, name)` adds a small numbered label beside it. Labels never sit on a marked element: they go in one row (or column) on a shared side when that fits, or else each where it fits, and a crop grows onto plain background to take in a label outside it.
- A clip (`clip=True`) records its `steps` with the touch marker drawn on the saved frames: a soft circle while the finger is down, a ripple on a tap, a ring that fills during a long-press, and a trail during a drag. `prelude` steps run first, unrecorded, and the poster is the first recorded frame.
- On a page, a still is a normal Markdown image. A clip uses the `Walkthrough` component in an `.mdx` page:

  ```mdx
  import Walkthrough from '../../../components/Walkthrough.astro';

  <Walkthrough name="load-a-patch" alt="What the clip shows" />
  ```

The state every shot starts from is in `harness.py`: the library (`SURGE_LIBRARY`, `SOUNDFONTS`, `CONTROLLERS`, `QUICK_SELECT`) and `seed()`.

A shot can add to that library for itself alone: `library` adds folders of Surge patches and `favorites` adds Quick Select patches, by name. Every other shot keeps the usual library, so its output doesn't change.

Some screens need a system script to answer, such as the audio switches. A shot stands in for one with `harness.script_succeeds()` in a `call` step (see `buffer_script_succeeds` in `shots.py`); the script never runs. The UI's background jobs for those switches run on the fake clock, `harness.JOB_S` after they start, so they finish at the same frame every run.

Other stand-ins, each called from one shot's `call` step:

- `harness.systemctl_succeeds()`: the sampler and looper switches' `sudo -n systemctl` answers success, on the fake clock.
- `harness.wifi_answers()`: nmcli answers with the made-up networks in `WIFI_NETWORKS`, so the Wi‑Fi list and its scan render. Nothing is joined.
- `harness.released_unit(browser)`: the Software rows read as on a unit installed from a release (`RELEASE`), instead of "Development checkout". The UI decides that from `release.json` and the kernel command line's `mpe.slot=`; both are written in the temporary tree, and the product code is untouched.

`tests/test_docs_capture.py` renders one still, checks that a still, a marked-up still and a clip come out the same twice, and checks where labels go. It skips without pygame, and skips the clip without ffmpeg.
