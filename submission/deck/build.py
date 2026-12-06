"""Build the ForgeBench pitch deck: PDF + one PNG per slide + PPTX with speaker notes.

One command, from the project root:

    C:\\Python314\\python.exe submission/deck/build.py

Inputs
    submission/deck/deck.html, deck.css, deck.js, fonts/   the slides (HTML, 1920x1080 each, local fonts only)
    dashboard/screenshots/*.png                              referenced by filename, so new captures are picked up
    submission/PITCH_DECK.md                                 slide text + speaker notes (notes go into the PPTX)

Outputs
    submission/deck/slides/slide-NN.png                      one 1920x1080 PNG per slide
    submission/ForgeBench_Pitch.pdf                          vector PDF printed by headless Microsoft Edge
    submission/ForgeBench_Pitch.pptx                         16:9, one full-bleed slide image per slide + notes

Needs Microsoft Edge (or Chrome; set FB_BROWSER=path) and python-pptx + Pillow.
Options: --no-pdf, --no-pptx, --only N (re-render one PNG), --jobs N (parallel screenshots, default 4).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DECK_DIR = Path(__file__).resolve().parent
ROOT = DECK_DIR.parent.parent
HTML = DECK_DIR / "deck.html"
SLIDES_DIR = DECK_DIR / "slides"
MD = ROOT / "submission" / "PITCH_DECK.md"
PDF = ROOT / "submission" / "ForgeBench_Pitch.pdf"
PPTX = ROOT / "submission" / "ForgeBench_Pitch.pptx"
W, H = 1920, 1080


def find_browser() -> str:
    env = os.environ.get("FB_BROWSER")
    if env and Path(env).exists():
        return env
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/usr/bin/microsoft-edge", "/usr/bin/google-chrome", "/usr/bin/chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    for name in ("msedge", "chrome", "chromium", "google-chrome"):
        p = shutil.which(name)
        if p:
            return p
    sys.exit("No Edge/Chrome found. Set FB_BROWSER to the browser executable.")


def count_slides() -> int:
    return len(re.findall(r'<section class="slide[ "]', HTML.read_text(encoding="utf-8")))


def file_url(query: str) -> str:
    return HTML.as_uri() + query


def run_browser(browser: str, args: list[str]) -> None:
    with tempfile.TemporaryDirectory(prefix="fbdeck-") as prof:
        cmd = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               "--no-default-browser-check", "--disable-extensions", "--allow-file-access-from-files",
               f"--user-data-dir={prof}", "--virtual-time-budget=6000", *args]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, check=False)


def shot(browser: str, n: int) -> Path:
    out = SLIDES_DIR / f"slide-{n:02d}.png"
    if out.exists():
        out.unlink()
    run_browser(browser, [f"--window-size={W},{H}", f"--screenshot={out}", file_url(f"?only={n}")])
    if not out.exists():
        raise RuntimeError(f"screenshot failed for slide {n}")
    return out


def print_pdf(browser: str, pngs: list[Path]) -> None:
    tmp = PDF.with_suffix(".tmp.pdf")
    if tmp.exists():
        tmp.unlink()
    run_browser(browser, ["--no-pdf-header-footer", "--print-to-pdf-no-header", f"--print-to-pdf={tmp}", file_url("?print=1")])
    ok = False
    if tmp.exists() and tmp.stat().st_size > 50_000:
        try:  # page count check when pypdf/pymupdf is around; skip silently otherwise
            import pymupdf  # type: ignore
            with pymupdf.open(tmp) as d:
                ok = d.page_count == len(pngs) and abs(d[0].rect.width / d[0].rect.height - W / H) < 0.01
                if not ok:
                    print(f"  ! PDF has {d.page_count} pages / {d[0].rect}; falling back to image PDF")
        except ImportError:
            ok = True
    if ok:
        tmp.replace(PDF)
        return
    if tmp.exists():
        tmp.unlink()
    from PIL import Image
    imgs = [Image.open(p).convert("RGB") for p in pngs]
    imgs[0].save(PDF, save_all=True, append_images=imgs[1:], resolution=144.0)


def parse_notes(n_slides: int) -> list[tuple[str, str]]:
    """(title, speaker notes) per slide from PITCH_DECK.md (## Slide N: Title ... **Speaker notes:** ...)."""
    text = MD.read_text(encoding="utf-8")
    blocks = re.split(r"^## Slide (\d+):\s*(.*)$", text, flags=re.M)
    out: dict[int, tuple[str, str]] = {}
    for i in range(1, len(blocks), 3):
        num, title, body = int(blocks[i]), blocks[i + 1].strip(), blocks[i + 2]
        m = re.search(r"\*\*Speaker notes:\*\*\s*(.*)", body, flags=re.S)
        notes = m.group(1).strip() if m else ""
        notes = re.split(r"^---\s*$", notes, flags=re.M)[0].strip()
        out[num] = (title, re.sub(r"[`*]", "", notes))
    if len(out) != n_slides:
        print(f"  ! PITCH_DECK.md has {len(out)} slides, deck.html has {n_slides}")
    return [out.get(i, (f"Slide {i}", "")) for i in range(1, n_slides + 1)]


def build_pptx(pngs: list[Path], notes: list[tuple[str, str]]) -> None:
    from pptx import Presentation
    from pptx.util import Emu

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)  # 13.333 x 7.5 in, 16:9
    blank = prs.slide_layouts[6]
    prs.core_properties.title = "ForgeBench: proof-carrying coding tasks"
    prs.core_properties.author = "ForgeBench contributors"
    prs.core_properties.last_modified_by = "ForgeBench contributors"
    prs.core_properties.subject = "Innodata AI Hackathon 2026, Track 01: Coding Task Factory"
    for png, (title, note) in zip(pngs, notes):
        s = prs.slides.add_slide(blank)
        pic = s.shapes.add_picture(str(png), 0, 0, width=prs.slide_width, height=prs.slide_height)
        pic.name = title[:60]
        s.notes_slide.notes_text_frame.text = note
    prs.save(PPTX)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", type=int, default=0, help="re-render one slide PNG only")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--no-pptx", action="store_true")
    a = ap.parse_args()

    browser = find_browser()
    n = count_slides()
    SLIDES_DIR.mkdir(exist_ok=True)
    print(f"deck: {n} slides, browser: {browser}")
    if a.only:
        print(f"  wrote {shot(browser, a.only)}")
        return
    for old in SLIDES_DIR.glob("slide-*.png"):
        old.unlink()
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        pngs = list(ex.map(lambda i: shot(browser, i), range(1, n + 1)))
    print(f"  {len(pngs)} PNGs -> {SLIDES_DIR.relative_to(ROOT)}")
    if not a.no_pdf:
        print_pdf(browser, pngs)
        print(f"  PDF  -> {PDF.relative_to(ROOT)} ({PDF.stat().st_size / 1e6:.1f} MB)")
    if not a.no_pptx:
        build_pptx(pngs, parse_notes(n))
        print(f"  PPTX -> {PPTX.relative_to(ROOT)} ({PPTX.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
