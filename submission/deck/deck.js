/* ForgeBench deck runtime: HUD chrome, arc-reactor rings, render and presenter modes.
   ?only=N    render slide N alone at 1920x1080 (used by build.py for PNG screenshots)
   ?print=1   static, all slides stacked (used by build.py for the PDF)
   no query   presenter: arrows / space / PageUp / PageDown / Home / End; slides scale to the window. */
(function () {
  "use strict";
  var params = new URLSearchParams(location.search);
  var only = parseInt(params.get("only") || "0", 10);
  var isPrint = params.get("print") === "1";
  var slides = Array.prototype.slice.call(document.querySelectorAll(".slide"));
  var total = slides.length;
  var NS = "http://www.w3.org/2000/svg";
  var uid = 0;

  function pad(n) { return (n < 10 ? "0" : "") + n; }

  function markSvg() {
    return '<svg class="mark" viewBox="0 0 48 48" aria-hidden="true">' +
      '<polygon points="24,3 42,13.5 42,34.5 24,45 6,34.5 6,13.5" fill="none" stroke="#f5b83d" stroke-width="2.5"/>' +
      '<circle cx="24" cy="24" r="10" fill="none" stroke="#3be8ff" stroke-width="2.5"/>' +
      '<circle cx="24" cy="24" r="4" fill="#bff6ff"/></svg>';
  }

  // ---- HUD chrome on every slide
  slides.forEach(function (s, i) {
    var n = i + 1;
    var label = s.getAttribute("data-label") || "";
    var src = s.getAttribute("data-src") || "";
    var seg = "";
    for (var k = 1; k <= total; k++) seg += '<i class="' + (k <= n ? "on" : "") + '"></i>';
    var top = document.createElement("div");
    top.className = "hud-top";
    top.innerHTML = '<div class="hud-brand">' + markSvg() + 'FORGEBENCH <em>// FORGE OS</em></div>' +
      '<div class="hud-idx"><span>' + label + '</span><b>' + pad(n) + ' / ' + pad(total) + '</b><span class="seg">' + seg + '</span></div>';
    var line = document.createElement("div"); line.className = "hud-line";
    var bot = document.createElement("div");
    bot.className = "hud-bot";
    bot.innerHTML = '<span>Innodata AI Hackathon 2026 &middot; Track 01</span><span class="src">' + src + '</span>';
    s.appendChild(top); s.appendChild(line); s.appendChild(bot);
    ["tl", "tr", "bl", "br"].forEach(function (c) {
      var d = document.createElement("div"); d.className = "corner " + c; s.appendChild(d);
    });
    var eb = s.querySelector(".eyebrow");
    if (eb) eb.insertAdjacentHTML("afterbegin", '<span class="eb-n">' + pad(n) + '</span>');
    var wm = s.querySelector(".wordmark .mark");
    if (wm) wm.outerHTML = markSvg();
  });

  // ---- arc reactor rings
  function reactor(el) {
    var S = +el.getAttribute("data-size") || 520;
    var frac = parseFloat(el.getAttribute("data-frac") || "1");
    var ring = el.getAttribute("data-ring") || "";
    var c = S / 2, id = "rx" + (uid++);
    var o = [];
    o.push('<svg xmlns="' + NS + '" viewBox="0 0 ' + S + ' ' + S + '" width="' + S + '" height="' + S + '" aria-hidden="true">');
    o.push('<defs><radialGradient id="' + id + 'g"><stop offset="0" stop-color="#3be8ff" stop-opacity=".30"/>' +
      '<stop offset=".45" stop-color="#3be8ff" stop-opacity=".07"/><stop offset="1" stop-color="#3be8ff" stop-opacity="0"/></radialGradient>' +
      '<path id="' + id + 'p" d="M ' + (c - S * .445) + ' ' + c + ' a ' + S * .445 + ' ' + S * .445 + ' 0 1 1 ' + (S * .89) + ' 0 a ' + S * .445 + ' ' + S * .445 + ' 0 1 1 ' + (-S * .89) + ' 0"/></defs>');
    o.push('<circle cx="' + c + '" cy="' + c + '" r="' + c + '" fill="url(#' + id + 'g)"/>');
    // outer tick ring
    var ticks = [], R1 = S * .485;
    for (var t = 0; t < 120; t++) {
      var a = t / 120 * Math.PI * 2, L = (t % 10 === 0) ? S * .03 : S * .012;
      var x1 = c + Math.cos(a) * R1, y1 = c + Math.sin(a) * R1, x2 = c + Math.cos(a) * (R1 - L), y2 = c + Math.sin(a) * (R1 - L);
      ticks.push('<line x1="' + x1.toFixed(1) + '" y1="' + y1.toFixed(1) + '" x2="' + x2.toFixed(1) + '" y2="' + y2.toFixed(1) + '"/>');
    }
    o.push('<g class="spin r3" stroke="#3be8ff" stroke-opacity=".55" stroke-width="1.6">' + ticks.join("") + '</g>');
    // ring label text
    if (ring) {
      var fs = Math.max(13, S * .026), circT = 2 * Math.PI * S * .445;
      var reps = Math.max(1, Math.floor(circT / (ring.length * fs * .62)));
      var rep = ""; for (var q = 0; q < reps; q++) rep += ring;
      o.push('<g class="spin r2"><text font-family="Barlow Condensed" font-weight="700" font-size="' + fs.toFixed(0) +
        '" fill="#8aa3b5"><textPath href="#' + id + 'p" textLength="' + (circT - 2).toFixed(1) + '" lengthAdjust="spacing">' + rep + '</textPath></text></g>');
    }
    // dashed ring
    var R2 = S * .405;
    o.push('<circle class="spin" cx="' + c + '" cy="' + c + '" r="' + R2 + '" fill="none" stroke="#3be8ff" stroke-opacity=".45" stroke-width="2" stroke-dasharray="3 9"/>');
    // progress ring (gold)
    var R3 = S * .36, circ = 2 * Math.PI * R3, sw = S * .03;
    o.push('<circle cx="' + c + '" cy="' + c + '" r="' + R3 + '" fill="none" stroke="#3be8ff" stroke-opacity=".12" stroke-width="' + sw + '"/>');
    o.push('<circle cx="' + c + '" cy="' + c + '" r="' + R3 + '" fill="none" stroke="#f5b83d" stroke-width="' + sw + '" stroke-dasharray="' +
      (circ * frac - (frac >= 1 ? 0 : 0)).toFixed(1) + ' ' + circ.toFixed(1) + '" transform="rotate(-90 ' + c + ' ' + c + ')" opacity=".92"/>');
    // segmented inner ring
    var R4 = S * .305, circ4 = 2 * Math.PI * R4, segL = circ4 / 24;
    o.push('<circle class="spin r2" cx="' + c + '" cy="' + c + '" r="' + R4 + '" fill="none" stroke="#3be8ff" stroke-opacity=".8" stroke-width="' + (S * .012).toFixed(1) +
      '" stroke-dasharray="' + (segL * .62).toFixed(1) + ' ' + (segL * .38).toFixed(1) + '"/>');
    // thin inner rings
    o.push('<circle cx="' + c + '" cy="' + c + '" r="' + S * .27 + '" fill="none" stroke="#bff6ff" stroke-opacity=".35" stroke-width="1.2"/>');
    o.push('<circle cx="' + c + '" cy="' + c + '" r="' + S * .255 + '" fill="#04070c" fill-opacity=".55" stroke="#3be8ff" stroke-opacity=".25" stroke-width="1"/>');
    // crosshair marks
    [0, 90, 180, 270].forEach(function (deg) {
      var a = deg * Math.PI / 180, ra = S * .44, rb = S * .5;
      o.push('<line x1="' + (c + Math.cos(a) * ra).toFixed(1) + '" y1="' + (c + Math.sin(a) * ra).toFixed(1) + '" x2="' + (c + Math.cos(a) * rb).toFixed(1) +
        '" y2="' + (c + Math.sin(a) * rb).toFixed(1) + '" stroke="#f5b83d" stroke-width="3"/>');
    });
    o.push("</svg>");
    el.insertAdjacentHTML("afterbegin", o.join(""));
  }
  Array.prototype.forEach.call(document.querySelectorAll(".reactor"), reactor);

  // ---- modes
  if (only) {
    document.body.classList.add("static");
    slides.forEach(function (s, i) { if (i + 1 !== only) s.style.display = "none"; });
    document.body.style.width = "1920px"; document.body.style.height = "1080px"; document.body.style.overflow = "hidden";
  } else if (isPrint) {
    document.body.classList.add("static");
  } else {
    document.body.classList.add("present");
    var cur = 0;
    var fit = function () {
      var sc = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
      slides.forEach(function (s) { s.style.transform = "translate(-50%, -50%) scale(" + sc + ")"; });
    };
    var show = function (i) {
      cur = Math.max(0, Math.min(total - 1, i));
      slides.forEach(function (s, k) { s.classList.toggle("cur", k === cur); });
      history.replaceState(null, "", "#" + (cur + 1));
    };
    window.addEventListener("resize", fit);
    document.addEventListener("keydown", function (e) {
      if (["ArrowRight", "ArrowDown", "PageDown", " "].indexOf(e.key) >= 0) { show(cur + 1); e.preventDefault(); }
      else if (["ArrowLeft", "ArrowUp", "PageUp"].indexOf(e.key) >= 0) { show(cur - 1); e.preventDefault(); }
      else if (e.key === "Home") show(0);
      else if (e.key === "End") show(total - 1);
    });
    document.addEventListener("click", function (e) { show(cur + (e.clientX > window.innerWidth / 3 ? 1 : -1)); });
    fit(); show((parseInt(location.hash.slice(1), 10) || 1) - 1);
  }
  document.documentElement.setAttribute("data-ready", "1");
})();
