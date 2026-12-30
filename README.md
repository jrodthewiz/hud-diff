# HUD Diff

Compare two screenshots and catch a layout mistake even when most of the picture stays the same.

| Original | Button moved 32 pixels |
| --- | --- |
| ![Distance panel with Resume inside the safe area](examples/base.png) | ![Resume crosses the dashed right boundary](examples/shift.png) |

Look at the dashed line on the right. The button still fits on screen, but its edge is 12 pixels outside the safe area. Both screenshots come from the [same HTML panel](examples/panel.html). Append `#shift` to the page address to reproduce the move.

## Try the failing layout

From the repository root with Python 3.10 or newer, run

```sh
python -m pip install -r requirements.txt
python hud_diff.py examples/base.png examples/shift.png --layout examples/shift.json --summary
```

Only 2.83% of the image changes, but the difference covers 40.74% of the new button's rectangle. The actual output is

```text
HUD DIFF    520 x 240 px
Changed     2.83% of the image
            40.74% of hud/resume
! Outside safe area: resume
! Review critical or concentrated change
2 review flag(s)
```

Check the original with `python hud_diff.py examples/base.png --layout examples/base.json --summary`. It should give zero flags.

## Check your own interface

1. Capture two opaque PNGs at the same size, camera angle and animation time.
2. Run `python hud_diff.py before.png after.png` to get JSON with exact and perceptual change counts. The default threshold is 0.02 in OKLab distance. Use `--threshold 3` for 0.03.
3. Supply the **second** image's geometry with `--layout layout.json`. Use pixel rectangles in the form `[left, top, width, height]`. The tool needs these bounds to identify overlaps.

```json
{
  "safe": [16, 16, 488, 208],
  "hud": {"resume": [396, 76, 120, 44]}
}
```

Add named boxes under `text` for collisions, `subjects` for HUD occlusion, or `roi` for important regions. Optional `--ocr` uses a local Tesseract executable to check for debug labels. Use `--fail-on-flags` in CI for exit code 1 on warnings. Invalid inputs exit with 2.

For a blind comparison, add `--sheet out/review` with a fresh directory. Share only `blind.png` and keep the order key in the JSON private. A change percentage can help you find a difference. You still decide which image is better.

Run `python -m unittest -v` to check the example and rectangle rules.
