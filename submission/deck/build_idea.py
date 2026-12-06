"""Build the official-template idea submission deck.

One command, from the project root:

    C:\\Python314\\python.exe submission/deck/build_idea.py

Steps
  1. Inline lucide icons into submission/deck/idea/panels.html (cached in idea/icons.json).
  2. Render every body panel (950 x 440 CSS px) to PNG at 3x with headless Edge -> idea/png/<id>.png.
  3. Open the official template "Innodata _ IDEA SUBMISSION.pptx" with python-pptx, keep every background
     picture / header / footer, set the headings, drop the panels into the white body area, add continuation
     nothing else, and save submission/ForgeBench_Idea_Submission.pptx.
  4. Export the PDF (submission/ForgeBench_Idea_Submission.pdf) and one PNG per slide (idea/preview/) through
     PowerPoint COM. Skip with --no-export.

Slide 1 carries the team name and team leader given by the owner for this file. Exactly 11 slides (template order).
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DECK = Path(__file__).resolve().parent
ROOT = DECK.parent.parent
IDEA = DECK / "idea"
TEMPLATE = ROOT / "Innodata _ IDEA SUBMISSION.pptx"
OUT_PPTX = ROOT / "submission" / "ForgeBench_Idea_Submission.pptx"
OUT_PDF = ROOT / "submission" / "ForgeBench_Idea_Submission.pdf"
LUCIDE = ROOT / "dashboard" / "web" / "node_modules" / "lucide-react" / "dist" / "esm" / "icons"
EMU = 914400

sys.path.insert(0, str(DECK))
from build import find_browser  # noqa: E402  (same folder)

# slide number in the template -> (heading text, panel id). None = leave the slide alone.
PLAN = {
    2: ("Brief about the Idea", "p2"),
    3: ("Opportunity: how is it different, how will it solve the problem, USP", "p3"),
    4: ("List of features offered by the solution (with visual representation)", "p4"),
    5: ("Process flow diagram and use-case diagram", "p5"),
    6: ("Wireframes / mock diagrams of the proposed solution", "p6"),
    7: ("Architecture diagram of the proposed solution", "p7"),
    8: ("Technologies to be used in the solution", "p8"),
    9: ("Estimated implementation cost", "p9"),
    10: ("Add as per the requirements of the hackathon: evidence, results, how to run", "p10"),
}
CONTD: dict = {}  # owner: exactly 11 slides, no continuation slides
TEAM_NAME = "ProofForge"
TEAM_LEADER = "Nitya Prakash Pandey"
PROBLEM = "Track 01 \u2014 Coding Task Factory: ForgeBench, a proof-carrying coding task factory"
NOTES = {
    1: "ForgeBench: a proof-carrying coding task factory for Innodata AI Hackathon 2026, Track 01.",
    2: "The problem, the idea (proof-carrying tasks), the discount-codes example as our floor, and the headline numbers.",
    3: "How it differs (capability matrix), how it solves the problem (failure-to-mechanism table), and the USP.",
    4: "Twelve features with their measured numbers, plus export mix, generator mix and variant distances.",
    5: "Process flow with the proof-gate decisions, a use-case diagram with four actors, and the ten gate checks.",
    6: "Six wireframes of the redesigned FORGE OS dashboard: overview, task proof, live forge, task studio, dataset builder, JARVIS copilot.",
    7: "Architecture layers from inputs to UI, and the data model of one task package.",
    8: "Technology stack and the reasons for each choice.",
    9: "Measured run costs, stage time breakdown and published reference points.",
    10: "Official deliverables mapped to evidence, how to run, repository.",
}


def icons(names: set[str]) -> dict[str, str]:
    cache = IDEA / "icons.json"
    data = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    missing = [n for n in names if n not in data]
    for n in missing:
        f = LUCIDE / f"{n}.mjs"
        if not f.exists():
            sys.exit(f"icon {n!r} not in cache and lucide-react not installed")
        src = f.read_text(encoding="utf-8")
        for _ in range(3):  # follow alias re-exports
            m = re.search(r"from '\./([\w-]+)\.mjs'", src)
            if "node:" in src or not m:
                break
            src = (LUCIDE / f"{m.group(1)}.mjs").read_text(encoding="utf-8")
        node = re.search(r"node:\s*(\[.*?\])\s*\};", src, re.S).group(1)
        els = re.findall(r'\[\s*"(\w+)",\s*\{(.*?)\}\s*\]', node, re.S)
        parts = []
        for tag, attrs in els:
            kv = re.findall(r'(\w+):\s*"([^"]*)"', attrs)
            parts.append("<" + tag + "".join(f' {k}="{v}"' for k, v in kv if k != "key") + "/>")
        data[n] = "".join(parts)
    if missing:
        cache.write_text(json.dumps(data, indent=0, sort_keys=True), encoding="utf-8")
    return data


def render_panels(browser: str) -> list[str]:
    html = (IDEA / "panels.html").read_text(encoding="utf-8")
    names = set(re.findall(r"\{\{icon:([\w-]+)\}\}", html))
    ic = icons(names)
    svg = ('<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
           'stroke-linecap="round" stroke-linejoin="round">{}</svg>')
    html = re.sub(r"\{\{icon:([\w-]+)\}\}", lambda m: svg.format(ic[m.group(1)]), html)
    html = html.replace("</body>", """<script>(function(){var o=new URLSearchParams(location.search).get('only');
if(o){document.body.classList.add('one');document.querySelectorAll('.pg').forEach(function(s){if(s.id!==o)s.style.display='none';});}})();</script></body>""")
    rendered = IDEA / "panels.rendered.html"
    rendered.write_text(html, encoding="utf-8")
    ids = re.findall(r'<section class="pg" id="(\w+)"', html)
    (IDEA / "png").mkdir(exist_ok=True)

    def shot(pid: str) -> None:
        out = IDEA / "png" / f"{pid}.png"
        out.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix="fbidea-") as prof:
            subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                            f"--user-data-dir={prof}", "--force-device-scale-factor=3", "--window-size=950,440",
                            "--virtual-time-budget=5000", f"--screenshot={out}", rendered.as_uri() + f"?only={pid}"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, check=False)
        if not out.exists():
            raise RuntimeError(f"render failed: {pid}")

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(shot, ids))
    return ids


def duplicate_after(prs, index: int):
    """Copy slide `index` (0-based) with its pictures and place the copy right after it."""
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    src = prs.slides[index]
    new = prs.slides.add_slide(src.slide_layout)
    for shp in list(new.shapes):
        shp._element.getparent().remove(shp._element)
    rid_map = {}
    for rid, rel in src.part.rels.items():
        if rel.reltype == RT.IMAGE:
            rid_map[rid] = new.part.relate_to(rel._target, rel.reltype)
    for shp in src.shapes:
        el = copy.deepcopy(shp._element)
        for blip in el.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
            key = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
            if blip.get(key) in rid_map:
                blip.set(key, rid_map[blip.get(key)])
        new.shapes._spTree.append(el)
    lst = prs.slides._sldIdLst
    ids = list(lst)
    moved = ids[-1]
    lst.remove(moved)
    lst.insert(index + 1, moved)
    return new


def set_heading(shape, text: str) -> None:
    from pptx.dml.color import RGBColor
    from pptx.util import Pt, Emu
    shape.left, shape.top, shape.width, shape.height = Emu(int(.30 * EMU)), Emu(int(.63 * EMU)), Emu(int(9.4 * EMU)), Emu(int(.40 * EMU))
    tf = shape.text_frame
    tf.word_wrap = True
    for p in list(tf.paragraphs)[1:]:
        p._p.getparent().remove(p._p)
    p = tf.paragraphs[0]
    for r in list(p.runs)[1:]:
        r._r.getparent().remove(r._r)
    run = p.runs[0] if p.runs else p.add_run()
    for br in p._p.findall("{http://schemas.openxmlformats.org/drawingml/2006/main}br"):
        p._p.remove(br)
    run.text = text
    run.font.size = Pt(16)
    run.font.bold = True
    run.font.color.rgb = RGBColor(0x0E, 0x1A, 0x28)
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf.auto_size = MSO_AUTO_SIZE.NONE
    p.line_spacing = 1.0
    p.space_before = Pt(0)
    p.space_after = Pt(0)


def build_pptx() -> None:
    from pptx import Presentation
    from pptx.util import Emu
    prs = Presentation(str(TEMPLATE))
    prs.core_properties.author = "ForgeBench contributors"
    prs.core_properties.last_modified_by = "ForgeBench contributors"
    prs.core_properties.title = "ForgeBench: proof-carrying coding task factory"

    # slide 1: values appended after the template labels (owner-provided, owner-approved for this file)
    from pptx.util import Pt
    values = {"Team Name": TEAM_NAME, "Team Leader Name": TEAM_LEADER, "Problem Statement": PROBLEM}
    for shp in prs.slides[0].shapes:
        if not shp.has_text_frame:
            continue
        label = shp.text_frame.text.strip().rstrip(":").strip()
        if label in values:
            p = shp.text_frame.paragraphs[0]
            p.runs[-1].text = label + " : " + values[label]
            shp.text_frame.word_wrap = True
            if label == "Problem Statement":
                for r in p.runs:
                    r.font.size = Pt(14)

    # body slides, highest index first so continuation inserts do not shift pending ones
    for num in sorted(PLAN, reverse=True):
        idx = num - 1
        if num in CONTD:
            duplicate_after(prs, idx)
        for target_idx, (heading, pid) in ((idx, PLAN[num]),) + (((idx + 1, CONTD[num]),) if num in CONTD else ()):
            s = prs.slides[target_idx]
            texts = [sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
            texts.sort(key=lambda sh: (sh.top, sh.left))
            set_heading(texts[0], heading)
            for extra in texts[1:]:
                extra._element.getparent().remove(extra._element)
            for pic in [sh for sh in s.shapes if sh.shape_type == 13 and sh.width < Emu(int(9 * EMU))]:
                pic._element.getparent().remove(pic._element)  # old body pictures from a re-run, if any
            s.shapes.add_picture(str(IDEA / "png" / f"{pid}.png"), Emu(int(.25 * EMU)), Emu(int(1.04 * EMU)),
                                 width=Emu(int(9.5 * EMU)), height=Emu(int(4.4 * EMU)))
    for i, s in enumerate(prs.slides, 1):
        if i in NOTES:
            s.notes_slide.notes_text_frame.text = NOTES[i]
    prs.save(str(OUT_PPTX))


def export(pptx: Path, pdf: Path, png_dir: Path) -> None:
    png_dir.mkdir(exist_ok=True)
    for f in png_dir.glob("*.png"):
        f.unlink()
    ps = f"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {{
  $pres = $app.Presentations.Open('{pptx}', $true, $false, $false)
  $pres.SaveAs('{pdf}', 32)
  $i = 1
  foreach ($s in $pres.Slides) {{ $s.Export(('{png_dir}\\slide-' + $i.ToString('00') + '.png'), 'PNG', 1600, 900); $i++ }}
  $pres.Close()
}} finally {{ $app.Quit() }}
"""
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, timeout=300)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-render", action="store_true", help="reuse idea/png/*.png")
    ap.add_argument("--no-export", action="store_true", help="skip PowerPoint COM PDF/PNG export")
    a = ap.parse_args()
    if not a.no_render:
        ids = render_panels(find_browser())
        print(f"rendered {len(ids)} panels -> {IDEA.relative_to(ROOT)}\\png")
    build_pptx()
    print(f"PPTX -> {OUT_PPTX.relative_to(ROOT)} ({OUT_PPTX.stat().st_size / 1e6:.1f} MB)")
    if not a.no_export:
        export(OUT_PPTX, OUT_PDF, IDEA / "preview")
        print(f"PDF  -> {OUT_PDF.relative_to(ROOT)} ({OUT_PDF.stat().st_size / 1e6:.1f} MB); previews in {IDEA.relative_to(ROOT)}\\preview")


if __name__ == "__main__":
    main()
