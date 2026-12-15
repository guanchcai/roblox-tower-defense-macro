"""Run the ScreenReader on test images, show what it saw and how long it took.

Put screenshots in tests/assets/screenReaderTests/, then run:
    python tests/screenReaderTests.py
or pass image paths to check specific files:
    python tests/screenReaderTests.py path/to/image.png
Read each image several times for steadier timings:
    python tests/screenReaderTests.py --runs 5

For each image it prints the text found with its box, and saves a copy to
tests/output/screenReaderTests/ with a red box drawn around each piece of text.
At the end it prints a timing summary.
"""
import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "src" / "macroapp"))

from utils.screenReader import ScreenReader  # noqa: E402

IMAGES_DIR = TESTS_DIR / "assets" / "screenReaderTests"
OUTPUT_DIR = TESTS_DIR / "output" / "screenReaderTests"
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}

RED = (0, 0, 255)


def load_image(path):
    # cv2.imread fails on paths with non-English characters on Windows; this doesn't
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def save_image(path, image):
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imencode(path.suffix, image)[1].tofile(str(path))


def timed(func, *args):
    """Run func and return (result, seconds taken)."""
    start = time.perf_counter()
    result = func(*args)
    return result, time.perf_counter() - start


def check_image(reader, path, runs):
    """Read one image `runs` times, print what was found, return its timings."""
    image = load_image(path)
    if image is None:
        print(f"\n{path.name}: could not open, skipped")
        return None

    times = []
    for _ in range(runs):
        found, seconds = timed(reader.read_image, image)
        times.append(seconds)

    h, w = image.shape[:2]
    print(f"\n{path.name} ({w}x{h}): {len(found)} found in {ms(sum(times) / runs)}")

    drawn = image.copy()
    for area in found:
        x, y, bw, bh = area.x, area.y, area.w, area.h
        print(f"  {area.content!r:<25} box {(x, y, bw, bh)}")

        cv2.rectangle(drawn, (x, y), (x + bw, y + bh), RED, 1)
        cv2.putText(drawn, area.content, (x, max(y - 4, 12)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, RED, 1, cv2.LINE_AA)

    out_path = OUTPUT_DIR / f"{path.stem}_seen.png"
    save_image(out_path, drawn)
    print(f"  saved {out_path.relative_to(TESTS_DIR.parent)}")

    return {"name": path.name, "size": f"{w}x{h}", "found": len(found), "times": times}


def ms(seconds):
    return f"{seconds * 1000:,.0f} ms"


def print_summary(results, load_seconds, runs):
    print(f"\n=== Benchmark ({runs} run{'s' if runs > 1 else ''} per image) ===")
    print(f"Model load: {ms(load_seconds)}\n")

    name_width = max(len(r["name"]) for r in results)
    print(f"{'image':<{name_width}}  {'size':>9}  {'found':>5}  {'average':>9}  {'fastest':>9}  {'slowest':>9}")
    for r in results:
        t = r["times"]
        print(f"{r['name']:<{name_width}}  {r['size']:>9}  {r['found']:>5}  "
              f"{ms(sum(t) / len(t)):>9}  {ms(min(t)):>9}  {ms(max(t)):>9}")

    all_times = [t for r in results for t in r["times"]]
    print(f"\nAverage per read: {ms(sum(all_times) / len(all_times))}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("images", nargs="*", type=Path,
                        help="images to check (default: everything in the test folder)")
    parser.add_argument("--runs", type=int, default=1,
                        help="how many times to read each image (default: 1)")
    args = parser.parse_args()

    paths = args.images or sorted(p for p in IMAGES_DIR.iterdir()
                                  if p.suffix.lower() in IMAGE_TYPES)
    if not paths:
        print(f"No images found. Put screenshots in {IMAGES_DIR}")
        return

    print("Loading OCR model...")
    reader, load_seconds = timed(ScreenReader)

    runs = max(args.runs, 1)
    results = [r for r in (check_image(reader, p, runs) for p in paths) if r]
    if results:
        print_summary(results, load_seconds, runs)


if __name__ == "__main__":
    main()
