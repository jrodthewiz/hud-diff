"""Deterministic screen-space triage. No network, model or automatic aesthetic verdict."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys


def pct(n, total):
    return round(100 * int(n) / total, 6)


def lab(rgb):
    # Published OKLab matrices. Process short strips to bound working memory.
    x = rgb.astype(np.float32) / 255
    x = np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)
    r, g, b = x.transpose(2, 0, 1)
    l = np.cbrt(.41222147*r + .53633254*g + .05144599*b)
    m = np.cbrt(.21190350*r + .68069955*g + .10739696*b)
    s = np.cbrt(.08830246*r + .28171884*g + .62997870*b)
    return np.stack([.21045426*l + .79361779*m - .00407205*s,
                     1.97799850*l - 2.42859221*m + .45059371*s,
                     .02590404*l + .78277177*m - .80867577*s])


def screen(path):
    with Image.open(path) as im:
        if im.width * im.height > 16777216 or max(im.size) > 16384 or getattr(im, "is_animated", False):
            raise ValueError("Use a single still frame up to 16 megapixels")
        if ("A" in im.getbands() or "transparency" in im.info) and im.convert("RGBA").getchannel("A").getextrema()[0] < 255:
            raise ValueError("Composite transparent inputs over the production background first")
        return im.convert("RGB")


def rect(box, width, height):
    if not (isinstance(box, list) and len(box) == 4 and all(type(n) is int for n in box)):
        raise ValueError("Boxes must be [x,y,width,height] in capture pixels")
    x, y, w, h = box
    if min(x, y) < 0 or min(w, h) < 1 or x+w > width or y+h > height:
        raise ValueError("Box outside matched frames")
    return x, y, x+w, y+h


def area(a):
    return (a[2]-a[0]) * (a[3]-a[1])


def overlap(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def inspect_layout(layout, size, flags):
    if not isinstance(layout, dict) or set(layout) - {"hud", "subjects", "text", "safe", "roi", "strings"}:
        raise ValueError("Use hud, subjects, text, safe, roi, strings only")
    groups = {}
    for name in ("hud", "subjects", "text", "roi"):
        data = layout.get(name, {})
        if not isinstance(data, dict) or len(data) > 200:
            raise ValueError("Use up to 200 named rectangles per group")
        groups[name] = {k: rect(v, *size) for k, v in data.items()}
    report = {}
    for h, a in groups["hud"].items():
        for s, b in groups["subjects"].items():
            n = overlap(a, b)
            if n:
                flags.append("HUD over subject: %s / %s" % (h, s))
                report[h + "/" + s] = {"pixels": n, "subject_pct": pct(n, area(b))}
    texts = list(groups["text"].items())
    for i, (name, a) in enumerate(texts):
        for other, b in texts[:i]:
            if overlap(a, b):
                flags.append("Text collision: %s / %s" % (name, other))
    if "safe" in layout:
        safe = rect(layout["safe"], *size)
        for k, a in list(groups["hud"].items()) + texts:
            if overlap(a, safe) < area(a):
                flags.append("Outside safe area: " + k)
    return report, groups


def compare(images, groups, threshold):
    w, h = images[0].size
    histograms = [np.zeros(256, np.int64) for im in images]
    mask = np.zeros((h, w), bool)
    exact = 0
    for y in range(0, h, 96):
        strips = []
        for im, hist in zip(images, histograms):
            crop = im.crop((0, y, w, min(y+96, h)))
            hist += crop.convert("L").histogram()
            strips.append(np.asarray(crop))
        if len(strips) == 2:
            a, b = strips
            exact += np.count_nonzero(np.any(a != b, axis=2))
            mask[y:y+96] = ((lab(a)-lab(b))**2).sum(axis=0) >= (threshold/100)**2
    light = []
    for hist in histograms:
        light.append(dict(luma_16_bins=hist.reshape(16, 16).sum(axis=1).tolist(),
                          near_black_pct=pct(hist[:4].sum(), w*h),
                          near_white_pct=pct(hist[252:].sum(), w*h)))
    if len(images) == 1:
        return light, None
    changed = int(mask.sum())
    region = {}
    for group, boxes in groups.items():
        for name, (x, y, r, b) in boxes.items():
            part = mask[y:b, x:r]
            region[group + "/" + name] = pct(part.sum(), part.size)
    bounds = None
    if changed:
        xs, ys = np.flatnonzero(mask.any(axis=0)), np.flatnonzero(mask.any(axis=1))
        bounds = [int(xs[0]), int(ys[0]), int(xs[-1]+1), int(ys[-1]+1)]
    return light, dict(exact_pixels=int(exact), exact_pct=pct(exact, w*h), perceptual_pixels=changed,
                       perceptual_pct=pct(changed, w*h), threshold_oklab100=threshold,
                       changed_bounds_xyxy=bounds, region_pct=region)


def sheet(images, folder, seed):
    folder.mkdir(parents=True, exist_ok=True)
    swap = secrets.randbits(1) if seed is None else hashlib.sha256(seed.encode()).digest()[0] % 2
    order = [1, 0] if swap else [0, 1]
    w, h = images[0].size
    scale = min(1, 950/w, 1024/h)
    w, h = max(1, round(w*scale)), max(1, round(h*scale))
    canvas = Image.new("RGB", (2*w+24, h+32), "#161616")
    pen = ImageDraw.Draw(canvas)
    for i, source in enumerate(order):
        x = 8+i*(w+8)
        pen.text((x, 6), "AB"[i], fill="white")
        canvas.paste(images[source].resize((w, h), Image.Resampling.LANCZOS), (x, 24))
    # No labels beyond A/B, filenames, deltas or metadata in the reviewer copy.
    with (folder / "blind.png").open("xb") as f:
        canvas.save(f, "PNG")
    return dict(zip("AB", order))


def main(argv):
    p = argparse.ArgumentParser(prog="hud_diff.py", description=__doc__)
    p.add_argument("before", type=Path)
    p.add_argument("after", nargs="?", type=Path)
    p.add_argument("--layout", type=Path, help='Candidate JSON, e.g. {"hud":{"play":[0,0,90,40]},"subjects":{"foot":[60,0,30,40]},"text":{},"roi":{},"safe":[0,0,100,100],"strings":[]}')
    p.add_argument("--threshold", type=float, default=2, help="100 x Euclidean OKLab distance, default 2")
    p.add_argument("--ocr", action="store_true", help="Use local Tesseract to check candidate debug text")
    p.add_argument("--sheet", type=Path, help="New blind.png in output directory. Keep stdout private as the answer key.")
    p.add_argument("--seed", help="Private sheet shuffle seed to reproduce a review")
    p.add_argument("--summary", action="store_true", help="Print a short text report")
    p.add_argument("--fail-on-flags", action="store_true", help="Exit 1 when a check needs attention")
    p.add_argument("--critical", action="store_true", help="Force review of safety, interaction or small correctness changes")
    args = p.parse_args(argv)
    global np, Image, ImageDraw
    try:
        import numpy as np
        from PIL import Image, ImageDraw
    except ImportError:
        p.error("Use a Python environment with NumPy and Pillow >= 9.1")
    if not 0 < args.threshold <= 100 or (args.sheet and not args.after):
        p.error("Threshold must be (0,100]. A sheet requires two captures.")
    try:
        paths = [args.before] + ([args.after] if args.after else [])
        images = [screen(path) for path in paths]
        size = images[0].size
        if size != images[-1].size:
            raise ValueError("Capture dimensions differ. Match viewport, camera and state before judging.")
        flags = []
        layout = json.loads(args.layout.read_text(encoding="utf-8-sig")) if args.layout else {}
        overlaps, groups = inspect_layout(layout, size, flags)
        strings = layout.get("strings", [])
        if not isinstance(strings, list) or not all(isinstance(x, str) for x in strings):
            raise ValueError("strings must be an array of visible labels")
        check = "provided labels" if strings else "unchecked"
        if args.ocr:
            exe = shutil.which("tesseract")
            if exe:
                result = subprocess.run([exe, str(paths[-1].resolve()), "stdout", "--psm", "11"],
                                        capture_output=True, timeout=15, env=dict(os.environ, OMP_THREAD_LIMIT="1"))
                if result.returncode:
                    raise ValueError("Local OCR failed")
                check = "OCR + supplied labels" if strings else "OCR"
                strings.append(result.stdout.decode("utf-8", "replace"))
                # Small white text over dark panels can vanish in sparse-page OCR.
                from PIL import ImageOps
                mono = ImageOps.invert(images[-1].convert("L"))
                scale = min(2, 3200 / max(size))
                mono = mono.resize(tuple(max(1, round(x*scale)) for x in size), Image.Resampling.BICUBIC)
                buf = io.BytesIO()
                mono.save(buf, format="PPM")
                retry = subprocess.run([exe, "stdin", "stdout", "--psm", "11"], input=buf.getvalue(),
                                       capture_output=True, timeout=15, env=dict(os.environ, OMP_THREAD_LIMIT="1"))
                if retry.returncode:
                    flags.append("Light text OCR unavailable")
                else:
                    strings.append(retry.stdout.decode("utf-8", "replace"))
            else:
                flags.append("Tesseract unavailable")
        if re.search(r"\b(qa\s*canvas|download\s+video|debug\s+(overlay|panel)|record\W+stop\W+download|localhost:\d+)\b",
                     " ".join(strings), re.I):
            flags.append("Possible baked debug controls")
        light, delta = compare(images, groups, args.threshold)
        for key in ("near_white_pct", "near_black_pct"):
            if light[-1][key] >= 5 or (delta and light[-1][key]-light[0][key] >= 1):
                flags.append("Check clipping: " + key)
        if args.critical or (delta and any(v >= 1 or (k.startswith("roi/") and v > 0)
                                          for k, v in delta["region_pct"].items())):
            flags.append("Review critical or concentrated change")
        advice = "inspect flags" if flags else "single-frame preflight"
        if delta and not flags:
            advice = ("micro change, skip full panel" if delta["perceptual_pct"] < 1
                      else "eligible for blind review")
        out = dict(size=size, sha256=[hashlib.sha256(f.read_bytes()).hexdigest() for f in paths],
                   brightness=light, difference=delta, hud_subject=overlaps, text_source=check,
                   geometry_supplied=[k for k in groups if groups[k]], flags=flags, triage=advice)
        if args.sheet:
            out["private_key_zero_based"] = sheet(images, args.sheet, args.seed)
        if args.summary:
            print(f"HUD DIFF    {size[0]} x {size[1]} px")
            if delta:
                print(f"Changed     {delta['perceptual_pct']:.2f}% of the image")
                for region, value in delta['region_pct'].items():
                    print(f"            {value:.2f}% of {region}")
            for flag in flags:
                print("! " + flag)
            print(f"{len(flags)} review flag(s)")
        else:
            print(json.dumps(out, indent=2, allow_nan=False))
        return int(args.fail_on_flags and bool(flags))
    except (ValueError, OSError, subprocess.TimeoutExpired, Image.DecompressionBombError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
