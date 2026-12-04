"""Build submission/ForgeBench_Pitch.pptx from submission/PITCH_DECK.md.

Usage (from the project root):
    python -m pip install --user python-pptx
    python submission/build_pptx.py [--deck submission/PITCH_DECK.md] [--out submission/ForgeBench_Pitch.pptx]

PITCH_DECK.md is the single source of truth. Slide grammar:
    ## Slide N: Title
    **Subtitle:** text                          (optional)
    **Pipeline:** A -> B -> C                   (optional, drawn as connected boxes)
    **Stats:** value = label | value = label    (optional, big-number tiles)
    **Image:** path/relative/to/project.png     (optional, right-hand screenshot; bullets go left)
    - bullet                                    (optional; "  - " for a sub-bullet)
    | a | b |  Markdown table                   (optional; first row is the header)
    **Speaker notes:** text                     (rest of the slide block becomes notes)

Inline **bold** (ember) and `code` (teal) are rendered. 16:9, dark theme matching the
dashboard (near-black, ember #ff7a3d, teal #4fe3c1). Body text is never below 18 pt.
"""
from __future__ import annotations

import argparse
import math
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt
except ImportError:  # pragma: no cover
    sys.exit("python-pptx is not installed: python -m pip install --user python-pptx")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# ------------------------------------------------------------------ theme (matches the dashboard)
BG = RGBColor(0x0B, 0x0B, 0x0E)
PANEL = RGBColor(0x16, 0x16, 0x1B)
PANEL_ALT = RGBColor(0x1D, 0x1D, 0x24)
LINE = RGBColor(0x2C, 0x2C, 0x36)
TEXT = RGBColor(0xF2, 0xF2, 0xF5)
MUTED = RGBColor(0x9A, 0x9A, 0xA8)
EMBER = RGBColor(0xFF, 0x7A, 0x3D)
TEAL = RGBColor(0x4F, 0xE3, 0xC1)
FONT = "Segoe UI"
MONO = "Consolas"

W, H = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.7)
EMU_IN = 914400
BODY_MIN = 18


# ------------------------------------------------------------------ parsing
@dataclass
class Bullet:
    text: str
    level: int = 0


@dataclass
class Slide:
    number: int
    title: str
    subtitle: str = ""
    pipeline: List[str] = field(default_factory=list)
    stats: List[Tuple[str, str]] = field(default_factory=list)
    image: str = ""
    bullets: List[Bullet] = field(default_factory=list)
    table: List[List[str]] = field(default_factory=list)
    notes: str = ""


SLIDE_RE = re.compile(r"^##\s+Slide\s+(\d+)\s*[:\-—]\s*(.+?)\s*$")


def parse_deck(md: str) -> List[Slide]:
    slides: List[Slide] = []
    cur: Optional[Slide] = None
    in_notes = False
    notes: List[str] = []
    for raw in md.splitlines():
        line = raw.rstrip()
        m = SLIDE_RE.match(line)
        if m:
            if cur:
                cur.notes = " ".join(n for n in notes if n).strip()
                slides.append(cur)
            cur = Slide(number=int(m.group(1)), title=m.group(2))
            in_notes, notes = False, []
            continue
        if cur is None:
            continue
        stripped = line.strip()
        if stripped.startswith("**Speaker notes:**"):
            in_notes = True
            notes.append(stripped[len("**Speaker notes:**"):].strip())
            continue
        if in_notes:
            if stripped != "---":
                notes.append(stripped)
            continue
        if stripped.startswith("**Subtitle:**"):
            cur.subtitle = stripped[len("**Subtitle:**"):].strip()
        elif stripped.startswith("**Pipeline:**"):
            body = stripped[len("**Pipeline:**"):].strip()
            cur.pipeline = [p.strip() for p in body.split("->") if p.strip()]
        elif stripped.startswith("**Stats:**"):
            body = stripped[len("**Stats:**"):].strip()
            for item in body.split("|"):
                if "=" in item:
                    v, lab = item.split("=", 1)
                    cur.stats.append((v.strip(), lab.strip()))
        elif stripped.startswith("**Image:**"):
            cur.image = stripped[len("**Image:**"):].strip()
        elif re.match(r"^\s*[-*]\s+", line):
            indent = len(line) - len(line.lstrip(" "))
            cur.bullets.append(Bullet(re.sub(r"^\s*[-*]\s+", "", line), level=1 if indent >= 2 else 0))
        elif stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue  # separator row
            cur.table.append(cells)
    if cur:
        cur.notes = " ".join(n for n in notes if n).strip()
        slides.append(cur)
    return slides


INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")


def runs_of(text: str) -> List[Tuple[str, str]]:
    """Split inline markdown into (style, text) with style in plain|bold|code."""
    out: List[Tuple[str, str]] = []
    for part in INLINE_RE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            out.append(("bold", part[2:-2]))
        elif part.startswith("`") and part.endswith("`"):
            out.append(("code", part[1:-1]))
        else:
            out.append(("plain", part))
    return out


def plain(text: str) -> str:
    return "".join(t for _, t in runs_of(text))


def png_size(path: Path) -> Tuple[int, int]:
    with open(path, "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG: {path}")
    return struct.unpack(">II", head[16:24])


def est_lines(text: str, width_emu: int, size: int) -> int:
    """Rough line count for wrapped text (average glyph ~0.5 em)."""
    cpl = max(8, int((width_emu / EMU_IN) * 72 / (size * 0.52)))
    return max(1, math.ceil(len(plain(text)) / cpl))


# ------------------------------------------------------------------ drawing helpers
def set_bg(slide) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = BG


def add_rect(slide, x, y, w, h, color, shape=MSO_SHAPE.RECTANGLE, line=None):
    shp = slide.shapes.add_shape(shape, x, y, w, h)
    shp.fill.solid()
    shp.fill.fore_color.rgb = color
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(1)
    shp.shadow.inherit = False
    return shp


def write_runs(paragraph, text: str, size: int, color=TEXT, bold=False) -> None:
    for style, chunk in runs_of(text):
        r = paragraph.add_run()
        r.text = chunk
        f = r.font
        f.size = Pt(size)
        f.name = MONO if style == "code" else FONT
        f.bold = bold or style == "bold"
        if style == "code":
            f.color.rgb = TEAL
        elif style == "bold" and not bold:
            f.color.rgb = EMBER
        else:
            f.color.rgb = color


def add_textbox(slide, x, y, w, h, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    return tf


def chrome(slide, s: Slide, total: int) -> None:
    """Title, accent rule and footer shared by content slides."""
    set_bg(slide)
    add_rect(slide, 0, 0, W, Inches(0.06), EMBER)
    tf = add_textbox(slide, MARGIN, Inches(0.35), W - 2 * MARGIN, Inches(0.95), MSO_ANCHOR.MIDDLE)
    write_runs(tf.paragraphs[0], s.title, 32, TEXT, bold=True)
    add_rect(slide, MARGIN, Inches(1.32), Inches(0.9), Inches(0.06), EMBER)
    add_rect(slide, MARGIN + Inches(0.95), Inches(1.32), Inches(0.35), Inches(0.06), TEAL)
    ft = add_textbox(slide, MARGIN, H - Inches(0.5), Inches(9), Inches(0.35))
    write_runs(ft.paragraphs[0], "ForgeBench  ·  proof-carrying coding tasks  ·  Innodata AI Hackathon 2026, Track 01", 12, MUTED)
    nt = add_textbox(slide, W - MARGIN - Inches(1.5), H - Inches(0.5), Inches(1.5), Inches(0.35))
    nt.paragraphs[0].alignment = PP_ALIGN.RIGHT
    write_runs(nt.paragraphs[0], f"{s.number} / {total}", 12, MUTED)


def draw_image(slide, rel: str, x, y, bw, bh) -> None:
    path = (ROOT / rel).resolve()
    if not path.exists():
        sys.exit(f"image not found: {path}")
    iw, ih = png_size(path)
    ar = ih / iw
    w = bw
    h_full = int(bw * ar)
    if h_full <= bh:
        pic = slide.shapes.add_picture(str(path), x, y, w, h_full)
    else:  # keep the top of tall screenshots, crop the rest
        pic = slide.shapes.add_picture(str(path), x, y, w, bh)
        pic.crop_bottom = 1 - bh / h_full
    pic.line.color.rgb = LINE
    pic.line.width = Pt(1)


def draw_stats(slide, stats: List[Tuple[str, str]], x, top, width) -> int:
    n = len(stats)
    gap = Inches(0.25)
    tw = int((width - gap * (n - 1)) / n)
    label_size = BODY_MIN
    lines = max(est_lines(lab, tw - Inches(0.3), label_size) for _, lab in stats)
    th = Inches(0.95) + Inches(0.33) * lines
    for i, (val, lab) in enumerate(stats):
        tx = x + i * (tw + gap)
        add_rect(slide, tx, top, tw, th, PANEL, MSO_SHAPE.RECTANGLE, line=LINE)
        add_rect(slide, tx, top, tw, Inches(0.06), EMBER if i % 2 == 0 else TEAL)
        vt = add_textbox(slide, tx + Inches(0.15), top + Inches(0.15), tw - Inches(0.3), Inches(0.7))
        vt.word_wrap = False
        write_runs(vt.paragraphs[0], val, 36 if len(val) <= 7 else 28, EMBER if i % 2 == 0 else TEAL, bold=True)
        lt = add_textbox(slide, tx + Inches(0.15), top + Inches(0.85), tw - Inches(0.3), th - Inches(0.9))
        write_runs(lt.paragraphs[0], lab, label_size, MUTED)
    return top + th


def draw_pipeline(slide, steps: List[str], top) -> int:
    n = len(steps)
    gap = Inches(0.2)
    avail = W - 2 * MARGIN
    bw = int((avail - gap * (n - 1)) / n)
    bh = Inches(0.95)
    for i, step in enumerate(steps):
        x = MARGIN + i * (bw + gap)
        first = i == 0
        box = add_rect(slide, x, top, bw, bh, EMBER if first else PANEL_ALT, MSO_SHAPE.ROUNDED_RECTANGLE,
                       line=None if first else (TEAL if "gate" in step.lower() or "valid" in step.lower() else LINE))
        tf = box.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.margin_left = tf.margin_right = Inches(0.03)
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        write_runs(p, step, 15 if n > 6 else 18, BG if first else TEXT, bold=True)
        if i < n - 1:
            cx = x + bw
            conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, cx, top + bh // 2, cx + gap, top + bh // 2)
            conn.line.color.rgb = EMBER
            conn.line.width = Pt(2)
    return top + bh


def draw_table(slide, rows: List[List[str]], x, top, width, max_h) -> int:
    ncols = max(len(r) for r in rows)
    rows = [r + [""] * (ncols - len(r)) for r in rows]
    nrows = len(rows)
    # column widths proportional to content length, bounded
    lens = [max(len(plain(r[c])) for r in rows) for c in range(ncols)]
    tot = sum(lens) or 1
    fr = [min(0.6, max(0.14, l / tot)) for l in lens]
    s = sum(fr)
    widths = [int(width * f / s) for f in fr]
    widths[-1] = width - sum(widths[:-1])
    size = BODY_MIN
    for size in (20, 19, 18, 17, 16):
        heights = [max(est_lines(r[c], widths[c] - Inches(0.24), size) for c in range(ncols)) * size * 1.3 / 72 + 0.16
                   for r in rows]
        if sum(heights) * EMU_IN <= max_h or size == 16:
            break
    gt = slide.shapes.add_table(nrows, ncols, x, top, width, int(sum(heights) * EMU_IN))
    tbl = gt.table
    for c, w in enumerate(widths):
        tbl.columns[c].width = w
    for ri, row in enumerate(rows):
        tbl.rows[ri].height = int(heights[ri] * EMU_IN)
        for ci, cell_text in enumerate(row):
            cell = tbl.cell(ri, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = EMBER if ri == 0 else (PANEL if ri % 2 else PANEL_ALT)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(0.12)
            p = cell.text_frame.paragraphs[0]
            cell.text_frame.word_wrap = True
            if ri == 0:
                write_runs(p, cell_text, size, BG, bold=True)
            else:
                write_runs(p, cell_text, size, TEXT if ci else TEAL, bold=False)
    return top + int(sum(heights) * EMU_IN)


def draw_bullets(slide, bullets: List[Bullet], x, top, width, bottom) -> None:
    room = (bottom - top) / EMU_IN
    size = 24
    while size > BODY_MIN:
        need = sum(est_lines(b.text, width - Inches(0.4), size) * size * 1.25 / 72 + 10 / 72 for b in bullets)
        if need <= room:
            break
        size -= 1
    tf = add_textbox(slide, x, top, width, bottom - top)
    for i, b in enumerate(bullets):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(10)
        p.level = b.level
        r = p.add_run()
        r.text = ("    " if b.level else "") + ("■  " if b.level == 0 else "–  ")
        r.font.size = Pt(size - 8 if b.level == 0 else size)
        r.font.name = FONT
        r.font.color.rgb = EMBER
        write_runs(p, b.text, size, TEXT)


# ------------------------------------------------------------------ slide builders
def title_slide(prs, s: Slide) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_bg(slide)
    add_rect(slide, 0, 0, W, Inches(0.08), EMBER)
    text_w = Inches(6.0) if s.image else W - 2 * MARGIN
    if s.image:
        draw_image(slide, s.image, W - MARGIN - Inches(5.6), Inches(0.9), Inches(5.6), Inches(5.7))
    mark = add_rect(slide, MARGIN, Inches(1.3), Inches(0.8), Inches(0.8), EMBER, MSO_SHAPE.ROUNDED_RECTANGLE)
    mtf = mark.text_frame
    mtf.vertical_anchor = MSO_ANCHOR.MIDDLE
    mp = mtf.paragraphs[0]
    mp.alignment = PP_ALIGN.CENTER
    write_runs(mp, "F", 36, BG, bold=True)
    tf = add_textbox(slide, MARGIN, Inches(2.35), text_w, Inches(1.3))
    write_runs(tf.paragraphs[0], s.title, 60, TEXT, bold=True)
    if s.subtitle:
        st = add_textbox(slide, MARGIN, Inches(3.7), text_w, Inches(1.4))
        write_runs(st.paragraphs[0], s.subtitle, 24, TEAL)
    if s.bullets:
        bt = add_textbox(slide, MARGIN, Inches(5.2), text_w, Inches(1.6))
        for i, b in enumerate(s.bullets):
            p = bt.paragraphs[0] if i == 0 else bt.add_paragraph()
            p.space_after = Pt(6)
            write_runs(p, b.text, BODY_MIN, MUTED)
    slide.notes_slide.notes_text_frame.text = s.notes


def content_slide(prs, s: Slide, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    chrome(slide, s, total)
    top = Inches(1.7)
    bottom = H - Inches(0.65)
    left, width = MARGIN, W - 2 * MARGIN
    if s.image:
        img_w = Inches(6.5)
        draw_image(slide, s.image, W - MARGIN - img_w, top, img_w, bottom - top)
        width = width - img_w - Inches(0.4)
    if s.subtitle:
        st = add_textbox(slide, left, top, width, Inches(0.6))
        write_runs(st.paragraphs[0], s.subtitle, 20, TEAL)
        top += Inches(0.7)
    if s.stats:
        top = draw_stats(slide, s.stats, left, top, width) + Inches(0.3)
    if s.pipeline:
        top = draw_pipeline(slide, s.pipeline, top) + Inches(0.4)
    if s.table:
        reserve = Inches(0.6) * len(s.bullets)
        top = draw_table(slide, s.table, left, top, width, (bottom - top) - reserve) + Inches(0.3)
    if s.bullets:
        draw_bullets(slide, s.bullets, left, top, width, bottom)
    slide.notes_slide.notes_text_frame.text = s.notes


def build(deck: Path, out: Path) -> int:
    slides = parse_deck(deck.read_text(encoding="utf-8"))
    if not slides:
        sys.exit(f"no slides found in {deck}")
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    total = len(slides)
    for s in slides:
        if s.number == 1:
            title_slide(prs, s)
        else:
            content_slide(prs, s, total)
    prs.core_properties.title = "ForgeBench: a proof-carrying coding task factory"
    prs.core_properties.author = "ForgeBench contributors"
    prs.core_properties.last_modified_by = "ForgeBench contributors"
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return total


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--deck", default=str(HERE / "PITCH_DECK.md"))
    ap.add_argument("--out", default=str(HERE / "ForgeBench_Pitch.pptx"))
    a = ap.parse_args(argv)
    n = build(Path(a.deck), Path(a.out))
    print(f"wrote {a.out} ({n} slides)")


if __name__ == "__main__":
    main()
