"""Large standalone wireframes for the README: docs/img/wireframes/NN-name.png.

Reuses the six schematic screens of the idea deck (panels.html, #p6) and adds four more, rendered one per image
with headless Edge at a large zoom. usage: python submission/deck/idea/build_wireframes.py
"""
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT / "docs" / "img" / "wireframes"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
ZOOM = 2.4

src = (HERE / "panels.html").read_text(encoding="utf-8")
p6 = src[src.index('<section class="pg" id="p6">'):]
p6 = p6[:p6.index("</section>")]
blocks = re.split(r"<!-- ([A-Za-z /]+) -->", p6)[1:]
cells = {name.strip(): body for name, body in zip(blocks[0::2], blocks[1::2])}

EXTRA = {
"Families": '''<div class="abs cell"><div class="wf" style="height:300px"><div class="bar-top"><i></i><i></i><i></i><span>Variant families</span></div>
  <div class="side"><i></i><i></i><i></i><i></i><i class="on"></i><i></i><i></i><i></i></div>
  <div class="main">
    <div class="wb" style="left:0;top:0;width:38%;bottom:0"><div class="wl">Families (62)</div>
      <div style="font-size:7.5px;line-height:1.8"><span class="tk"></span>add discount codes &middot; 7<br><span class="tk"></span>paginate &middot; 4<br><span class="tk"></span>loyalty tiers &middot; 3<br><span class="tk"></span>parse ISBN &middot; 3<br><span class="tk p"></span>overdue fines &middot; 2</div><div class="ln"></div><div class="ln" style="width:70%"></div></div>
    <div class="wb" style="left:41%;top:0;right:0;height:176px"><div class="wl">Family tree</div>
      <svg width="100%" height="150" viewBox="0 0 160 150"><g stroke="#3be8ff" stroke-opacity=".6" fill="none"><path d="M80 22 L30 80 M80 22 L80 80 M80 22 L130 80 M130 80 L115 128 M130 80 L148 128"/></g>
      <g font-size="6.5" font-family="Barlow Condensed" fill="#04070c" font-weight="700"><rect x="60" y="12" width="40" height="16" rx="3" fill="#f5b83d"/><text x="68" y="23">PARENT</text>
      <rect x="10" y="74" width="42" height="14" rx="3" fill="#3be8ff"/><text x="14" y="84">SURFACE</text><rect x="58" y="74" width="46" height="14" rx="3" fill="#3be8ff"/><text x="61" y="84">STRUCTURAL</text>
      <rect x="108" y="74" width="44" height="14" rx="3" fill="#46f2a0"/><text x="112" y="84">SEMANTIC</text><rect x="100" y="122" width="30" height="12" rx="3" fill="#1f3b56"/><rect x="134" y="122" width="26" height="12" rx="3" fill="#1f3b56"/></g></svg></div>
    <div class="wb" style="left:41%;top:182px;right:0;bottom:0"><div class="wl">Distance from parent</div>
      <div style="font-size:7.2px;line-height:1.1">surface <div class="ln c" style="width:25%"></div>structural <div class="ln c" style="width:45%"></div>semantic 0.331 <div class="ln g" style="width:70%"></div></div></div>
  </div>
  <div class="ann" style="left:36px;top:21px">1</div><div class="ann" style="left:150px;top:21px">2</div><div class="ann" style="left:150px;top:203px">3</div>
</div><div class="wcap"><b>Variant families.</b> (1) every base task and how many proven variants it grew, (2) the family tree by tier: surface, structural, semantic, (3) how far each tier moves from its parent, so the tasks are genuinely different.</div></div>''',
"Calibration": '''<div class="abs cell"><div class="wf" style="height:300px"><div class="bar-top"><i></i><i></i><i></i><span>Calibration</span></div>
  <div class="side"><i></i><i></i><i></i><i></i><i></i><i></i><i class="on"></i><i></i></div>
  <div class="main">
    <div class="wb" style="left:0;top:0;width:23.5%;height:60px"><div class="wl">reference</div><div class="wn">100%</div><div class="ln g"></div></div>
    <div class="wb" style="left:25.5%;top:0;width:23.5%;height:60px"><div class="wl">qwen2.5 7b</div><div class="wn gd">75%</div><div class="ln o" style="width:75%"></div></div>
    <div class="wb" style="left:51%;top:0;width:23.5%;height:60px"><div class="wl">heuristic</div><div class="wn">0%</div><div class="ln"></div></div>
    <div class="wb" style="left:76.5%;top:0;width:23.5%;height:60px"><div class="wl">null</div><div class="wn">0%</div><div class="ln"></div></div>
    <div class="wb" style="left:0;top:66px;width:58%;bottom:0"><div class="wl">IRT: difficulty vs ability</div>
      <svg width="100%" height="160" viewBox="0 0 160 160"><line x1="8" y1="90" x2="152" y2="90" stroke="#1f3b56"/><g fill="#f5b83d"><circle cx="40" cy="104" r="2.5"/><circle cx="52" cy="110" r="2.5"/><circle cx="70" cy="104" r="2.5"/><circle cx="88" cy="116" r="2.5"/><circle cx="104" cy="104" r="2.5"/><circle cx="126" cy="110" r="2.5"/></g><g fill="#3be8ff"><circle cx="34" cy="70" r="4"/><circle cx="112" cy="70" r="4"/><circle cx="140" cy="70" r="4"/></g><g stroke="#3be8ff" stroke-dasharray="2 2"><line x1="34" y1="74" x2="34" y2="90"/><line x1="112" y1="74" x2="112" y2="90"/><line x1="140" y1="74" x2="140" y2="90"/></g></svg></div>
    <div class="wb" style="left:61%;top:66px;right:0;bottom:0"><div class="wl">Memorisation probe</div>
      <div style="font-size:7.5px;line-height:1.6">original vs renamed<div class="ln o" style="width:75%"></div><div class="ln o" style="width:75%"></div>8 / 8 pairs identical</div><div class="wl" style="margin-top:8px">Pass rate by kind</div><div style="font-size:7.2px">bug fix <div class="ln g"></div>feature <div class="ln o" style="width:50%"></div></div></div>
  </div>
  <div class="ann" style="left:36px;top:21px">1</div><div class="ann" style="left:36px;top:89px">2</div><div class="ann" style="left:196px;top:89px">3</div>
</div><div class="wcap"><b>Calibration.</b> (1) the solver ladder: controls plus a real local model, (2) a Rasch (IRT) map that puts tasks and solvers on one difficulty scale, (3) a memorisation probe that compares original and renamed tasks.</div></div>''',
"Evidence": '''<div class="abs cell"><div class="wf" style="height:300px"><div class="bar-top"><i></i><i></i><i></i><span>Evidence</span></div>
  <div class="side"><i></i><i class="on"></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
  <div class="main">
    <div class="wb" style="left:0;top:0;width:32%;bottom:70px"><div class="wl">Different</div><div class="wn" style="font-size:12px">0.968</div><div style="font-size:7px;color:#8fa8ba">lexical diversity</div><div class="ln c"></div><div class="wn" style="font-size:12px">2.1%</div><div style="font-size:7px;color:#8fa8ba">near-duplicates</div><div class="ln c" style="width:20%"></div></div>
    <div class="wb" style="left:34%;top:0;width:32%;bottom:70px"><div class="wl">Reliable</div><div class="wn" style="font-size:12px">243/243</div><div style="font-size:7px;color:#8fa8ba">certificates hold</div><div class="ln g"></div><div class="wn" style="font-size:12px">0 / 243</div><div style="font-size:7px;color:#8fa8ba">null solver passes</div><div class="ln g"></div></div>
    <div class="wb" style="left:68%;top:0;right:0;bottom:70px"><div class="wl">Repeatable</div><div class="wn" style="font-size:12px">same SHA</div><div style="font-size:7px;color:#8fa8ba">seed 7, two runs</div><div class="mono" style="font-size:7px;color:#bff6ff;margin-top:4px">159474b0&hellip;</div><div class="ln g"></div></div>
    <div class="wb" style="left:0;bottom:0;right:0;height:64px"><div class="wl">Re-check certificates now</div><div class="ln o" style="width:60%"></div><div class="ln" style="width:85%"></div><div style="position:absolute;right:6px;top:6px;border:1px solid var(--gold);color:var(--gold);font-size:7.5px;padding:2px 6px">VERIFY</div></div>
  </div>
  <div class="ann" style="left:36px;top:21px">1</div><div class="ann" style="left:118px;top:21px">2</div><div class="ann" style="left:200px;top:21px">3</div>
</div><div class="wcap"><b>Evidence.</b> The track's three asks, measured on every run: (1) <b>different</b>: diversity and near-duplicate rate, (2) <b>reliable</b>: certificates and controls, (3) <b>repeatable</b>: the same seed gives the same dataset hash.</div></div>''',
"Review": '''<div class="abs cell"><div class="wf" style="height:300px"><div class="bar-top"><i></i><i></i><i></i><span>Review queue</span></div>
  <div class="side"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i class="on"></i></div>
  <div class="main">
    <div class="wb" style="left:0;top:0;width:52%;bottom:0"><div class="wl">Riskiest first</div>
      <div style="font-size:7.5px;line-height:1.9"><span class="tk x"></span>low mutation score<br><span class="tk p"></span>weak AC coverage<br><span class="tk p"></span>near-duplicate<br><span class="tk"></span>loyalty tiers<br><span class="tk"></span>paginate<br><span class="tk"></span>parse ISBN</div><div class="ln"></div><div class="ln" style="width:60%"></div></div>
    <div class="wb" style="left:55%;top:0;right:0;height:150px"><div class="wl">Why it is here</div><div class="ln o"></div><div class="ln o" style="width:70%"></div><div class="ln" style="width:85%"></div><div class="ln" style="width:50%"></div></div>
    <div class="wb" style="left:55%;top:156px;right:0;bottom:0"><div class="wl">Decision</div>
      <div style="display:flex;gap:4px;margin-top:6px;font-size:7px;font-weight:700"><span style="border:1px solid #46f2a0;color:#46f2a0;padding:2px 4px">ACCEPT</span><span style="border:1px solid #f5b83d;color:#f5b83d;padding:2px 4px">FIX</span><span style="border:1px solid #e8373f;color:#e8373f;padding:2px 4px">REJECT</span></div><div class="ln" style="margin-top:8px"></div><div style="font-size:7px;color:#8fa8ba">saved to the run</div></div>
  </div>
  <div class="ann" style="left:36px;top:21px">1</div><div class="ann" style="left:186px;top:21px">2</div><div class="ann" style="left:186px;top:177px">3</div>
</div><div class="wcap"><b>Review queue.</b> (1) tasks ranked by risk so experts look only where the evidence is weak, (2) the reason each task is flagged, (3) accept, needs-fix or reject, saved with the run (<code>j</code> / <code>k</code> to move).</div></div>''',
}

ORDER = [("Overview", "01-overview"), ("Live forge", "02-live-forge"), ("Task detail", "03-task-detail"),
         ("Task studio", "04-task-studio"), ("Families", "05-families"), ("Calibration", "06-calibration"),
         ("Evidence", "07-evidence"), ("Dataset builder", "08-dataset-builder"), ("Copilot", "09-copilot"),
         ("Review", "10-review")]
alias = {k.lower(): k for k in cells}

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="stylesheet" href="panels.css"><style>
html,body{{margin:0;background:#04070c}} body{{padding:28px}}
.cell{{position:relative!important;left:auto!important;top:auto!important;width:auto!important;height:auto!important;overflow:visible!important}}
.wf{{zoom:{z};width:306px!important;transform:none!important}}
.wcap{{position:static!important;width:{w}px!important;font-size:21px!important;line-height:1.45!important;color:#9fb6c7!important;margin-top:18px!important}}
.wcap b{{color:#fff!important}} .wcap code{{color:#3be8ff}}
</style></head><body>{cell}</body></html>"""

OUT.mkdir(parents=True, exist_ok=True)
for name, fname in ORDER:
    key = alias.get(name.lower()) or next((k for k in cells if name.lower().split()[0] in k.lower()), None)
    html = EXTRA.get(name) or (cells[key] if key else None)
    if html is None:
        raise SystemExit(f"no wireframe block for {name}: have {list(cells)}")
    tmp = HERE / f"_wf_{fname}.html"
    tmp.write_text(PAGE.format(z=ZOOM, w=int(306 * ZOOM), cell=html), encoding="utf-8")
    png = OUT / f"{fname}.png"
    subprocess.run([EDGE, "--headless=new", "--hide-scrollbars", "--force-device-scale-factor=1",
                    f"--user-data-dir={HERE / '_edge_profile'}", f"--window-size={int(306 * ZOOM) + 56},{int(300 * ZOOM) + 220}",
                    f"--screenshot={png}", tmp.as_uri()], check=True, capture_output=True)
    tmp.unlink()
    print(png.name, "<-", key or name)
