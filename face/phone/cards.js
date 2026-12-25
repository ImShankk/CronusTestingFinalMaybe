/* What Chronos puts on screen, drawn properly: headings, lists, tables, code,
   links, small charts and flow diagrams. Used by all three pages.

   The words can come from anywhere (a web page, an email), so everything is
   made of elements and plain text, never of HTML from the card, and a link
   always shows which site it goes to. No lookbehind in the patterns: older
   iPhones can't read it, and would lose the whole file. */
"use strict";
(function () {
  const COLOURS = ["#e24d8b", "#338ced", "#d28e05", "#00a888"];       // checked for colour blindness, in this order
  const CSS = `
  .md { --md-ink: #f0edf8; --md-soft: rgba(240,237,248,.78); --md-muted: rgba(240,237,248,.6); --md-line: rgba(216,208,246,.14);
    --md-fill: rgba(216,208,246,.07); --md-accent: var(--accent, #a98bf0); color: var(--md-soft); font: 13.5px/1.55 "Segoe UI Variable Text", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
    overflow-wrap: anywhere; text-align: left; }
  .md > :first-child { margin-top: 0 !important; } .md > :last-child { margin-bottom: 0 !important; }
  .md p, .md ul, .md ol, .md blockquote, .md .m-wide, .md .m-code, .md figure { margin: 0 0 .75em; }
  .md h5 { margin: 1.1em 0 .4em; font-weight: 600; font-size: 1.06em; line-height: 1.35; font-family: inherit; color: var(--md-ink); letter-spacing: 0; text-transform: none; } .md h5.m-big { font-size: 1.2em; }
  .md strong { color: var(--md-ink); font-weight: 600; } .md a { color: var(--md-accent); text-decoration: underline; text-underline-offset: 2px; } .md a + .m-site, .md .m-site { color: var(--md-muted); }
  .md ul, .md ol { padding-left: 1.45em; } .md li { margin: .2em 0; } .md li > ul, .md li > ol { margin: .15em 0 .15em; } .md li::marker { color: var(--md-muted); }
  .md li.m-tick { list-style: none; margin-left: -1.35em; } .md li.m-tick > .m-box { display: inline-block; width: 1.35em; color: var(--md-accent); } .md li.m-tick > ul, .md li.m-tick > ol { margin-left: 1.35em; } .md li.m-tick.m-done { color: var(--md-muted); }
  .md code { font: .9em/1.5 "Cascadia Mono", ui-monospace, "SF Mono", Consolas, monospace; background: var(--md-fill); border-radius: 4px; padding: .08em .32em; color: var(--md-ink); }
  .md .m-code { position: relative; } .md .m-code pre { margin: 0; max-height: 46vh; overflow: auto; background: var(--md-fill); border: 1px solid var(--md-line); border-radius: 8px; padding: 10px 12px; }
  .md .m-code code { background: none; padding: 0; white-space: pre; overflow-wrap: normal; font-size: .88em; }
  .md blockquote { border-left: 2px solid var(--md-line); padding-left: .8em; color: var(--md-muted); } .md hr { border: 0; border-top: 1px solid var(--md-line); margin: 1em 0; }
  .md .m-wide { overflow-x: auto; } .md table { border-collapse: collapse; font-size: .95em; font-variant-numeric: tabular-nums; min-width: 60%; }
  .md th, .md td { padding: .38em .7em .38em 0; border-bottom: 1px solid var(--md-line); vertical-align: top; text-align: left; overflow-wrap: normal; } .md th { color: var(--md-muted); font-weight: 500; white-space: nowrap; } .md td:first-child { color: var(--md-ink); }
  .md .m-num { text-align: right; padding-right: .9em; white-space: nowrap; }
  .md figure { position: relative; } .md figcaption { color: var(--md-ink); font-weight: 600; margin-bottom: .5em; display: flex; gap: 10px; align-items: baseline; }
  .md figcaption span { flex: 1; } .md .m-flip, .copycard { all: unset; cursor: pointer; font: 12px/1.6 "Segoe UI", -apple-system, system-ui, sans-serif; color: rgba(240,237,248,.6); padding: 0 4px; border-radius: 4px; white-space: nowrap; }
  .md .m-flip:hover, .copycard:hover { color: #f0edf8; } .md .m-flip:focus-visible, .copycard:focus-visible, .md svg:focus-visible { outline: 2px solid var(--accent, #a98bf0); outline-offset: 2px; }
  .md .m-legend { display: flex; flex-wrap: wrap; gap: 2px 14px; margin-bottom: .55em; color: var(--md-soft); font-size: .92em; } .md .m-legend i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; } .md .m-legend i.m-line { height: 2px; width: 14px; border-radius: 1px; vertical-align: 4px; }
  .md .m-bars { display: grid; grid-template-columns: minmax(auto, 38%) 1fr; gap: 7px 10px; align-items: center; font-size: .93em; } .md .m-bars .m-of { overflow-wrap: anywhere; line-height: 1.25; }
  .md .m-bars .m-row { display: grid; gap: 2px; } .md .m-bars .m-lane { display: flex; align-items: center; height: 18px; position: relative; } .md .m-bars .m-lane.m-thin { height: 13px; font-size: .88em; }
  .md .m-bars .m-room { flex: 1; position: relative; height: 100%; margin-right: calc(var(--tip) + 6px); } .md .m-bars .m-bar { position: absolute; top: 1px; bottom: 1px; min-width: 2px; border-radius: 0 4px 4px 0; } .md .m-bars .m-bar.m-neg { border-radius: 4px 0 0 4px; }
  .md .m-bars .m-val { position: absolute; top: 50%; transform: translateY(-50%); padding-left: 6px; white-space: nowrap; color: var(--md-ink); font-variant-numeric: tabular-nums; } .md .m-bars .m-zero { position: absolute; top: -4px; bottom: -4px; width: 1px; background: var(--md-line); }
  .md .m-share { display: flex; gap: 2px; height: 28px; margin-bottom: .6em; } .md .m-share div { min-width: 2px; border-radius: 4px; color: #fff; font: 600 12px/28px "Segoe UI", system-ui, sans-serif; overflow: hidden; white-space: nowrap; padding-left: 7px; } .md .m-share div.m-bare { padding: 0; }
  .md .m-parts { display: grid; grid-template-columns: 1fr auto auto; gap: 3px 14px; font-size: .93em; font-variant-numeric: tabular-nums; } .md .m-parts b { font-weight: 600; color: var(--md-ink); text-align: right; } .md .m-parts em { font-style: normal; color: var(--md-muted); text-align: right; }
  .md svg { display: block; touch-action: pan-y; } .md svg text { fill: var(--md-muted); font: 11px "Segoe UI", -apple-system, system-ui, sans-serif; font-variant-numeric: tabular-nums; } .md svg .m-end, .md svg .m-node text { fill: var(--md-ink); }
  .md .m-tip { position: absolute; z-index: 3; pointer-events: none; background: #353148; border: 1px solid rgba(216,208,246,.2); border-radius: 7px; padding: 5px 9px; font-size: 12px; line-height: 1.5; color: var(--md-muted); white-space: nowrap; } .md .m-tip b { color: var(--md-ink); font-weight: 600; margin-right: 6px; } .md .m-tip i { display: inline-block; width: 12px; height: 2px; vertical-align: 4px; margin-right: 6px; }
  .md .m-flow { overflow-x: auto; } .md .m-node rect { fill: #272436; stroke: rgba(216,208,246,.26); } .md .m-node text { font-size: 12.5px; } .md .m-edge { fill: none; stroke: rgba(240,237,248,.5); stroke-width: 1.4; } .md .m-says rect { fill: #1c1a27; }`;
  let styled = false;
  const E = (tag, cls, ...kids) => { const e = document.createElement(tag); if (cls) e.className = cls; e.append(...kids); return e; };
  const V = (tag, at, ...kids) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const k in at) e.setAttribute(k, at[k]); e.append(...kids); return e; };

  // ---- words within a line ---------------------------------------------------------------------
  const INLINE = /(`+)([\s\S]+?)\1|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|https?:\/\/[^\s<>"'`]+|(\*\*|__|~~)([\s\S]+?)\5|([*_])([^\s*_](?:[^*_\n]*[^\s*_])?)\7/g;
  const word = /[\p{L}\p{N}_]/u;
  function site(u) { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return ""; } }
  function link(url, text) {
    if (!site(url)) return [text || url];
    const a = E("a", "", text || url); a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; a.title = url;
    return text && !text.toLowerCase().includes(site(url)) ? [a, E("span", "m-site", ` (${site(url)})`)] : [a];
  }
  function inline(s) {
    const out = []; let at = 0, m; const re = new RegExp(INLINE.source, "g");
    while ((m = re.exec(s))) {
      let node, len = m[0].length; const before = s[m.index - 1] || " ", after = s[m.index + len] || " ";
      if (m[2] !== undefined) node = [E("code", "", m[2].trim())];
      else if (m[4]) node = link(m[4], m[3]);
      else if (m[6] !== undefined) {                       // snake__case__names and 2**3**4 aren't bold
        if (!m[6].trim() || (m[5] === "__" && (word.test(before) || word.test(after)))) { re.lastIndex = m.index + 2; continue; }
        node = [E(m[5] === "~~" ? "s" : "strong", "", ...inline(m[6]))];
      } else if (m[8] !== undefined) {
        if (word.test(before) || word.test(after)) { re.lastIndex = m.index + 1; continue; }
        node = [E("em", "", ...inline(m[8]))];
      } else { const u = m[0].replace(/[.,;:!?)\]]+$/, ""); len = u.length; node = link(u); }
      if (m.index > at) out.push(s.slice(at, m.index));
      out.push(...node); at = re.lastIndex = m.index + len;
    }
    if (at < s.length) out.push(s.slice(at));
    return out;
  }
  const lines = (ls) => ls.flatMap((l, i) => (i ? [E("br"), ...inline(l)] : inline(l)));

  // ---- the parts of a card -----------------------------------------------------------------------
  const ITEM = /^(\s*)([-*+\u2022]|\d{1,3}[.)])\s+(.*)$/, RULE = /^\s*([-*_])(\s*\1){2,}\s*$/, SPLIT = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
  const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  const isNum = (s) => /^[^\p{L}\d]{0,3}\d[\d.,\s]*\s?(%|[a-z\u00b0\u20ac\u00a3$]{0,4})$/iu.test(s.replace(/[*_`]/g, ""));

  function table(rows) {
    const [head, ...body] = rows, n = head.length, t = E("table");
    const num = head.map((_, i) => body.length > 0 && body.every((r) => !r[i] || r[i] === "-" || r[i] === "\u2013" || isNum(r[i])) && body.some((r) => r[i] && isNum(r[i])));
    const row = (r, tag) => E("tr", "", ...Array.from({ length: n }, (_, i) => E(tag, num[i] ? "m-num" : "", ...inline(r[i] || ""))));
    t.append(E("thead", "", row(head, "th")), E("tbody", "", ...body.map((r) => row(r, "td"))));
    return E("div", "m-wide", t);
  }
  function list(items) {                                    // [{deep, sort, text}]
    const top = items[0].deep, el = E(/\d/.test(items[0].sort) ? "ol" : "ul");
    if (el.tagName === "OL") el.start = parseInt(items[0].sort, 10);
    for (let i = 0; i < items.length;) {
      const it = items[i++], box = /^\[([ xX])\]\s+(.*)$/s.exec(it.text), li = E("li");
      if (box) { li.className = box[1] === " " ? "m-tick" : "m-tick m-done"; li.append(E("span", "m-box", box[1] === " " ? "\u2610" : "\u2611"), ...lines(box[2].split("\n"))); }
      else li.append(...lines(it.text.split("\n")));
      const under = []; while (i < items.length && items[i].deep > top + 1) under.push(items[i++]);
      if (under.length) li.append(list(under));
      el.append(li);
    }
    return el;
  }
  function code(text) {
    const b = E("button", "copycard", "Copy"); b.style.cssText = "position:absolute;top:6px;right:8px"; b.onclick = () => copy(b, text);
    return E("div", "m-code", E("pre", "", E("code", "", text)), b);
  }

  function draw(text) {
    if (!styled) { styled = true; document.head.append(E("style", "", CSS)); }
    const box = E("div", "md"), ls = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    for (let i = 0; i < ls.length;) {
      const l = ls[i]; let m;
      if (!l.trim()) { i++; continue; }
      if ((m = /^\s*(`{3,}|~{3,})\s*([\w-]*)/.exec(l))) {
        const body = []; i++;
        while (i < ls.length && !ls[i].trim().startsWith(m[1])) body.push(ls[i++]);
        i++;
        const kind = m[2].toLowerCase(); let special = null;
        try { special = kind === "chart" ? chart(body) : kind === "flow" ? flow(body) : null; } catch (e) { console.error(e); }
        box.append(special || code(body.join("\n")));
      } else if ((m = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*$/.exec(l))) { box.append(E("h5", m[1].length < 3 ? "m-big" : "", ...inline(m[2]))); i++; }
      else if (RULE.test(l)) { box.append(E("hr")); i++; }
      else if (l.includes("|") && SPLIT.test(ls[i + 1] || "") && ls[i + 1].includes("-")) {
        const rows = [cells(l)]; i += 2;
        while (i < ls.length && ls[i].includes("|") && ls[i].trim()) rows.push(cells(ls[i++]));
        box.append(table(rows));
      } else if (/^\s*>/.test(l)) {
        const q = []; while (i < ls.length && /^\s*>/.test(ls[i])) q.push(ls[i++].replace(/^\s*>\s?/, ""));
        box.append(E("blockquote", "", ...lines(q)));
      } else if (ITEM.test(l)) {
        const items = [];
        while (i < ls.length) {
          if ((m = ITEM.exec(ls[i])) && items.length && m[1].length <= items[0].deep && /\d/.test(m[2]) !== /\d/.test(items[0].sort)) break;      // another list
          else if (m) items.push({ deep: m[1].replace(/\t/g, "    ").length, sort: m[2], text: m[3] });
          else if (/^\s{2,}\S/.test(ls[i])) items[items.length - 1].text += "\n" + ls[i].trim();
          else if (ls[i].trim() || !ITEM.test(ls[i + 1] || "")) break;
          i++;
        }
        const deepest = Math.min(...items.map((x) => x.deep)); items[0].deep = deepest;
        box.append(list(items));
      } else {
        const p = [];
        while (i < ls.length && ls[i].trim() && !/^\s*(`{3,}|~{3,}|#{1,6}\s|>)/.test(ls[i]) && !(p.length && (ITEM.test(ls[i]) || RULE.test(ls[i]) || (ls[i].includes("|") && SPLIT.test(ls[i + 1] || ""))))) p.push(ls[i++]);
        if (!p.length) p.push(ls[i++]);
        box.append(E("p", "", ...lines(p)));
      }
    }
    return box;
  }

  // ---- charts: a line saying "bar: What it shows", then "Name | value | value" lines ---------------------
  function number(s) {                                       // "$1,200", "42%", "-3.5 kg"
    const m = /^([^\d.\-\u2212]*)([-\u2212]?)([^\d.]*)(\d[\d,\s\u00a0]*(?:\.\d+)?|\.\d+)\s*(.*)$/.exec(s.trim());
    if (!m) return null;
    const pre = (m[1] + m[3]).trim();
    return { v: parseFloat(m[4].replace(/[,\s\u00a0]/g, "")) * (m[2] ? -1 : 1), pre: pre.replace("+", ""), post: m[5].trim(), plus: pre.includes("+") };
  }
  const say = (v, u, short) => {
    const n = Math.abs(v), t = short && n >= 10000 ? new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n)
      : new Intl.NumberFormat("en", { maximumFractionDigits: n < 10 ? 2 : 1 }).format(n);
    return (v < 0 ? "\u2212" : u.plus && v > 0 ? "+" : "") + u.pre + t + (u.post ? (/^[%\u00b0]/.test(u.post) ? "" : "\u00a0") + u.post : "");
  };
  function chart(body) {
    const rows = body.filter((l) => l.trim() && !SPLIT.test(l)); if (rows.length < 2) return null;
    const first = /^\s*(bar|line|share|pie)\b\s*:?\s*(.*)$/i.exec(rows[0]); if (!first) return null;
    let kind = first[1].toLowerCase(); if (kind === "pie") kind = "share";
    const split = (l) => { if (l.includes("|")) return cells(l); const at = l.lastIndexOf(":"); return at > 0 ? [l.slice(0, at).trim(), l.slice(at + 1).trim()] : [l.trim()]; };
    let data = rows.slice(1).map(split), names = null;
    if (data[0].length > 1 && data[0].slice(1).every((c) => !number(c))) names = data.shift().slice(1);
    const wide = Math.max(...data.map((r) => r.length)) - 1; if (!data.length || wide < 1 || wide > 4 || data.length > 60) return null;
    if (names === null && data[0].length > 2 && data[0].slice(1).every((c) => /^(19|20)\d\d$/.test(c))) names = data.shift().slice(1);     // years as headings
    const parsed = data.map((r) => ({ name: r[0], v: Array.from({ length: wide }, (_, i) => number(r[i + 1] || "")) }));
    if (!parsed.length || parsed.some((r) => r.v.every((x) => !x))) return null;
    const some = parsed.flatMap((r) => r.v).filter(Boolean), unit = { ...some[0], plus: some.some((x) => x.plus) }, pts = parsed.map((r) => ({ name: r.name, v: r.v.map((x) => (x ? x.v : null)) }));
    names = Array.from({ length: wide }, (_, i) => (names && names[i]) || (wide > 1 ? `${i + 1}` : ""));
    if (kind === "share" && (wide > 1 || pts.length > 4 || pts.some((p) => p.v[0] < 0) || !pts.some((p) => p.v[0]))) kind = "bar";      // too many parts to tell apart
    if (kind === "line" && pts.length < 3) kind = "bar";
    const plot = E("div"), nums = table([["", ...names.map((n) => n || "Value")], ...pts.map((p) => [p.name, ...p.v.map((v) => (v === null ? "" : say(v, unit)))])]);
    nums.hidden = true;
    const b = E("button", "m-flip", "Numbers"); b.onclick = () => { nums.hidden = !nums.hidden; plot.hidden = !nums.hidden; b.textContent = nums.hidden ? "Numbers" : "Chart"; };
    const fig = E("figure", "", E("figcaption", "", E("span", "", ...inline(first[2])), b), plot, nums);
    if (wide > 1) plot.append(E("div", "m-legend", ...names.map((n, i) => { const k = E("i", kind === "line" ? "m-line" : ""); k.style.background = COLOURS[i]; return E("span", "", k, n); })));
    ({ bar: bars, line, share })[kind](plot, pts, unit, names, fig);
    return fig;
  }
  function bars(plot, pts, unit) {
    const all = pts.flatMap((p) => p.v.filter((v) => v !== null)), lo = Math.min(0, ...all), hi = Math.max(0, ...all), span = hi - lo || 1;
    const long = Math.max(...all.map((v) => say(v, unit).length)), grid = E("div", "m-bars"); grid.style.setProperty("--tip", `${(long * 0.62 + 0.4).toFixed(1)}em`);
    for (const p of pts) {
      const row = E("div", "m-row");
      p.v.forEach((v, i) => {
        const room = E("div", "m-room"), lane = E("div", p.v.length > 1 ? "m-lane m-thin" : "m-lane", room);
        if (lo < 0) { const z = E("div", "m-zero"); z.style.left = `${(-lo / span) * 100}%`; room.append(z); }
        if (v !== null) {
          const bar = E("div", v < 0 ? "m-bar m-neg" : "m-bar"), val = E("div", "m-val", say(v, unit)), from = ((Math.min(0, v) - lo) / span) * 100, w = (Math.abs(v) / span) * 100;
          bar.style.cssText = `left:${from}%;width:${w}%;background:${COLOURS[i]}`; val.style.left = `${Math.max(from + w, (-lo / span) * 100)}%`; room.append(bar, val);
        }
        row.append(lane);
      });
      grid.append(E("div", "m-of", p.name), row);
    }
    plot.append(grid);
  }
  function share(plot, pts, unit) {
    const sum = pts.reduce((a, p) => a + p.v[0], 0), strip = E("div", "m-share"), parts = E("div", "m-parts");
    pts.forEach((p, i) => {
      const pc = Math.round((p.v[0] / sum) * 100), d = E("div", pc < 12 ? "m-bare" : "", pc < 12 ? "" : `${pc}%`), k = E("i"); if (!p.v[0]) return;
      d.style.cssText = `flex:${p.v[0]} 0 0;background:${COLOURS[i]}`; d.title = `${p.name}: ${say(p.v[0], unit)} (${pc}%)`; strip.append(d);
      k.style.cssText = `display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:7px;background:${COLOURS[i]}`;
      parts.append(E("span", "", k, p.name), E("b", "", say(p.v[0], unit)), E("em", "", unit.post === "%" ? "" : `${pc}%`));
    });
    plot.append(strip, parts);
  }
  function ticks(lo, hi) {
    const raw = (hi - lo) / 3 || 1, mag = Math.pow(10, Math.floor(Math.log10(raw))), step = [1, 2, 5, 10].map((k) => k * mag).find((s) => s >= raw), out = [];
    for (let t = Math.floor(lo / step) * step; out.length < 8; t += step) { out.push(+t.toPrecision(12)); if (t >= hi) break; }
    return out;
  }
  function line(plot, pts, unit, names, fig) {
    const all = pts.flatMap((p) => p.v.filter((v) => v !== null)); let lo = Math.min(...all), hi = Math.max(...all); if (lo > 0 && lo < hi * 0.6) lo = 0; if (lo === hi) { lo -= 1; hi += 1; }
    const ts = ticks(lo, hi), H = 170, top = 12, base = H - 24, holder = E("div"), tip = E("div", "m-tip"); tip.hidden = true; plot.append(holder, tip); lo = ts[0]; hi = ts[ts.length - 1];
    const go = (W) => {
      const left = Math.max(...ts.map((t) => say(t, unit, true).length)) * 6.3 + 10, ends = pts[pts.length - 1].v, right = Math.max(...ends.map((v) => (v === null ? 0 : say(v, unit, true).length))) * 6.6 + 14;
      const X = (i) => left + (i * (W - left - right)) / (pts.length - 1), Y = (v) => base - ((v - lo) / (hi - lo)) * (base - top);
      const svg = V("svg", { width: W, height: H, role: "img", tabindex: 0, "aria-label": `${fig.querySelector("figcaption span").textContent}: a line from ${pts[0].name} to ${pts[pts.length - 1].name}. The Numbers button lists every value.` });
      for (const t of ts) svg.append(V("line", { x1: left, x2: W - right, y1: Y(t), y2: Y(t), stroke: "rgba(216,208,246,.12)" }), V("text", { x: left - 7, y: Y(t) + 4, "text-anchor": "end" }, say(t, unit, true)));
      const n = pts.length - 1, room = Math.max(...pts.map((p) => p.name.length)) * 9.3 + 10, step = Math.max(1, Math.ceil((room * n) / (W - left - right)));
      pts.forEach((p, i) => { if (i === n || i === 0 || (i % step === 0 && n - i >= step)) svg.append(V("text", { x: X(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === pts.length - 1 ? "end" : "middle" }, p.name)); });
      const used = [];
      names.forEach((_, s) => {
        let d = "", up = false; pts.forEach((p, i) => { if (p.v[s] === null) { up = false; return; } d += `${up ? "L" : "M"}${X(i).toFixed(1)} ${Y(p.v[s]).toFixed(1)}`; up = true; });
        svg.append(V("path", { d, fill: "none", stroke: COLOURS[s], "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
        if (ends[s] !== null) { const y = Y(ends[s]), x = X(pts.length - 1); svg.append(V("circle", { cx: x, cy: y, r: 4, fill: COLOURS[s], stroke: "#1c1a27", "stroke-width": 2 })); if (used.every((u) => Math.abs(u - y) > 12)) { svg.append(V("text", { class: "m-end", x: x + 8, y: y + 4 }, say(ends[s], unit, true))); used.push(y); } }
      });
      const hair = V("line", { y1: top, y2: base, stroke: "rgba(240,237,248,.4)", visibility: "hidden" }); svg.append(hair); let at = -1;
      const pick = (i) => {
        at = Math.max(0, Math.min(pts.length - 1, i)); const p = pts[at], x = X(at); hair.setAttribute("x1", x); hair.setAttribute("x2", x); hair.setAttribute("visibility", "visible");
        tip.replaceChildren(E("div", "", p.name), ...names.map((n, s) => { const k = E("i"); k.style.background = COLOURS[s]; return E("div", "", k, E("b", "", p.v[s] === null ? "\u2013" : say(p.v[s], unit)), n); }));
        tip.hidden = false; tip.style.top = `${holder.offsetTop + 4}px`; tip.style.left = `${Math.max(0, Math.min(W - tip.offsetWidth, x + (x > W / 2 ? -tip.offsetWidth - 10 : 10)))}px`;
      };
      const off = () => { hair.setAttribute("visibility", "hidden"); tip.hidden = true; };
      svg.addEventListener("pointermove", (e) => pick(Math.round(((e.clientX - svg.getBoundingClientRect().left - left) / (W - left - right)) * (pts.length - 1)))); svg.addEventListener("pointerdown", (e) => pick(Math.round(((e.clientX - svg.getBoundingClientRect().left - left) / (W - left - right)) * (pts.length - 1))));
      svg.addEventListener("pointerleave", off); svg.addEventListener("blur", off); svg.addEventListener("focus", () => pick(at < 0 ? pts.length - 1 : at));
      svg.addEventListener("keydown", (e) => { if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); pick(at + (e.key === "ArrowRight" ? 1 : -1)); } });
      holder.replaceChildren(svg);
    };
    let was = 0; new ResizeObserver(() => requestAnimationFrame(() => { const w = Math.floor(plot.clientWidth); if (w > 60 && w !== was) { was = w; go(w); } })).observe(plot);
  }

  // ---- flow diagrams: "This -> That: when" on each line ------------------------------------------------
  function flow(body) {
    const nodes = new Map(), edges = [], node = (n) => { n = n.trim(); if (!nodes.has(n)) nodes.set(n, { n, id: nodes.size }); return nodes.get(n); };
    for (const l of body) {
      const parts = l.split(/\s*(?:-+>|\u2192|=+>)\s*/).filter((p) => p.trim()); if (parts.length < 2) { if (parts.length) node(parts[0]); continue; }
      let says = ""; const last = parts.pop(), c = last.lastIndexOf(": ");
      if (c > 0) { says = last.slice(c + 2).trim(); parts.push(last.slice(0, c)); } else parts.push(last);
      for (let i = 0; i + 1 < parts.length; i++) edges.push({ a: node(parts[i]), b: node(parts[i + 1]), says: i + 2 === parts.length ? says : "" });
    }
    const all = [...nodes.values()]; if (!edges.length || all.length > 30 || edges.length > 60) return null;
    // which way is down: a line back to something above it is turned round for the layout
    const state = new Map(), out = (x) => edges.filter((e) => e.a === x);
    const walk = (x) => { state.set(x, 1); for (const e of out(x)) { if (state.get(e.b) === 1) e.back = true; else if (!state.has(e.b)) walk(e.b); } state.set(x, 2); };
    const starts = all.filter((x) => !edges.some((e) => e.b === x)); [...starts, ...all].forEach((x) => { if (!state.has(x)) walk(x); });
    const down = edges.filter((e) => e.a !== e.b).map((e) => ({ e, a: e.back ? e.b : e.a, b: e.back ? e.a : e.b }));
    all.forEach((x) => { x.row = 0; }); for (let k = 0, moved = true; moved && k <= all.length; k++) { moved = false; for (const d of down) if (d.b.row < d.a.row + 1) { d.b.row = d.a.row + 1; moved = true; } }
    // sizes
    const pen = document.createElement("canvas").getContext("2d"); pen.font = '12.5px "Segoe UI", system-ui, sans-serif';
    for (const x of all) {
      x.ls = [""]; for (const w of x.n.split(/\s+/)) { const t = (x.ls[x.ls.length - 1] + " " + w).trim(); if (pen.measureText(t).width > 138 && x.ls[x.ls.length - 1]) x.ls.push(w); else x.ls[x.ls.length - 1] = t; }
      x.w = Math.max(44, ...x.ls.map((t) => pen.measureText(t).width)) + 22; x.h = x.ls.length * 16 + 14;
    }
    // a line that passes a row keeps a lane free in it
    const rows = []; const put = (x) => { (rows[x.row] = rows[x.row] || []).push(x); }; all.forEach(put);
    for (const d of down) { d.way = [d.a]; for (let r = d.a.row + 1; r < d.b.row; r++) { const lane = { row: r, w: 16, h: 0, lane: true }; put(lane); d.way.push(lane); } d.way.push(d.b); }
    const near = new Map(); for (const d of down) for (let i = 0; i + 1 < d.way.length; i++) { const [p, q] = [d.way[i], d.way[i + 1]]; for (const [u, v] of [[p, q], [q, p]]) near.set(u, [...(near.get(u) || []), v]); }
    const gap = 20, mean = (x, r) => { const ns = (near.get(x) || []).filter((n) => r === undefined || n.row === r); return ns.length ? ns.reduce((a, n) => a + n.x, 0) / ns.length : x.x; };
    const settle = (row) => { let at = -Infinity; for (const x of row) { x.x = Math.max(x.x, at + x.w / 2); at = x.x + x.w / 2 + gap; } };
    rows.forEach((row) => { let at = 0; for (const x of row) { x.x = at + x.w / 2; at += x.w + gap; } });
    for (let k = 0; k < 8; k++) (k % 2 ? [...rows].reverse() : rows).forEach((row) => { const side = k % 2 ? 1 : -1; row.forEach((x) => { x.want = mean(x, x.row + side); }); if (k < 6) row.sort((a, b) => a.want - b.want); const mid = row.reduce((a, x) => a + x.want, 0) / row.length; row.forEach((x) => { x.x = x.want; }); settle(row); const now = row.reduce((a, x) => a + x.x, 0) / row.length; row.forEach((x) => { x.x += mid - now; }); });
    const least = Math.min(...rows.flat().map((x) => x.x - x.w / 2)), labels = edges.some((e) => e.says); let y = 2;
    rows.forEach((row) => { const h = Math.max(20, ...row.map((x) => x.h)); row.forEach((x) => { x.x += 4 - least; x.y = y + h / 2; }); y += h + (labels ? 54 : 32); });
    const W = Math.max(...rows.flat().map((x) => x.x + x.w / 2)) + (edges.some((e) => e.a === e.b) ? 28 : 4), H = y - (labels ? 54 : 32) + 4, id = "a" + Math.random().toString(36).slice(2, 8);
    const svg = V("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": edges.map((e) => `${e.a.n} leads to ${e.b.n}${e.says ? `, ${e.says}` : ""}`).join(". ") },
      V("defs", {}, V("marker", { id, viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" }, V("path", { d: "M0 0L8 4L0 8z", fill: "rgba(240,237,248,.7)" }))));
    const words = [], nth = (a, i) => a[i < 0 ? a.length + i : i]; let far = 0;
    for (const x of all) for (const [k, end, next] of [["from", 0, 1], ["to", -1, -2]]) {        // several lines at one box: side by side, in order
      const here = down.filter((d) => nth(d.way, end) === x).sort((p, q) => nth(p.way, next).x - nth(q.way, next).x || down.indexOf(p) - down.indexOf(q));
      here.forEach((d, i) => { d[k] = (i - (here.length - 1) / 2) * Math.min(34, (x.w - 22) / Math.max(1, here.length - 1)); });
    }
    const tell = (t, x, yy) => { const w = pen.measureText(t).width * 0.88 + 8; while (words.some((o) => Math.abs(o.x - x) < (o.w + w) / 2 && Math.abs(o.y - yy) < 15)) yy -= 15; words.push({ x, y: yy, w }); far = Math.max(far, x + w / 2); return V("g", { class: "m-says" }, V("rect", { x: x - w / 2, y: yy - 8, width: w, height: 16, rx: 3 }), V("text", { x, y: yy + 4, "text-anchor": "middle" }, t)); };
    const over = [];
    for (const d of down) {
      let p = ""; const way = d.way; for (let i = 0; i + 1 < way.length; i++) { const u = way[i], v = way[i + 1], ux = u.x + (u.lane ? 0 : d.from), vx = v.x + (v.lane ? 0 : d.to), y1 = u.y + u.h / 2, y2 = v.y - v.h / 2 - (v.lane ? 0 : d.e.back ? 0 : 1), m = (y1 + y2) / 2; p += `${i ? "" : `M${ux} ${y1}`}C${ux} ${m} ${vx} ${m} ${vx} ${y2}`; if (v.lane) p += `L${vx} ${v.y + v.h / 2}`; }
      svg.append(V("path", { class: "m-edge", d: p, [d.e.back ? "marker-start" : "marker-end"]: `url(#${id})`, ...(d.e.back ? { "stroke-dasharray": "5 4" } : {}) }));
      if (d.e.says) { const [u, v] = [way[0], way[1]], ux = u.x + d.from, vx = v.x + (v.lane ? 0 : d.to), y1 = u.y + u.h / 2, y2 = v.y - v.h / 2;
        const twin = down.some((o) => o !== d && o.a === d.a && o.b === d.b), side = twin ? Math.sign(d.from) * pen.measureText(d.e.says).width * 0.44 : 0;
        over.push(tell(d.e.says, ux + (vx - ux) * 0.62 + side, y1 + (y2 - y1) * 0.56)); }
    }
    for (const e of edges) if (e.a === e.b) { const x = e.a.x + e.a.w / 2; svg.append(V("path", { class: "m-edge", d: `M${x} ${e.a.y - 5}C${x + 26} ${e.a.y - 16} ${x + 26} ${e.a.y + 16} ${x + 2} ${e.a.y + 6}`, "marker-end": `url(#${id})` })); if (e.says) over.push(tell(e.says, x + 34, e.a.y)); }
    for (const x of all) svg.append(V("g", { class: "m-node" }, V("rect", { x: x.x - x.w / 2, y: x.y - x.h / 2, width: x.w, height: x.h, rx: 7 }), ...x.ls.map((t, i) => V("text", { x: x.x, y: x.y - ((x.ls.length - 1) * 16) / 2 + i * 16 + 4, "text-anchor": "middle" }, t))));
    svg.append(...over);
    const full = Math.max(W, far + 4); svg.setAttribute("width", full); svg.setAttribute("viewBox", `0 0 ${full} ${H}`);
    svg.style.cssText = `width:100%;height:auto;max-width:${full}px;min-width:${Math.round(full * 0.7)}px`;
    return E("div", "m-flow", svg);
  }

  async function copy(button, text) {
    let ok = true;
    try { await navigator.clipboard.writeText(text); } catch (e) {
      const t = E("textarea", "", text); t.style.cssText = "position:fixed;opacity:0"; document.body.append(t); t.select(); try { ok = document.execCommand("copy"); } catch (e2) { ok = false; } t.remove();
    }
    const was = button.textContent; button.textContent = ok ? "Copied" : "Couldn't copy"; setTimeout(() => { button.textContent = was; }, 1400);
  }
  /* A card's contents. One Chronos wrote itself (a command it wants to run, say) is shown exactly as it is. */
  function contents(card) {
    if (card.rich) return draw(card.rich);
    return E("pre", "", ...String(card.text || "").split(/(https?:\/\/[^\s<>"']+)/).flatMap((s, i) => (i % 2 ? link(s) : [s])));
  }
  function copier(card) { const b = E("button", "copycard", "Copy"); b.type = "button"; b.onclick = () => copy(b, card.paste || card.text || ""); return b; }

  /* Timers: "9:58" on anything that carries when it ends (data-ends), by Chronos's own clock, not this screen's. */
  let ahead = 0;
  function left(at) {
    const s = Math.max(0, Math.round(at - Date.now() / 1000 - ahead)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, two = (n) => String(n).padStart(2, "0");
    return h ? `${h}:${two(m)}:${two(s % 60)}` : `${m}:${two(s % 60)}`;
  }
  const count = () => document.querySelectorAll("[data-ends]").forEach((e) => { const t = left(+e.dataset.ends); if (e.textContent !== t) e.textContent = t; });
  setInterval(count, 250);
  const clock = (serverNow) => { const a = serverNow - Date.now() / 1000; if (serverNow && Math.abs(a - ahead) > 0.4) ahead = a; };
  const ticking = (r) => r.at && (r.kind === "timer" || r.kind === "focus");         // shown as a countdown
  /* What to call something that has just gone off, and its buttons: [when, label]. */
  const rang = (r) => ({ says: r.kind === "timer" ? r.text.charAt(0).toUpperCase() + r.text.slice(1) + ": done" : r.text, buttons: r.kind === "timer"
    ? [["1 minute", "+1 min"], ["5 minutes", "+5 min"], ["10 minutes", "+10 min"], ["done", "Done"]]
    : [["10 minutes", "10 min"], ["1 hour", "1 hour"], ["tomorrow", "Tomorrow"], ["done", "Done"]] });
  window.Cards = { draw, contents, copier, left, count, clock, ticking, rang };
})();
