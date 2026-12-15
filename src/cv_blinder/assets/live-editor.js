/*
 * live-editor.js — drop-in live editor for any frontend-skills HTML deliverable.
 *
 * WHAT IT GIVES THE VIEWER (in the browser, zero dependencies):
 *   • ✎ Edit text inline (click any text, type) — autosaved to localStorage
 *   • Palette pickers that retint the deck's CSS custom properties live
 *   • Layout sliders (content width / padding / gap / text scale) — CSS-variable
 *     driven, so the deck stays responsive (defaults via clamp() until touched)
 *   • 🖨 Print / save-as-PDF — 1 slide per page, full-bleed colours, final
 *     (animated) state baked in; hides its own chrome + nav from the PDF
 *   • "Save HTML" — exports a clean standalone file with edits baked in
 *
 * HOW TO USE: inline this file in a <script> AT THE END OF <body>, after any
 * deck runtime. Configure via an optional global set BEFORE it runs:
 *
 *   <script>window.LIVE_EDITOR = {
 *     lang: "pl",                       // "pl" | "en"  (default "en")
 *     storeKey: "mydeck-edits-v1",      // localStorage key
 *     exportName: "mydeck-edited.html", // download filename
 *     palette: [                        // pickers → CSS vars (also[] = mirror to extra vars)
 *       { label: "Brand",  var: "--brand-600", also: ["--brand-700"] },
 *       { label: "Accent", var: "--accent-400", also: ["--accent-300","--accent-500","--accent-600"] }
 *     ],
 *     editableSelector: "h1,h2,h3,...", // override the default editable set
 *     layout: true                      // show layout sliders (default true)
 *   };</script>
 *
 * Layout sliders set --deck-content-max / --deck-pad / --deck-gap / --deck-scale.
 * Wire the first three into your content container for them to take effect, e.g.
 *   .slide-content{ max-width:var(--deck-content-max); padding:var(--deck-pad); gap:var(--deck-gap); }
 * (--deck-scale is applied to the root font-size by this module, so it always works.)
 */
(function () {
  "use strict";
  function boot() {
    var cfg = window.LIVE_EDITOR || {};
    var L = ({
      en: { edit: "Edit text", palette: "Palette", layout: "Layout (responsive)", width: "Content width", pad: "Padding", gap: "Spacing", scale: "Text scale", reset: "Reset style", pdf: "PDF", save: "Save HTML", hint: "Turn on, click any text and type. Changes save locally.", exp: "Downloads a standalone file with your changes." },
      pl: { edit: "Edycja tekstu", palette: "Paleta", layout: "Układ (responsywny)", width: "Szerokość treści", pad: "Margines", gap: "Odstępy", scale: "Skala tekstu", reset: "Reset stylu", pdf: "PDF", save: "Zapisz HTML", hint: "Włącz, kliknij dowolny tekst i pisz. Zmiany zapisują się lokalnie.", exp: "Pobiera samodzielny plik z naniesionymi zmianami." }
    })[cfg.lang === "pl" ? "pl" : "en"];
    var STORE = cfg.storeKey || "live-editor-edits";
    var EXPORT = cfg.exportName || "edited.html";
    var palette = cfg.palette || [];
    var showLayout = cfg.layout !== false;
    var root = document.documentElement, body = document.body;
    var hasSlides = !!document.querySelector(".slide");

    /* ---- inject CSS (neutral chrome so it works on any brand) ---- */
    var css = document.createElement("style");
    css.textContent =
      "#le-btns{position:fixed;left:16px;bottom:16px;z-index:2147483000;display:flex;gap:10px;}" +
      "#le-btns button{width:44px;height:44px;border-radius:50%;border:1px solid #c9ccdb;background:#fff;color:#131056;cursor:pointer;box-shadow:0 12px 32px rgba(24,21,110,.18);display:flex;align-items:center;justify-content:center;font-size:19px;}" +
      "#le-btns button:hover{background:#f7f8fb;}#le-btns svg{width:20px;height:20px;}" +
      "#le-panel{position:fixed;left:16px;bottom:72px;z-index:2147483000;width:300px;max-height:80vh;overflow:auto;background:#fff;color:#1f2230;border:1px solid #c9ccdb;border-radius:12px;box-shadow:0 24px 64px rgba(24,21,110,.22);padding:16px 18px;font:14px/1.4 ui-sans-serif,system-ui,sans-serif;display:none;}" +
      "#le-panel.open{display:block;}#le-panel h4{margin:0 0 2px;font-size:13px;font-weight:800;color:#131056;}" +
      "#le-panel .g{margin:0 0 13px;padding:0 0 11px;border-bottom:1px solid #e4e6ee;}#le-panel .g:last-child{border:0;margin:0;padding:0;}" +
      "#le-panel label{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12px;color:#6e7388;margin:8px 0;}" +
      "#le-panel input[type=range]{flex:1;accent-color:#6f9d49;}#le-panel input[type=color]{width:36px;height:24px;border:1px solid #c9ccdb;border-radius:6px;background:none;cursor:pointer;padding:0;flex:none;}" +
      "#le-panel .v{font:11px ui-monospace,monospace;color:#18156e;min-width:52px;text-align:right;flex:none;}" +
      "#le-panel .row{display:flex;gap:8px;margin-top:8px;}#le-panel button.a{flex:1;font-size:12px;font-weight:700;padding:9px 8px;border-radius:999px;border:1px solid #c9ccdb;background:#f7f8fb;color:#131056;cursor:pointer;}" +
      "#le-panel button.a.p{background:#18156e;color:#fff;border-color:#18156e;}#le-panel .hint{font-size:11px;color:#9aa0b4;margin-top:8px;line-height:1.45;}" +
      "#le-panel .tg{display:flex;align-items:center;gap:8px;font-size:12px;font-weight:700;color:#131056;cursor:pointer;margin:0;}" +
      "body.le-editing [data-le]{outline:1px dashed rgba(139,184,99,.75);outline-offset:3px;border-radius:3px;cursor:text;}" +
      "body.le-editing [data-le]:focus{outline:2px solid #8bb863;}" +
      "html{font-size:calc(16px * var(--deck-scale,1));}" +
      ".le-exporting #le-btns,.le-exporting #le-panel{display:none!important;}" +
      "@media print{#le-btns,#le-panel{display:none!important;}*{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important;}" +
      (hasSlides ? "@page{size:landscape;margin:0;}html,body{height:auto;overflow:visible;}.slide{width:100%;height:100vh;margin:0;overflow:hidden;break-inside:avoid;break-after:page;page-break-after:always;}.slide:last-of-type{break-after:auto;page-break-after:auto;}.sh-reveal,.reveal{opacity:1!important;transform:none!important;}.sh-scanline{transform:scaleX(1)!important;}" : "") +
      "}";
    document.head.appendChild(css);
    if (navigator.webdriver) root.classList.add("le-exporting");

    /* ---- editable text nodes ---- */
    var SEL = cfg.editableSelector || "h1,h2,h3,h4,h5,p,li,blockquote,figcaption,.eyebrow,.sh-display,.hero-h,.lead,.mod-lead,.mod-title,.contact,.page-number,[data-editable]";
    var editables = [].slice.call(document.querySelectorAll(SEL)).filter(function (el) { return !el.closest("#le-panel,#le-btns"); });
    editables.forEach(function (el, i) { el.setAttribute("data-le", "le" + i); });

    /* ---- state + persistence ---- */
    function load() { try { return JSON.parse(localStorage.getItem(STORE)) || { css: {}, text: {} }; } catch (e) { return { css: {}, text: {} }; } }
    function save() { try { localStorage.setItem(STORE, JSON.stringify(state)); } catch (e) {} }
    var state = load(); state.css = state.css || {}; state.text = state.text || {};
    Object.keys(state.css).forEach(function (k) { root.style.setProperty(k, state.css[k]); });
    editables.forEach(function (el) { var t = state.text[el.getAttribute("data-le")]; if (t != null) el.innerHTML = t; });
    function setVar(k, v) { root.style.setProperty(k, v); state.css[k] = v; }

    /* ---- build UI ---- */
    var printSvg = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 6 2 18 2 18 9"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/></svg>';
    var btns = document.createElement("div"); btns.id = "le-btns";
    btns.innerHTML = '<button id="le-edit" title="' + L.edit + ' (E)">✎</button><button id="le-print" title="' + L.pdf + '">' + printSvg + '</button>';
    var panel = document.createElement("aside"); panel.id = "le-panel"; panel.setAttribute("aria-label", "Editor");
    var html = '<div class="g"><label class="tg"><input type="checkbox" id="le-text"> ' + L.edit + '</label><div class="hint">' + L.hint + '</div></div>';
    if (palette.length) {
      html += '<div class="g"><h4>' + L.palette + '</h4>';
      palette.forEach(function (p, i) { html += '<label>' + p.label + '<input type="color" data-le-css="' + p.var + '" data-le-also="' + ((p.also || []).join(",")) + '" id="le-c' + i + '"></label>'; });
      html += '</div>';
    }
    if (showLayout) {
      html += '<div class="g"><h4>' + L.layout + '</h4>' +
        '<label>' + L.width + '<input type="range" data-le-var="--deck-content-max" min="900" max="1700" step="20" data-u="px"><span class="v"></span></label>' +
        '<label>' + L.pad + '<input type="range" data-le-var="--deck-pad" min="24" max="112" step="4" data-u="px"><span class="v"></span></label>' +
        '<label>' + L.gap + '<input type="range" data-le-var="--deck-gap" min="0" max="40" step="2" data-u="px"><span class="v"></span></label>' +
        '<label>' + L.scale + '<input type="range" data-le-var="--deck-scale" min="0.8" max="1.2" step="0.02" data-u=""><span class="v"></span></label></div>';
    }
    html += '<div class="g"><div class="row"><button class="a" id="le-reset">' + L.reset + '</button><button class="a" id="le-pdf">' + L.pdf + '</button><button class="a p" id="le-save">' + L.save + '</button></div><div class="hint">' + L.exp + '</div></div>';
    panel.innerHTML = html;
    body.appendChild(btns); body.appendChild(panel);

    /* ---- behaviour ---- */
    function openPanel(o) { panel.classList.toggle("open", o); if (o) sync(); }
    document.getElementById("le-edit").addEventListener("click", function () { openPanel(!panel.classList.contains("open")); });
    var textToggle = document.getElementById("le-text");
    textToggle.addEventListener("change", function () {
      body.classList.toggle("le-editing", textToggle.checked);
      editables.forEach(function (el) { textToggle.checked ? el.setAttribute("contenteditable", "true") : el.removeAttribute("contenteditable"); });
    });
    document.addEventListener("input", function (e) {
      if (!body.classList.contains("le-editing") || !e.target.closest) return;
      var el = e.target.closest("[data-le]"); if (el) { state.text[el.getAttribute("data-le")] = el.innerHTML; save(); }
    });
    function rgbHex(c) { var m = c.match(/\d+/g); return m ? "#" + m.slice(0, 3).map(function (x) { return ("0" + (+x).toString(16)).slice(-2); }).join("") : c; }
    function curColor(k) { var v = getComputedStyle(root).getPropertyValue(k).trim(); return v.charAt(0) === "#" ? v : rgbHex(v); }
    [].slice.call(panel.querySelectorAll("input[type=color]")).forEach(function (inp) {
      inp.addEventListener("input", function () { [inp.dataset.leCss].concat((inp.dataset.leAlso || "").split(",").filter(Boolean)).forEach(function (k) { setVar(k.trim(), inp.value); }); save(); });
    });
    [].slice.call(panel.querySelectorAll("input[type=range]")).forEach(function (inp) {
      var out = inp.parentElement.querySelector(".v");
      inp.addEventListener("input", function () { var v = inp.value + (inp.dataset.u || ""); setVar(inp.dataset.leVar, v); if (out) out.textContent = v; save(); });
    });
    function sync() {
      [].slice.call(panel.querySelectorAll("input[type=color]")).forEach(function (inp) { inp.value = curColor(inp.dataset.leCss); });
      [].slice.call(panel.querySelectorAll("input[type=range]")).forEach(function (inp) {
        var saved = state.css[inp.dataset.leVar], n = saved != null ? parseFloat(saved) : parseFloat(getComputedStyle(root).getPropertyValue(inp.dataset.leVar));
        var out = inp.parentElement.querySelector(".v"); if (!isNaN(n)) { inp.value = n; if (out) out.textContent = inp.value + (inp.dataset.u || ""); }
      });
    }
    document.getElementById("le-reset").addEventListener("click", function () { Object.keys(state.css).forEach(function (k) { root.style.removeProperty(k); }); state.css = {}; save(); sync(); });
    function doPrint() { window.print(); }
    document.getElementById("le-print").addEventListener("click", doPrint);
    document.getElementById("le-pdf").addEventListener("click", doPrint);
    addEventListener("beforeprint", function () { [].slice.call(document.querySelectorAll(".slide")).forEach(function (s) { s.classList.add("is-active"); }); });
    document.getElementById("le-save").addEventListener("click", function () {
      var ov = ""; for (var i = 0; i < root.style.length; i++) { var p = root.style[i]; ov += p + ":" + root.style.getPropertyValue(p) + ";"; }
      var clone = document.documentElement.cloneNode(true);
      ["#le-btns", "#le-panel", "#live-editor-script", ".sh-deck-nav"].forEach(function (s) { var n = clone.querySelector(s); if (n) n.remove(); });
      [].slice.call(clone.querySelectorAll("[contenteditable]")).forEach(function (el) { el.removeAttribute("contenteditable"); });
      var b = clone.querySelector("body"); if (b) b.classList.remove("le-editing");
      if (ov) { var st = document.createElement("style"); st.textContent = ":root{" + ov + "}"; clone.querySelector("head").appendChild(st); }
      var blob = new Blob(["<!DOCTYPE html>\n" + clone.outerHTML], { type: "text/html" });
      var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = EXPORT; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
    });
    addEventListener("keydown", function (e) {
      if (document.activeElement && (document.activeElement.isContentEditable || /input|textarea/i.test(document.activeElement.tagName))) return;
      if (e.key === "e" || e.key === "E") openPanel(!panel.classList.contains("open"));
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
