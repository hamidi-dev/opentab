"""Render the self-contained HTML frontend from a web payload.

Navigation is hash-routed while tabs and overlays remain transient. The page
mirrors the TUI's dual-cost and session-scoped compare-model invariants. Payload
replacement runs last and escapes ``</`` so user text cannot collide with
template tokens or close the data script.
"""

from __future__ import annotations

import html
import json

from opentab.presentation import themes

_FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E"
    "%3Crect width='16' height='16' rx='3' fill='%237aa2f7'/%3E"
    "%3Ctext x='8' y='12.5' font-size='11' text-anchor='middle' font-family='monospace' "
    "font-weight='bold' fill='%231a1b26'%3E%24%3C/text%3E%3C/svg%3E"
)

_SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>__TITLE__</title>
<link rel="icon" href="__FAVICON__">
<style>__CSS__</style>
</head>
<body>
<header id="hdr">
  <div class="brand"><a href="#/">OpenTab</a><span class="sub">browse your AI spend</span></div>
  <div id="hchips" class="chips"></div>
  <div id="hright"></div>
</header>
<div id="app">
  <aside id="side"></aside>
  <section id="main">
    <nav id="tabbar"></nav>
    <div id="crumbs"></div>
    <div id="view"></div>
  </section>
</div>
<footer id="foot"><span id="hints"></span><span id="stamp"></span></footer>
<div id="home" hidden></div>
<div id="trends" hidden></div>
<div id="prices" hidden></div>
<div id="rangepick" hidden></div>
<div id="whatifpick" hidden></div>
<div id="tagpick" hidden role="dialog" aria-modal="true" aria-labelledby="tp-title"></div>
<div id="workpick" hidden role="dialog" aria-modal="true" aria-labelledby="wp-title"></div>
<div id="themepick" hidden></div>
<div id="homepick" hidden></div>
<div id="whats-new" hidden role="dialog" aria-modal="true" aria-labelledby="wn-title"></div>
<div id="startup-warning" hidden role="dialog" aria-modal="true" aria-labelledby="startup-warning-title"></div>
<div id="tip" hidden></div>
<script type="application/json" id="opentab-data">__PAYLOAD__</script>
<script>__JS__</script>
</body>
</html>
"""

_CSS = r"""
/* Defaults prevent an unthemed first paint; JS replaces these semantic roles. */
:root{
  --bg:#1a1b26; --bg-glow:#24283b; --panel:#1f2335; --panel2:#292e42;
  --line:#414868; --line2:#2a2e42; --axis:#545c7e;
  --ink:#c0caf5; --ink2:#a9b1d6; --mut:#565f89;
  --accent:#7aa2f7; --accent-bright:#9cb8ff; --good:#9ece6a; --bad:#f7768e;
  --scan:rgba(255,255,255,.014); --scrim:rgba(6,7,9,.72);
  --mono:ui-monospace,"SF Mono",Menlo,"Cascadia Code","JetBrains Mono",Consolas,"DejaVu Sans Mono",monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
html{scrollbar-color:var(--line) var(--bg)}
body{
  font-family:var(--mono);font-size:13px;line-height:1.5;color:var(--ink);
  background:radial-gradient(1100px 480px at 50% -120px,var(--bg-glow) 0%,var(--bg) 62%) fixed var(--bg);
  max-width:1560px;margin:0 auto;padding:16px 24px 30px;
}
body::after{content:"";position:fixed;inset:0;pointer-events:none;z-index:99;
  background:repeating-linear-gradient(0deg,var(--scan) 0 1px,transparent 1px 3px)}
a{color:var(--accent);text-decoration:none}
a:hover{color:var(--accent-bright);text-decoration:underline}

#hdr{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:4px 0 14px}
.brand{font-size:19px;font-weight:700;letter-spacing:.5px;white-space:nowrap}
.brand a{color:var(--ink)}
.brand a:hover{color:var(--accent-bright);text-decoration:none}
.brand .sub{color:var(--mut);font-size:12px;font-weight:400;margin-left:10px}
.chips{display:flex;gap:6px;flex-wrap:wrap;flex:1}
.chip{border:1px solid var(--line);border-radius:20px;padding:1px 10px;font-size:11px;color:var(--ink2);background:var(--panel)}
.chip b{color:var(--ink);font-weight:600}
.chip.demo{color:var(--accent);border-color:var(--accent)}
#hright{display:flex;align-items:center;justify-content:flex-end;gap:8px;margin-left:auto;flex-wrap:wrap}
.badge{font-size:10px;letter-spacing:.12em;text-transform:uppercase;border:1px solid;border-radius:3px;padding:2px 8px}
.badge.est{color:var(--accent);border-color:color-mix(in srgb,var(--accent) 55%,transparent);background:color-mix(in srgb,var(--accent) 9%,transparent)}
.badge.sub{color:var(--bad);border-color:color-mix(in srgb,var(--bad) 50%,transparent);background:color-mix(in srgb,var(--bad) 8%,transparent)}
.seg{display:flex;border:1px solid var(--line);border-radius:4px;overflow:hidden}
.seg button{font:inherit;font-size:11px;padding:3px 10px;border:0;background:var(--panel);color:var(--ink2);cursor:pointer}
.seg button.on{background:var(--accent);color:#141009;font-weight:700}
.seg button:not(.on):hover{color:var(--ink)}
.hbtn{font:inherit;font-size:11px;padding:3px 10px;border:1px solid var(--line);border-radius:4px;background:var(--panel);color:var(--ink2);cursor:pointer}
.hbtn:hover{color:var(--accent);border-color:var(--accent)}

#app{display:grid;grid-template-columns:302px minmax(0,1fr);gap:16px;align-items:start}
#side{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow-y:auto;
  scrollbar-width:thin;padding:2px 2px 2px 0}
#main{min-width:0}
@media (max-width:900px){
  #app{grid-template-columns:1fr}
  #side{position:static;max-height:none;display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0 12px}
}

.pane{position:relative;border:1px solid var(--line);border-radius:6px;background:var(--panel);
  padding:14px 14px 10px;margin:10px 0 16px}
.pane>h3{position:absolute;top:-9px;left:10px;background:var(--bg);padding:0 7px;
  font-size:11px;text-transform:uppercase;letter-spacing:.14em;color:var(--accent);font-weight:700}
.pane>h3::before{content:"\258d";color:var(--accent);margin-right:6px}
.pane.focus{border-color:color-mix(in srgb,var(--accent) 60%,transparent)}
.pane.focus>h3{color:var(--accent)}
.hint{color:var(--mut);font-size:12px}

.rows{margin:0 -6px}
.row{display:flex;align-items:baseline;gap:8px;padding:2px 8px;border-radius:3px;cursor:pointer;
  font-size:12.5px;white-space:nowrap}
.row:hover{background:var(--panel2)}
.row.sel{background:color-mix(in srgb,var(--accent) 14%,transparent);box-shadow:inset 2px 0 var(--accent)}
.row .lab{flex:1 1 auto;overflow:hidden;text-overflow:ellipsis;color:var(--ink)}
.row.sel .lab{color:var(--accent-bright)}
.row .n{color:var(--mut);font-size:11px}
.row .cost{color:var(--good)}
.row .cost.zero{color:var(--mut)}
.row .tb{color:var(--accent);opacity:.9;white-space:pre;font-size:11px}
.mode{display:flex;gap:0;margin:0 0 12px;border:1px solid var(--line);border-radius:6px;
  overflow:hidden;background:var(--panel)}
.mode button{flex:1;font:inherit;font-size:11px;padding:5px 0;border:0;
  border-left:1px solid var(--line);background:transparent;color:var(--ink2);cursor:pointer;
  transition:background .12s,color .12s}
.mode button:first-child{border-left:0}
.mode button:not(.on):hover{background:var(--panel2);color:var(--ink)}
.mode button.on{background:var(--accent);color:var(--bg);font-weight:700}

#tabbar{display:flex;gap:6px;flex-wrap:wrap;align-items:center;justify-content:center;
  padding:2px;margin:12px 0 14px}
#tabbar button{font:inherit;font-size:12px;padding:5px 16px;border:1px solid var(--line);
  border-radius:20px;background:var(--panel2);color:var(--ink2);cursor:pointer;
  transition:background .13s,color .13s,border-color .13s,box-shadow .13s,transform .13s}
#tabbar button:not(.on):hover{color:var(--ink);border-color:var(--accent);
  background:color-mix(in srgb,var(--accent) 13%,var(--panel2));transform:translateY(-1px)}
#tabbar button.on{background:var(--accent);color:var(--bg);border-color:var(--accent);
  font-weight:700;box-shadow:0 3px 12px color-mix(in srgb,var(--accent) 38%,transparent)}
#tabbar button.ld{opacity:.5;font-style:italic;animation:tabpulse 1.2s ease-in-out infinite}
@keyframes tabpulse{50%{opacity:.85}}

#crumbs{padding:0 2px 10px;color:var(--mut);min-height:16px;font-size:12px}
#crumbs .sep{margin:0 7px;color:var(--line)}
#crumbs .here{color:var(--ink)}
#foot{display:flex;gap:14px;flex-wrap:wrap;justify-content:space-between;margin-top:18px;
  padding-top:12px;border-top:1px solid var(--line2);color:var(--mut);font-size:11px}
#foot kbd{border:1px solid var(--line);border-bottom-width:2px;border-radius:3px;padding:0 5px;
  font-family:inherit;font-size:10.5px;color:var(--ink2);background:var(--panel);margin-right:2px}

button.showall{display:block;width:100%;font:inherit;font-size:11px;margin-top:6px;
  padding:5px;border:1px dashed var(--line);border-radius:4px;background:none;
  color:var(--mut);cursor:pointer}
button.showall:hover{color:var(--accent);border-color:var(--accent)}

.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:10px 0 16px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 14px}
.tile .k{font-size:10px;text-transform:uppercase;letter-spacing:.14em;color:var(--mut)}
.tile .v{font-size:22px;font-weight:700;margin-top:2px;color:var(--ink)}
.tile .v.money{color:var(--good)}
.tile .n{font-size:11px;color:var(--mut)}
.sbar{margin:2px 0 14px}
.sbar .lbl{display:flex;justify-content:space-between;font-size:11px;color:var(--mut);margin-bottom:5px}
.sbar .track{display:flex;gap:2px;height:32px;border-radius:4px;overflow:hidden}
.sbar .seg{display:flex;align-items:center;justify-content:center;min-width:0;overflow:hidden;
  white-space:nowrap;font-size:11px;font-weight:700}
.tk-legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:11.5px;color:var(--ink2)}
.tk-legend span{display:flex;align-items:center;gap:6px}
.tk-legend i{width:10px;height:10px;border-radius:2px;flex:none}
.lgd{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:7px;vertical-align:-1px}
.flame{margin:2px 0 12px}
.flame .lbl{display:flex;justify-content:space-between;font-size:11px;color:var(--mut);margin-bottom:5px}
.flame .track{display:flex;gap:1px;height:38px;border-radius:4px;overflow:hidden}
.flame .names{display:flex;gap:1px;margin-top:3px}
.flame .names > div{min-width:0;overflow:hidden;white-space:nowrap;font-size:11px;
  font-weight:600;padding-right:4px}
.flame .seg{display:flex;align-items:center;justify-content:center;min-width:0;overflow:hidden;
  white-space:nowrap;font-size:11px;font-weight:700;padding:0 2px}
.flame-head{font-size:12.5px;color:var(--ink2);margin:0 0 10px}
.flame-head b{color:var(--ink)}
.money{display:flex;flex-wrap:wrap;gap:14px 28px;align-items:center;margin:8px 0 2px}
.money-legend{display:flex;gap:14px;font-size:11px;color:var(--mut);margin-bottom:8px}
.money-legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.money-legend .lg-root{background:var(--accent)}
.money-legend .lg-sub{background:var(--good)}
.money-stats{flex:1;min-width:200px;display:grid;grid-template-columns:1fr auto;gap:3px 18px;font-size:13px}
.money-stats .ms-k{color:var(--mut)}
.money-stats .ms-v{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink)}
.money-stats .ms-v.money{color:var(--good)}
.wi-rows{display:grid;grid-template-columns:1fr auto;gap:4px 18px;margin-top:12px;padding-top:11px;
  border-top:1px solid color-mix(in srgb,var(--accent) 45%,var(--line));font-size:13px}
.wi-rows .wi-k{color:var(--accent);font-weight:600}
.wi-rows .wi-v{text-align:right;font-variant-numeric:tabular-nums;color:var(--accent);font-weight:700}
.wi-rows .wi-v.wi-up{color:var(--bad)} .wi-rows .wi-v.wi-down{color:var(--good)}

.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--mut);font-weight:600;
  text-align:left;padding:4px 10px;border-bottom:1px solid var(--line);cursor:pointer;user-select:none;white-space:nowrap}
th:hover{color:var(--ink2)}
th.sorted{color:var(--accent)}
td{padding:4.5px 10px;border-bottom:1px solid var(--line2);white-space:nowrap;vertical-align:baseline}
tr:last-child td{border-bottom:0}
th.r,td.r{text-align:right}
tfoot td{border-top:2px solid var(--line);border-bottom:0;font-weight:700;padding-top:7px;padding-bottom:6px}
td.grow{white-space:normal;overflow-wrap:anywhere;min-width:160px}
tbody tr.rowlink{cursor:pointer}
tbody tr.rowlink:hover{background:var(--panel2)}
tbody tr.rowlink:hover td:first-child{box-shadow:inset 2px 0 var(--accent)}
tbody tr.rowlink:focus{outline:2px solid var(--accent);outline-offset:-2px;background:var(--panel2)}
.token-cell{vertical-align:top}
.token-details{width:max-content;max-width:20rem;margin-left:auto;text-align:left;color:var(--ink)}
.token-details summary{cursor:pointer;color:var(--accent);text-align:right;list-style-position:inside}
.token-details[open] summary{margin-bottom:7px}
.token-breakdown{min-width:0;white-space:normal}
.token-details .token-breakdown{width:min(20rem,calc(100vw - 96px))}
.prompt-token-breakdown{margin:14px 0}
.prompt-token-breakdown .token-breakdown{max-width:40rem}
.token-breakdown .sbar{margin:0 0 7px}
.token-breakdown .track{height:12px;gap:1px}
.token-breakdown table{font-size:11px}
.token-breakdown th,.token-breakdown td{padding:2px 5px}
.token-breakdown td{white-space:normal}
.token-mismatch{margin-top:6px;color:var(--bad);font-size:10.5px;line-height:1.35}
.execution-detail .meta{grid-template-columns:auto minmax(0,1fr);margin:14px 0}
.execution-title{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.m{color:var(--good)}
.m-zero{color:var(--bad)}
.mut{color:var(--mut)}
.dim{color:var(--ink2)}
.bar{display:inline-block;width:86px;height:7px;border-radius:2px;background:var(--line2);
  vertical-align:baseline;margin-left:8px;position:relative;overflow:hidden}
.bar i{position:absolute;inset:0;right:auto;width:var(--w);background:var(--accent);border-radius:2px}
input.filter{font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);
  border-radius:4px;padding:4px 10px;width:260px;max-width:100%;margin-bottom:10px}
input.filter:focus{outline:none;border-color:var(--accent)}
.fbox{position:relative;display:inline-block;max-width:100%}
.tsug{position:absolute;left:0;top:calc(100% - 8px);z-index:20;min-width:100%;max-width:min(560px,92vw);
  display:grid;gap:1px;padding:4px;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 6px 18px var(--scrim)}
.tsug button{display:grid;grid-template-columns:minmax(8em,1fr) 7.5em 7.5em 7em;gap:12px;align-items:baseline;
  font:inherit;font-size:12px;text-align:left;padding:4px 8px;border:0;border-radius:4px;background:none;color:var(--ink);cursor:pointer;white-space:nowrap}
.tsug button>span:first-child{overflow:hidden;text-overflow:ellipsis}
.tsug button>span+span{color:var(--ink2);text-align:right;font-variant-numeric:tabular-nums}
.tsug button.on,.tsug button:hover{background:var(--panel2)}
.tsug-more{font-size:11px;color:var(--mut);padding:2px 8px}
.ychips{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap}
.ychips button{font:inherit;font-size:11px;padding:2px 10px;border:1px solid var(--line);
  border-radius:4px;background:var(--panel);color:var(--ink2);cursor:pointer}
.ychips button.on{border-color:var(--accent);color:var(--accent)}

.chart{width:100%;height:auto;display:block}
.chart text{font-family:var(--mono)}
.bargroup{cursor:pointer}
.bargroup rect.hit{fill:transparent}
.bargroup:hover path{fill:var(--accent-bright)}
.cal-wrap{overflow-x:auto}
.cal-legend{display:flex;align-items:center;gap:4px;color:var(--mut);font-size:11px;margin-top:8px}
.cal-legend span{width:11px;height:11px;border-radius:2px;display:inline-block}

.tool-map-wrap{margin:2px 0 18px}
.tool-map-head{display:flex;justify-content:space-between;gap:12px;align-items:baseline;
  margin:0 2px 6px;color:var(--ink2);font-size:12px}
.tool-map-head b{color:var(--ink);font-size:13px}
.trace-controls{display:flex;flex-direction:column;gap:12px;margin:16px 0}
.trace-nav,.trace-actions{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.trace-stepper{display:flex;align-items:center;border:1px solid var(--line);border-radius:6px;overflow:hidden;background:var(--panel2)}
.trace-stepper .hbtn{border:0;border-radius:0;padding:8px 12px;background:transparent;white-space:nowrap}
.trace-position{padding:0 12px;white-space:nowrap;color:var(--ink2);font-size:12px;border-inline:1px solid var(--line)}
.trace-position b{color:var(--ink)}
.trace-actions{border-top:1px solid var(--line);padding-top:10px}
.trace-call-nav{display:flex;gap:8px;flex-wrap:wrap}
.trace-call-nav .hbtn{color:var(--ink2)}
.trace-call-nav kbd{font-size:10px;margin-left:6px;color:var(--mut)}
@media(max-width:600px){.trace-stepper{width:100%}.trace-stepper .hbtn{flex:1;padding:9px 6px}.trace-position{padding:0 10px}}
.trace-text{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;margin:6px 0;tab-size:4}.trace-call,.trace-prose{border:1px solid var(--line);padding:12px;margin:12px 0;min-width:0}.trace-call.selected{border-color:var(--accent)}.trace-param{margin:6px 0}.trace-prose h3,.trace-call h3{overflow-wrap:anywhere}
.tool-map{position:relative;height:clamp(150px,18vw,220px);overflow:hidden;
  border-radius:6px;background:var(--panel2)}
.tool-tile{position:absolute;border:2px solid var(--panel);background-clip:padding-box;
  padding:9px 11px;overflow:hidden;display:flex;flex-direction:column;justify-content:flex-start;
  line-height:1.25;container-type:size;font:inherit;text-align:left;color:inherit}
.tool-tile.click{cursor:pointer}.tool-tile.click:hover,.tool-tile.click:focus-visible{filter:brightness(1.12);outline:2px solid var(--accent);outline-offset:-3px}
.tool-tile .tn{font-size:clamp(12px,2.3cqw,19px);font-weight:800;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.tool-tile .tv{font-size:clamp(10px,1.7cqw,14px);margin-top:3px;white-space:nowrap;opacity:.9}
.tool-tile .tr{font-size:clamp(10px,1.6cqw,13px);margin-top:2px;white-space:nowrap;opacity:.75;
  font-weight:600}
.tool-tile.tiny{padding:2px}
.tool-table{margin-top:2px}
.tool-ranks{display:grid;grid-template-columns:minmax(0,3fr) minmax(260px,2fr);gap:16px;margin-top:4px}
.tool-ranks > .pane{min-width:0}
.sum-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);gap:16px;align-items:start;margin-top:4px}
.sum-grid > .pane{min-width:0;margin-bottom:6px}
.sum-table{margin-top:6px}.sum-table td{padding:6px 10px}.sum-table tr:last-child td{border-bottom:0}
td.sum-total{font-weight:700}
.sum-note{margin-top:8px;padding-top:8px;border-top:1px solid var(--line2)}
.tool-detail-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px}
.tool-detail-head .hbtn{margin-left:auto}.tool-detail-note{margin:8px 0 12px}
.tool-call-table table{table-layout:auto}.tool-call-table td.grow{min-width:150px;white-space:normal;overflow-wrap:anywhere}
.tool-owner{background:color-mix(in srgb,var(--accent) 16%,transparent);box-shadow:inset 3px 0 var(--accent)}
.tool-owner:focus{outline:2px solid var(--accent);outline-offset:-2px}
@media (max-width:1100px){.sum-grid{grid-template-columns:minmax(0,1fr)}}
@media (max-width:760px){.tool-ranks{grid-template-columns:minmax(0,1fr)}.tool-detail-head .hbtn{margin-left:0}.tool-call-table td.grow{min-width:180px}}
@media (max-width:600px){.tool-map{height:170px}.tool-map-head{align-items:flex-start;flex-direction:column;gap:1px}}

tr.prompt-row td{color:var(--accent);padding-top:9px;font-weight:600}
tr.prompt-row td:first-child{white-space:normal;overflow-wrap:anywhere}
tr.prompt-row.rowlink{cursor:pointer}
tr.prompt-full-row td{padding:2px 10px 8px 22px}
.prompt-full{white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ink2);
  font-size:11.5px;border-left:2px solid var(--line);padding-left:10px}
td.indent{color:var(--ink2)}
tr.compact-row td{color:var(--accent);font-size:11.5px;padding-top:5px;
  border-top:1px dashed color-mix(in srgb, var(--accent) 45%, transparent)}
tr.expiry-row td{color:var(--bad);font-size:11.5px;padding-top:5px;
  border-top:1px dashed color-mix(in srgb, var(--bad) 45%, transparent)}
tr.nested td{padding-left:46px}
.turn-strip{margin:2px 0 14px;padding:8px 10px 5px;border:1px solid var(--line2);
  border-radius:5px;background:color-mix(in srgb,var(--panel2) 55%,transparent);overflow:hidden}
.turn-strip svg{display:block;width:100%;height:auto;min-height:82px}
.turn-strip .turn-point{cursor:crosshair}
.turn-strip .turn-point:hover rect:not(.hit){filter:brightness(1.25)}
@media (max-width:600px){.turn-strip{padding:6px 4px 3px}.turn-strip svg{min-height:96px}}

#tip{position:fixed;z-index:100;pointer-events:none;background:var(--panel2);border:1px solid var(--line);
  border-radius:4px;padding:5px 10px;font-size:11.5px;color:var(--ink);white-space:pre-line;
  box-shadow:0 4px 16px rgba(0,0,0,.5);max-width:320px}

/* Home is the first tab of the explorer: it takes the explorer's place under its header. */
#home{display:flex;justify-content:center;padding:0 0 18px}
#home[hidden]{display:none}
body.on-home #app,body.on-home #foot{display:none}
.hm-panel{width:100%;max-width:1280px}
.hm-tabs{max-width:520px;margin:0 0 4px}
.hm-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}
.hm-flow{display:flex;gap:12px;margin-top:12px}
.hm-flow > .hm-tile{min-width:0}
@media (max-width:900px){.hm-flow{flex-direction:column}}
.hm-panel > .hm-top ~ .hm-top{margin-top:12px}
.hm-lane .hm-name{width:220px;flex:none}
.hm-track{position:relative;flex:1;height:14px;min-width:120px}
.hm-track .w{position:absolute;top:5px;height:4px;min-width:2px;background:var(--accent);border-radius:2px}
.hm-track .i{position:absolute;top:7px;height:1px;background:var(--ink2);opacity:.5}
.hm-track .p{position:absolute;top:0;font-size:9px;line-height:14px;color:var(--ink);transform:translateX(-50%)}
.hm-track .l{position:absolute;right:-3px;top:3px;width:8px;height:8px;border-radius:50%;background:var(--accent)}
.hm-lane-axis{display:flex;gap:12px;padding:0 6px;font-size:11px;color:var(--ink2)}
.hm-lane-axis .hm-track span{position:absolute;transform:translateX(-50%)}
.hm-lane-axis .hm-track span.now{right:0;transform:none}
.hm-spark{color:var(--accent);letter-spacing:-1px}
.hm-spark.hot{color:var(--bad, #e5534b)}
.hm-top{display:grid;grid-template-columns:1fr 340px;gap:12px}
.hm-top.solo{grid-template-columns:1fr}
@media (max-width:900px){.hm-top{grid-template-columns:1fr}}
@media (max-width:900px){.hm-grid{grid-template-columns:1fr}}
.hm-tile{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 14px 12px}
.hm-tile h4{font-size:11.5px;text-transform:uppercase;letter-spacing:.12em;color:var(--ink2);margin:0 0 8px}
.hm-tile h4 b{color:var(--accent)}
.hm-tile.on{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}
.hm-tile.on h4{color:var(--accent)}
.hm-cell,.hm-plan{display:flex;align-items:center;gap:12px;padding:3px 6px;border-radius:4px;font-size:13px;white-space:nowrap}
.hm-cell{cursor:pointer}
.hm-live-list{display:grid;grid-template-columns:auto minmax(6ch,1fr) repeat(6,auto);column-gap:12px}
.hm-live-list>.hm-cell{display:grid;grid-template-columns:subgrid;grid-column:1/-1}
.hm-live-list>.hm-cell>.hm-num,.hm-live-list>.hm-cell>:last-child{text-align:right}
.hm-live-list{container-type:inline-size}
/* A narrow NOW keeps title, turns, cost, context and working/idle; the model and the
   turns-until-full estimate give way (the TUI drops columns at narrow widths too). */
@container (max-width:640px){.hm-live-opt{display:none}}
.hm-pulse{color:var(--accent);font-weight:600;animation:hm-pulse 1.6s ease-in-out infinite}  /* e layout, until first used */
@keyframes hm-pulse{50%{opacity:.35}}
@media (prefers-reduced-motion:reduce){.hm-pulse{animation:none}}
.hm-wrap{white-space:normal;min-width:0;overflow-wrap:anywhere}  /* Worth a look's alerts wrap in a narrow tile */
.hm-cell.on{background:var(--panel2);box-shadow:inset 2px 0 0 var(--accent)}
.hm-title{flex:1;overflow:hidden;text-overflow:ellipsis;color:var(--ink)}
.hm-machine .hm-title{min-width:0}
/* Columns shrink rather than clip, so the newest week and the last hour always show. */
.hm-heat{display:grid;grid-template-columns:30px;grid-template-rows:14px repeat(7,11px);grid-auto-flow:column;grid-auto-columns:minmax(3px,11px);gap:2px;margin:2px 6px 6px;font-size:10px;color:var(--ink2)}
.hm-heat.wide{grid-auto-columns:minmax(4px,1fr)}
.hm-heat span{white-space:nowrap;line-height:11px;overflow:visible}
.hm-heat i{display:block;border-radius:2px}
.hm-label{flex:none;width:118px;overflow:hidden;text-overflow:ellipsis}
.hm-avg-head{align-items:baseline}
.hm-month{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin:2px 6px 8px}
.hm-month .hd{font-size:10.5px;color:var(--ink2);text-align:center}
.hm-month i{display:flex;flex-direction:column;align-items:center;justify-content:center;font-style:normal;min-height:26px;border-radius:4px;background:var(--panel2);color:var(--ink);cursor:pointer}
.hm-month.wide i{min-height:40px}
.hm-month i b{font-size:12px;font-weight:600}
.hm-month i small{font-size:10px;opacity:.85}
.hm-month i.pad{visibility:hidden}
.hm-month i.future{background:none;color:var(--ink2);opacity:.45;cursor:default}
.hm-month i.idle{color:var(--ink2)}
.hm-month i.today{box-shadow:0 0 0 2px var(--accent)}
.hm-avg-big{font-size:24px;font-weight:700;color:var(--accent);font-variant-numeric:tabular-nums}
.hm-avg-days{display:flex;align-items:flex-end;gap:10px;padding:4px 6px 10px;font-size:11.5px}
.hm-avg-spark{display:flex;align-items:flex-end;gap:2px;height:30px;flex:1;min-width:0}
.hm-avg-spark i{flex:1;min-width:2px;background:var(--accent);border-radius:1px;opacity:.85}
.hm-avg-spark i.idle{height:2px;background:var(--ink2);opacity:.35}
.hm-avg-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px 16px;width:100%;white-space:normal}
.hm-avg-grid.wide{grid-template-columns:repeat(4,1fr)}
.hm-avg-grid div{display:flex;flex-direction:column;gap:2px}
.hm-avg-grid span{font-size:11px}
.hm-avg-grid b{font-size:16px;font-variant-numeric:tabular-nums;color:var(--ink)}
.hm-avg-note{padding:6px 6px 0;font-size:11.5px}
.hm-cols .hm-num{min-width:0;flex:1 1 0}
.hm-heat i[data-day]{cursor:pointer}
.hm-machine .hm-dim{flex:none}
.hm-name{width:40%;overflow:hidden;text-overflow:ellipsis}
.hm-num{font-variant-numeric:tabular-nums;color:var(--ink);min-width:78px;text-align:right}
.hm-dim{color:var(--ink2)}
.hm-sel{color:var(--accent);font-weight:700}
.hm-alert{color:var(--bad, #e5534b);font-weight:700}
.hm-dot{color:var(--accent)}
.hm-plan b{min-width:56px;color:var(--ink)}
.hm-meter{display:inline-block;flex:1;min-width:60px;max-width:220px;height:9px;background:var(--bg);border-radius:2px;overflow:hidden}
.hm-meter i{display:block;height:100%;background:var(--accent)}
.hm-meter.warn i{background:var(--warn, #c98500)}
.hm-meter.hot i{background:var(--bad, #e5534b)}
.hm-meter.stale i{background:var(--ink2);opacity:.6}
.hm-ctx{display:flex;align-items:center;gap:4px;min-width:170px}
.hm-bars{position:relative;display:flex;align-items:flex-end;gap:2px;height:120px;padding:14px 52px 2px 0}
.hm-zoom .hm-bars{height:max(120px,calc(100vh - 330px))}
.hm-zoom .hm-name{width:auto;flex:0 1 48ch}
.hm-bars i{position:relative;flex:1;background:var(--accent);opacity:.75;border-radius:1px 1px 0 0;cursor:pointer}
.hm-bars i b{position:absolute;bottom:100%;left:50%;transform:translateX(-50%);font:10px/1.3 var(--mono,monospace);color:var(--ink2);white-space:nowrap;pointer-events:none}
.hm-bars i.on b{color:var(--ink);font-weight:700}
.hm-scale{position:absolute;right:0;font-size:10px;color:var(--ink2);transform:translateY(-50%);pointer-events:none}
.hm-bars i.on{opacity:1;outline:1px solid var(--ink)}
.hm-bars u{position:absolute;left:0;right:52px;border-top:1px dashed var(--ink2);pointer-events:none}
.hm-axis{display:flex;justify-content:space-between;color:var(--ink2);font-size:11px;margin:2px 0 6px}
.hm-hint{color:var(--ink2);font-size:12px;margin-top:10px;min-height:1.2em}
#trends{position:fixed;inset:0;z-index:200;background:var(--scrim);
  display:flex;align-items:flex-start;justify-content:center;padding:26px 20px;overflow-y:auto}
#trends[hidden]{display:none}
.tr-panel{position:relative;width:100%;max-width:1180px;background:var(--panel);
  border:1px solid var(--line);border-radius:8px;padding:16px 18px 20px;box-shadow:0 10px 40px rgba(0,0,0,.6);
  animation:rise .18s ease both}
@keyframes rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.tr-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:14px}
.tr-head h3{font-size:12px;text-transform:uppercase;letter-spacing:.14em;color:var(--ink)}
.tr-head h3::before{content:"\258d";color:var(--accent);margin-right:7px}
.tr-tabs{display:flex;gap:2px;flex-wrap:wrap;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:3px}
.tr-tabs button{font:inherit;font-size:12px;padding:3px 12px;border:0;border-radius:4px;background:none;color:var(--ink2);cursor:pointer}
.tr-tabs button.on{background:var(--accent);color:#141009;font-weight:700}
.tr-tabs button:not(.on):hover{color:var(--ink)}
.tr-close{margin-left:auto;font:inherit;font-size:12px;padding:3px 11px;border:1px solid var(--line);border-radius:4px;
  background:var(--bg);color:var(--ink2);cursor:pointer}
.tr-close:hover{color:var(--accent);border-color:var(--accent)}
.tr-nav{display:flex;align-items:center;gap:10px;margin-bottom:8px;color:var(--ink2);font-size:12.5px}
.tr-nav button{font:inherit;font-size:13px;line-height:1;padding:2px 9px;border:1px solid var(--line);border-radius:4px;
  background:var(--panel2);color:var(--ink2);cursor:pointer}
.tr-nav button:hover:not(:disabled){color:var(--accent);border-color:var(--accent)}
.tr-nav button:disabled{opacity:.35;cursor:default}
.tr-nav .lbl{color:var(--ink);font-weight:600}
.tr-nav .pos{color:var(--mut);font-size:11px}
.tr-chart{width:100%;height:auto;display:block}
.tr-chart text{font-family:var(--mono)}
.tr-chart .bg{cursor:pointer}
.tr-chart .bg rect.hit{fill:transparent}
.tr-chart .bg:hover path{fill:var(--accent-bright)}
.tr-summary{display:flex;gap:22px;flex-wrap:wrap;color:var(--ink2);font-size:12px;margin-top:6px}
.tr-summary b{color:var(--ink)}
.tr-note{color:var(--mut);font-size:11px;margin-top:4px}
.rank{width:100%;font-size:12.5px;border-collapse:collapse}
.rank th{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--mut);font-weight:600;text-align:right;padding:3px 8px;cursor:default}
.rank th.l{text-align:left}
.rank th.st{cursor:pointer}
.rank th.st:hover{color:var(--ink2)}
.rank th.sorted{color:var(--accent)}
.rank td{padding:4px 8px;white-space:nowrap;text-align:right;border-bottom:1px solid var(--line2)}
.rank td.l{text-align:left;white-space:normal;overflow-wrap:anywhere}
.rank tr:last-child td{border-bottom:0}
.rank .hb{position:relative;width:100%;min-width:120px;height:14px;background:var(--line2);border-radius:2px;overflow:hidden}
.rank .hb i{position:absolute;inset:0;right:auto;width:var(--w);background:var(--accent);border-radius:2px}
.rank td.bar{width:38%}

#prices,#rangepick{position:fixed;inset:0;z-index:200;background:var(--scrim);
  display:flex;align-items:flex-start;justify-content:center;padding:26px 20px;overflow-y:auto}
#prices[hidden],#rangepick[hidden]{display:none}
.pr-intro{color:var(--ink2);font-size:12px;margin:2px 0 12px;line-height:1.5}
.pr-views{display:flex;gap:2px;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:3px}
.pr-views button{font:inherit;font-size:12px;padding:3px 12px;border:0;border-radius:4px;background:none;color:var(--ink2);cursor:pointer}
.pr-views button.on{background:var(--accent);color:#141009;font-weight:700}
.pr-views button:not(.on):hover{color:var(--ink)}
#pr-filter{font:inherit;font-size:12px;background:var(--bg);color:var(--ink);border:1px solid var(--line);
  border-radius:6px;padding:5px 10px;width:150px;outline:none}
#pr-filter:focus{border-color:var(--accent)}
.pin{cursor:pointer;color:var(--mut);margin-right:7px;user-select:none}
.pin.on{color:var(--accent)}
.pin:hover{color:var(--ink)}
table.prices{width:100%;border-collapse:collapse;font-size:12.5px}
table.prices th{font-size:10px;text-transform:uppercase;letter-spacing:.08em;color:var(--mut);font-weight:600;
  text-align:right;padding:4px 9px;border-bottom:1px solid var(--line);cursor:pointer;user-select:none;white-space:nowrap}
table.prices th.l{text-align:left}
table.prices th:hover{color:var(--ink2)}
table.prices th.sorted{color:var(--accent)}
table.prices td{padding:4px 9px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--line2);font-variant-numeric:tabular-nums}
table.prices td.l{text-align:left;white-space:normal;overflow-wrap:anywhere}
table.prices tr:last-child td{border-bottom:0}
table.prices tr.grp td{color:var(--accent);font-weight:600;padding-top:9px;border-bottom:0}
table.prices tr.pr-row{cursor:pointer}
table.prices tr.pr-row:hover td,table.prices tr.pr-row.open td{background:var(--line2)}
table.prices tr.pr-card td{text-align:left;white-space:normal;padding:6px 9px 10px 32px}
table.prices tr.pr-card dl{display:grid;grid-template-columns:max-content 1fr;gap:3px 14px;margin:0;font-size:12px}
table.prices tr.pr-card dt{color:var(--mut)}
table.prices tr.pr-card dd{margin:0;color:var(--ink2)}
table.prices .tag{color:var(--mut);font-size:11px;margin-left:7px}
.pr-use{display:inline-flex;align-items:center;gap:6px;justify-content:flex-end}
.pr-use .hb{position:relative;width:64px;height:8px;background:var(--line2);border-radius:2px;overflow:hidden;display:inline-block}
.pr-use .hb i{position:absolute;inset:0;right:auto;width:var(--w);background:var(--accent);border-radius:2px}
.rp-panel{max-width:520px}
.wi-panel{max-width:760px}
.rp-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px;margin:6px 0 14px}
.rp-grid button{font:inherit;font-size:12px;padding:7px 6px;border:1px solid var(--line);border-radius:5px;background:var(--panel2);color:var(--ink);cursor:pointer}
.rp-grid button.on{border-color:var(--accent);color:var(--accent)}
.rp-grid button:hover{border-color:var(--accent)}
.rp-custom{display:flex;align-items:center;gap:8px;flex-wrap:wrap;border-top:1px solid var(--line2);padding-top:12px;color:var(--ink2);font-size:12px}
.rp-custom input{font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:4px;padding:4px 8px}
.rp-custom input:focus{outline:none;border-color:var(--accent)}
.rp-custom button{font:inherit;font-size:12px;padding:4px 12px;border:1px solid var(--accent);border-radius:4px;background:var(--accent);color:#141009;font-weight:700;cursor:pointer}
.chip.click{cursor:pointer}
.chip.click:hover{border-color:var(--accent);color:var(--ink)}
#whatifpick{position:fixed;inset:0;z-index:200;background:var(--scrim);display:flex;align-items:flex-start;justify-content:center;padding:26px 20px;overflow-y:auto}
#whatifpick[hidden]{display:none}
#tagpick,#workpick{position:fixed;inset:0;z-index:210;background:var(--scrim);display:flex;align-items:flex-start;justify-content:center;padding:26px 20px;overflow-y:auto}
#tagpick[hidden],#workpick[hidden]{display:none}
#view .wstate{font-weight:700;letter-spacing:.02em}
#view .wstate.unknown{color:var(--bad)}
#workpick textarea{width:100%;min-height:90px;white-space:pre-wrap;overflow-wrap:anywhere}
#view .tagbar select,#workpick select{max-width:100%;min-width:0;text-overflow:ellipsis}
#view label.tagbar{display:inline-flex;max-width:100%;align-items:center;gap:4px}
.tp-panel{max-width:520px}
.tp-search{font:inherit;font-size:12.5px;width:100%;box-sizing:border-box;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:6px 10px;outline:none}
.tp-search:focus{border-color:var(--accent)}
.tp-list{display:grid;gap:2px;margin:10px 0;max-height:46vh;overflow-y:auto}
.tp-row{display:flex;align-items:center;gap:9px;font-size:12.5px;padding:4px 8px;border-radius:5px;cursor:pointer;color:var(--ink)}
.tp-row:hover{background:var(--panel2)}
.tp-row .n{margin-left:auto;color:var(--mut);font-variant-numeric:tabular-nums}
.tp-create{font:inherit;font-size:12.5px;text-align:left;padding:4px 8px;border:1px dashed var(--line);border-radius:5px;background:none;color:var(--accent);cursor:pointer}
.tp-foot{display:flex;align-items:center;gap:8px;flex-wrap:wrap;border-top:1px solid var(--line2);padding-top:10px}
.tp-foot .primary{border-color:var(--accent);background:var(--accent);color:#141009;font-weight:700}
.tp-msg{font-size:12px;margin:6px 0;color:var(--bad)}
.tp-note{font-size:12px;color:var(--ink2);margin:4px 0}
.tag{display:inline-block;font:inherit;font-size:10.5px;line-height:1.5;padding:0 7px;margin-left:6px;border:1px solid var(--line);border-radius:10px;background:var(--panel);color:var(--ink2);white-space:nowrap;max-width:14em;overflow:hidden;text-overflow:ellipsis;vertical-align:middle;cursor:pointer}
.tag:hover,.tag:focus-visible{border-color:var(--accent);color:var(--ink);outline:none}
.tag.add{color:var(--mut);border-style:dashed}
.tagbar{display:inline-flex;gap:6px;align-items:center;margin-left:8px}
.wi-list{display:grid;gap:4px;margin-top:6px;max-height:54vh;overflow-y:auto}
.wi-row{display:flex;align-items:center;gap:10px;font:inherit;font-size:12.5px;padding:6px 11px;border:1px solid var(--line);
  border-radius:6px;background:var(--panel2);color:var(--ink);cursor:pointer;text-align:left}
.wi-row:hover{border-color:var(--accent)}
.wi-row.cur{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 14%,var(--panel2))}
.wi-row.on{color:var(--accent)}
.wi-row .wi-n{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wi-row .wi-t{color:var(--mut);font-size:11px;flex:none}
.wi-tier{display:flex;align-items:center;gap:8px;margin-top:10px}
.wi-tier .tr-note{margin-left:auto}
#wi-filter{font:inherit;font-size:12px;background:var(--bg);color:var(--ink);border:1px solid var(--line);
  border-radius:6px;padding:5px 10px;width:170px;outline:none;margin-left:auto}
#wi-filter:focus{border-color:var(--accent)}
.chip.wi{color:var(--accent);border-color:var(--accent);cursor:pointer}
.wi-up{color:var(--bad)}
.wi-down{color:var(--good)}
.wi-total{margin-top:10px;font-size:13px;color:var(--ink)}
.wi-total b{color:var(--accent)}

#themepick{position:fixed;inset:0;z-index:200;background:var(--scrim);display:flex;align-items:flex-start;justify-content:center;padding:26px 20px;overflow-y:auto}
#themepick[hidden]{display:none}
/* Home's e picker sits beside Home, not over it: the grid behind previews the draft. */
#homepick{position:fixed;top:64px;right:18px;z-index:200;width:min(560px,calc(100vw - 36px));max-height:calc(100vh - 90px);overflow-y:auto}
#homepick[hidden]{display:none}
.hp-row{display:flex;align-items:center;gap:8px;padding:3px 6px;border-radius:5px;font-size:12.5px;cursor:pointer;color:var(--ink)}
.hp-row.on{background:var(--panel2);box-shadow:inset 2px 0 0 var(--accent)}
.hp-row .hp-label{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.hp-row.off .hp-label{color:var(--mut)}
.hp-row button{flex:none;font:inherit;font-size:11.5px;background:none;border:1px solid var(--line);border-radius:4px;color:var(--ink2);padding:0 6px;cursor:pointer}
.hp-row button:disabled{opacity:.35;cursor:default}
.hp-size{min-width:52px;text-align:center;color:var(--ink2)}
.hp-err{color:var(--bad, #e5534b);font-size:12px;margin:6px 0 0}
.th-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:4px}
@media (max-width:520px){.th-grid{grid-template-columns:1fr}}
.th-row{display:flex;align-items:center;gap:10px;font:inherit;font-size:12.5px;padding:8px 11px;border:1px solid var(--line);border-radius:6px;background:var(--panel2);color:var(--ink);cursor:pointer;text-align:left}
.th-row:hover{border-color:var(--accent)}
.th-row.on{border-color:var(--accent);color:var(--accent)}
.th-sw{display:inline-flex;gap:3px;flex:none}
.th-sw i{width:13px;height:13px;border-radius:3px;display:inline-block;box-shadow:inset 0 0 0 1px rgba(128,128,128,.25)}
.th-name{flex:1;overflow:hidden;text-overflow:ellipsis}
.th-mode{color:var(--mut);font-size:9.5px;text-transform:uppercase;letter-spacing:.1em;flex:none}

#startup-warning{position:fixed;inset:0;z-index:300;background:var(--scrim);display:flex;
  align-items:center;justify-content:center;padding:24px;overflow-y:auto}
#startup-warning[hidden]{display:none}
.sw-panel{width:min(680px,100%);text-align:center;background:var(--panel);border:2px solid var(--bad);
  border-radius:10px;padding:28px 32px 26px;box-shadow:0 16px 60px rgba(0,0,0,.7),
  0 0 34px color-mix(in srgb,var(--bad) 24%,transparent);animation:rise .18s ease both}
.sw-risk{display:inline-block;padding:3px 12px;margin-bottom:14px;border-radius:3px;background:var(--bad);
  color:var(--bg);font-size:10px;font-weight:800;letter-spacing:.18em;text-transform:uppercase}
.sw-panel h2{color:var(--bad);font-size:16px;line-height:1.3;margin-bottom:12px;text-transform:uppercase;
  letter-spacing:.06em}
.sw-head{color:var(--ink);font-size:14px;font-weight:700;margin-bottom:16px}
.sw-body{color:var(--ink2);font-size:12.5px}
.sw-body p{overflow-wrap:anywhere}
.sw-gap{height:12px}
.sw-continue{font:inherit;font-size:12px;font-weight:700;margin-top:22px;padding:8px 18px;border:1px solid var(--bad);
  border-radius:5px;background:var(--bad);color:var(--bg);cursor:pointer}
.sw-continue:hover{filter:brightness(1.08)}
.sw-key{display:block;color:var(--mut);font-size:10.5px;margin-top:9px}
@media (max-width:600px){.sw-panel{padding:24px 18px 22px}.sw-panel h2{font-size:14px}}

#whats-new{position:fixed;inset:0;z-index:250;background:var(--scrim);display:flex;
  align-items:center;justify-content:center;padding:24px}
#whats-new[hidden]{display:none}
.wn-panel{width:min(660px,100%);max-height:86vh;display:flex;flex-direction:column;
  background:var(--panel);border:1px solid var(--line);border-radius:4px;box-shadow:0 16px 56px rgba(0,0,0,.35)}
.wn-scroll{padding:22px 26px;overflow-y:auto;scrollbar-width:thin;overscroll-behavior:contain;min-height:0}
.wn-head{display:flex;flex:none;align-items:center;gap:12px;padding:17px 26px;border-bottom:1px solid var(--line)}
.wn-head h2{font-size:16px;color:var(--ink);margin:0}
.wn-version{color:var(--accent);font-size:12px}
.wn-nav{display:flex;align-items:center;justify-content:center;gap:8px;margin-left:auto}
.wn-nav button{font:inherit;font-size:10.5px;padding:4px 7px;border:1px solid var(--line);
  border-radius:4px;background:var(--bg);color:var(--ink2);cursor:pointer}
.wn-nav button:hover:not(:disabled),.wn-nav button:focus-visible{color:var(--accent);border-color:var(--accent);outline:none}
.wn-nav button:disabled{color:var(--mut);cursor:default;opacity:.45}.wn-position{color:var(--mut);font-size:10.5px;min-width:3ch;text-align:center}
.wn-head .wn-close{margin-left:auto}
.wn-close{flex:none;font:inherit;font-size:11px;padding:5px 9px;border:1px solid var(--line);
  border-radius:4px;background:var(--bg);color:var(--ink2);cursor:pointer}
.wn-close:hover,.wn-close:focus-visible{color:var(--accent);border-color:var(--accent);outline:none}
.wn-section+.wn-section{margin-top:22px}
.wn-section h3{display:flex;align-items:center;gap:12px;font-size:12px;font-weight:600;color:var(--accent);margin:0 0 9px}
.wn-section h3::after{content:'';height:1px;flex:1;background:var(--line2)}
.wn-section ul{padding-left:17px}
.wn-item{padding:3px 0 3px 2px;color:var(--ink2);line-height:1.6;overflow-wrap:anywhere}
.wn-item::marker{color:var(--mut)}
.wn-availability{font-size:10px;color:var(--mut);white-space:nowrap}
.wn-hint{color:var(--mut);font-size:11px;margin-top:2px}
.wn-foot{display:flex;flex:none;justify-content:space-between;gap:16px;align-items:center;padding:13px 26px;border-top:1px solid var(--line)}
.wn-foot .wn-nav{margin-left:0}
.wn-foot a{font-size:11px}.wn-keys{color:var(--mut);font-size:10.5px;text-align:right}
.wn-unavailable{color:var(--ink2)}
@media (max-width:600px){
  #hright{width:100%;justify-content:flex-start;margin-left:0}
  #whats-new{padding:12px}.wn-panel{max-height:92vh}.wn-scroll{padding:18px}
  .wn-head{padding:14px 18px;gap:9px;flex-wrap:wrap}.wn-head h2{font-size:14px}
  .wn-head .wn-nav{order:3;width:100%;margin-left:0}.wn-foot{padding:12px 18px;flex-wrap:wrap}.wn-keys{display:none}
  .wn-foot .wn-release{width:100%;text-align:center}.wn-foot .wn-nav{width:100%}
}

.meta{display:grid;grid-template-columns:auto 1fr;gap:2px 16px;font-size:12px;margin-bottom:2px}
.meta dt{color:var(--mut);text-transform:uppercase;font-size:10px;letter-spacing:.1em;padding-top:2px}
.meta dd{color:var(--ink2);overflow-wrap:anywhere}
h2.title{font-size:16px;margin:2px 0 12px;overflow-wrap:anywhere;font-weight:700;
  border-left:3px solid var(--accent);padding-left:11px;line-height:1.35}
"""

_JS = r"""
'use strict';
const DATA = JSON.parse(document.getElementById('opentab-data').textContent);
const META = DATA.meta;
// A queue: several harnesses can expire history at once. Shown one at a time.
let STARTUP_WARNINGS = (DATA.warnings || []).slice();
const WHATS_NEW = DATA.whatsNew || {};
let WHATS_NEW_OPEN = false;
let WHATS_NEW_RETURN = null;
let WHATS_NEW_INDEX = 0;
// Range filtering must not hide a directly linked session.
const ALL_W = DATA.workflows;
let W = ALL_W;
let RANGE = { kind: 'all', label: META.range };
let MODE = META.startApi ? 'api' : 'real';
// Time charts (month bars, calendars, Trends bars, period sidebar bars) plot cost or tokens.
let METRIC = META.startTokens ? 'tokens' : 'cost';

// Injected from themes.py so CSS roles and chart ramps share the TUI palette.
const THEMES = __THEMES__;
let TH = THEMES['tokyo-night'];
const thc = k => TH.css[k];
// Token types need a categorical palette, not the themes' sequential heat ramps.
// Order is semantic and shared by both bars; do not reorder without re-validating.
const TOK_SERIES_DARK = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181'];
const TOK_SERIES_LIGHT = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4'];
const tokSeries = () => TH.dark ? TOK_SERIES_DARK : TOK_SERIES_LIGHT;
// Contrast is selected per fill because one theme-wide ink cannot cover the ramp.
function inkOn(hex) {
  const v = i => parseInt(hex.slice(1 + i * 2, 3 + i * 2), 16) / 255;
  const lin = c => c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  const L = 0.2126 * lin(v(0)) + 0.7152 * lin(v(1)) + 0.0722 * lin(v(2));
  return (L + 0.05) / 0.05 > 1.05 / (L + 0.05) ? '#101014' : '#ffffff';
}
const CUR = { theme: 'tokyo-night' };
function applyTheme(id) {
  const t = THEMES[id] ? id : 'tokyo-night';
  TH = THEMES[t]; CUR.theme = t;
  const r = document.documentElement, st = r.style;
  for (const k in TH.css) st.setProperty('--' + k, TH.css[k]);
  st.setProperty('--scan', TH.dark ? 'rgba(255,255,255,.014)' : 'rgba(0,0,0,.022)');
  st.setProperty('--scrim', TH.dark ? 'rgba(6,7,9,.72)' : 'rgba(60,62,74,.4)');
  st.colorScheme = TH.dark ? 'dark' : 'light';
  r.setAttribute('data-theme', t);
  try { localStorage.setItem('opentab-theme', t); } catch (e) { /* file:// may deny storage */ }
}
let THEMEPICK = false;
function openTheme() { THEMEPICK = true; renderTheme(); }
function closeTheme() { THEMEPICK = false; renderTheme(); }
function renderTheme() {
  const host = document.getElementById('themepick');
  if (!THEMEPICK) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const rows = Object.entries(THEMES).map(([id, t]) => h('button', {
    class: 'th-row' + (id === CUR.theme ? ' on' : ''), onclick: () => { applyTheme(id); render(false); },
  }, h('span', { class: 'th-sw' }, ['bg', 'panel', 'accent', 'good', 'bad'].map(k => h('i', { style: 'background:' + t.css[k] }))),
    h('span', { class: 'th-name' }, t.name), h('span', { class: 'th-mode' }, t.dark ? 'dark' : 'light')));
  const panel = h('div', { class: 'tr-panel rp-panel' },
    h('div', { class: 'tr-head' }, h('h3', null, 'Theme'), h('button', { class: 'tr-close', style: 'margin-left:auto', onclick: closeTheme }, 'esc ✕')),
    h('div', { class: 'th-grid' }, rows));
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
}

function closeStartupWarning() { STARTUP_WARNINGS.shift(); renderStartupWarning(); }
function renderStartupWarning() {
  const host = document.getElementById('startup-warning');
  const w = STARTUP_WARNINGS[0];
  if (!w) { host.hidden = true; host.textContent = ''; return; }
  const more = STARTUP_WARNINGS.length - 1;
  const body = (Array.isArray(w.lines) ? w.lines : []).map(line => line
    ? h('p', null, String(line)) : h('div', { class: 'sw-gap' }));
  host.hidden = false; host.textContent = '';
  host.appendChild(h('div', { class: 'sw-panel' },
    h('div', { class: 'sw-risk' }, 'Data loss risk'),
    h('h2', { id: 'startup-warning-title' }, w.title || 'Data retention warning'),
    h('p', { class: 'sw-head' }, w.headline || 'History may expire.'),
    h('div', { class: 'sw-body' }, body),
    h('button', { class: 'sw-continue', onclick: closeStartupWarning, autofocus: true },
      more > 0 ? 'Continue (' + more + ' more)' : 'Continue for now'),
    h('span', { class: 'sw-key' }, 'Enter / Esc')));
}

function openWhatsNew(invoker) {
  WHATS_NEW_RETURN = invoker || document.activeElement;
  WHATS_NEW_OPEN = true;
  WHATS_NEW_INDEX = 0;
  renderWhatsNew();
}
function closeWhatsNew() {
  WHATS_NEW_OPEN = false;
  renderWhatsNew();
  if (WHATS_NEW_RETURN && typeof WHATS_NEW_RETURN.focus === 'function') WHATS_NEW_RETURN.focus();
  WHATS_NEW_RETURN = null;
}
function stepWhatsNew(step, focusAction) {
  const releases = WHATS_NEW.releases || [];
  const next = Math.max(0, Math.min(releases.length - 1, WHATS_NEW_INDEX + step));
  if (next === WHATS_NEW_INDEX) return;
  WHATS_NEW_INDEX = next;
  renderWhatsNew(focusAction);
}
function whatsNewNav() {
  const count = (WHATS_NEW.releases || []).length;
  return h('div', { class: 'wn-nav', 'aria-label': 'Release history' },
    h('button', { type: 'button', 'data-wn': 'newer', disabled: WHATS_NEW_INDEX <= 0 ? '' : null,
      onclick: () => stepWhatsNew(-1, 'newer'), 'aria-label': 'Next release', title: 'Newer release (h / Left)' }, '← Newer'),
    h('span', { class: 'wn-position', 'aria-live': 'polite' }, count ? (WHATS_NEW_INDEX + 1) + '/' + count : '0/0'),
    h('button', { type: 'button', 'data-wn': 'older', disabled: WHATS_NEW_INDEX + 1 >= count ? '' : null,
      onclick: () => stepWhatsNew(1, 'older'), 'aria-label': 'Previous release', title: 'Older release (l / Right)' }, 'Older →'));
}
function renderWhatsNew(focusAction) {
  const host = document.getElementById('whats-new');
  if (!WHATS_NEW_OPEN) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const release = (WHATS_NEW.releases || [])[WHATS_NEW_INDEX] || null;
  const close = h('button', { class: 'wn-close', onclick: closeWhatsNew,
    title: "Close What's New", 'aria-label': "Close What's New" }, 'esc  ✕');
  const top = h('div', { class: 'wn-head' },
    h('h2', { id: 'wn-title' }, "What's New"),
    h('span', { class: 'wn-version' }, 'v' + (release ? release.version : META.version)),
    whatsNewNav(), close);
  const content = [];
  if (!WHATS_NEW.unavailable && release) {
    for (const section of release.sections || []) {
      const items = section.items.map(item => h('li', { class: 'wn-item' },
        h('span', null, item.text),
        item.availability && item.availability !== 'both'
          ? h('span', { class: 'wn-availability' }, ' (' + item.availability.toUpperCase() + ')') : null,
        item.hint ? h('div', { class: 'wn-hint' }, item.hint.text) : null));
      content.push(h('section', { class: 'wn-section' },
        h('h3', null, section.title), h('ul', null, items)));
    }
  } else content.push(h('p', { class: 'wn-unavailable' }, 'The bundled highlights do not match this installation.'));
  const footer = h('div', { class: 'wn-foot' },
    h('a', { class: 'wn-release', href: release ? release.release_url : WHATS_NEW.release_url,
      target: '_blank', rel: 'noopener noreferrer' }, 'Read the full release ↗'),
    whatsNewNav(),
    h('span', { class: 'wn-keys' }, 'h/l releases · j/k scroll'));
  const scroll = h('div', { class: 'wn-scroll' }, content);
  const panel = h('div', { class: 'wn-panel' }, top, scroll, footer);
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
  const focus = focusAction && host.querySelector('[data-wn="' + focusAction + '"]:not([disabled])');
  (focus || close).focus();
}

let TAB = 'Overview';
let BROWSE = 'time';
let FOCUS = 'months';
// In-place drills mirror TUI zoom drills. The single slot is transient and exclusive.
let MSUB = null;
function setMsub(dim, value) {
  MSUB = { dim, value };
  TAB = dim === 'model' ? 'Economics' : 'Sessions';
  render(false);
}
function clearMsub() {
  const dim = MSUB && MSUB.dim;
  MSUB = null;
  if (dim === 'model') TAB = 'Models';
  render(false);
}
// A drill lives in a variable, not the hash, so opening a session out of a drilled scope
// would silently drop it -- and Esc from a session routes to that session's DAY, not back
// to the scope it was opened from, so nothing else can restore it. Remember the one hop.
let RETURN = null;
function openSession(id) {
  const to = '#/s/' + encodeURIComponent(id);
  const kind = curScope().kind;
  RETURN = (MSUB || kind === 'h' || kind === 'H' || (typeof BROWSE !== 'undefined' && BROWSE === 'tags'))
    ? { from: location.hash, to, msub: MSUB, tab: TAB } : null;
  location.hash = to;
}
// Navigation and range changes invalidate all state selected within the old scope -- the
// one exception being the hop straight back into the scope a drill was armed in, which
// both Esc and the browser's Back button make by restoring that exact hash.
function resetScopeState() {
  if (typeof TAGPICK !== 'undefined' && TAGPICK) closeTagPick();
  if (typeof WORK_PICK !== 'undefined' && WORK_PICK) closeWorkPick();
  if (typeof EXTRAS !== 'undefined' && EXTRAS.loading) {
    const sc = curScope();
    // popstate can start loading before hashchange resets the same destination.
    if (sc.kind !== 's' || sc.id !== EXTRAS.id) {
      EXTRAS_REQUEST += 1;
      EXTRAS.id = null;
      EXTRAS.loading = false;
    }
  }
  if (typeof TOOL_NAV !== 'undefined') TOOL_NAV += '.';
  clearTrace();
  FILTER = '';
  EXPANDED.clear();
  NODE_DRILL = null;
  if (typeof TOOL_DRILL !== 'undefined') TOOL_DRILL = null;
  if (typeof TOOL_TURN !== 'undefined') TOOL_TURN = null;
  clearNodePrompt();
  const back = !!RETURN && location.hash === RETURN.from;
  MSUB = back ? RETURN.msub : null;
  if (back) TAB = RETURN.tab;
  if (back && RETURN.trends) TRENDS = RETURN.trends;
  // The offer stands exactly as long as we are in the session it was made from.
  if (back || !RETURN || location.hash !== RETURN.to) RETURN = null;
}
function msubFilter(ws) {
  if (!MSUB) return ws;
  // Filter against the same normalized key that sourceRows groups by.
  if (MSUB.dim === 'source') return ws.filter(w => (w.source || META.source) === MSUB.value);
  if (MSUB.dim === 'machine') return ws.filter(w => (w.machine || 'unknown') === MSUB.value);
  if (MSUB.dim === 'project') return ws.filter(w => w.project === MSUB.value);
  if (MSUB.dim === 'model') return ws.filter(w => (DATA.models[w.id] || []).some(x => x.model === MSUB.value));
  return ws;
}
const MMETA = DATA.machineMeta || {};
let FILTER = '';
const SORT = {};
const EXPANDED = new Set();
const VIEW = { calYear: null };
// Prompt ids may repeat, so a drill is an ordinal valid only for the loaded session.
let TURN_DRILL = null;
// A tool/server drill is transient and identified by its exact payload key, not row order.
let TOOL_DRILL = null;
let TOOL_TURN = null;
let TOOL_RETURN_FOCUS = null;
// A per-page generation makes same-URL history entries from a reload fail closed.
let TOOL_NAV = Math.random().toString(36);
// Payload indices, never titles or representative models, identify executions.
let NODE_DRILL = null;
let NODE_PROMPT = null;
let EXTRAS = { id: null, loading: false, turns: [], tools: [], toolCalls: [], context: null, expiries: [] };
let EXTRAS_REQUEST = 0;
const TREND_TABS = ['Summary', 'Daily', 'Weekly', 'Monthly', 'Calendar', 'Models', 'Providers', 'Projects', 'Harnesses'].concat(META.machines ? ['Machines'] : []);
let TRENDS = { open: false, tab: 'Summary', monthIdx: 0, weekIdx: 0, yearIdx: 0, drill: null, drillTab: null, sort: 'cost', desc: true };
const PRICE_VIEWS = [['flat', 'flat list'], ['family', 'by vendor'], ['provider', 'by provider'], ['all', 'models.dev']];
let PRICES = { open: false, view: 'flat', sort: 'eff', desc: false, q: '', expanded: null };
// `w` affects only a session's Overview/tree and must remain independent of `$`.
// It is deliberately transient: never localStorage and never the URL hash.
let WHATIF = { model: null, open: false, q: '', i: 0, cat: false };
const WI_MODELS = (DATA.whatif && DATA.whatif.models) || [];
// Baselines require rates for every used model, including models that cannot be targets.
const WI_PRICE = new Map(Object.entries((DATA.whatif && DATA.whatif.rates) || {}));
const WI_UNPRICED = new Set((DATA.whatif && DATA.whatif.unpriced) || []);
const WI_LOCAL = new Set((DATA.whatif && DATA.whatif.local) || []);
// The catalog's canonical TUI order and rates prevent frontend-specific target pricing.
((DATA.whatif && DATA.whatif.catalog) || []).forEach(c => { if (!WI_PRICE.has(c.m)) WI_PRICE.set(c.m, c.p); });
let WI_CATALOG = null;
function whatifCatalog() {
  if (!WI_CATALOG) {
    const mix = (DATA.prices && DATA.prices.mix) || [1, 0, 0, 0];
    WI_CATALOG = ((DATA.whatif && DATA.whatif.catalog) || []).map(c => {
      const [ir, orr, cr, cw] = c.p;
      const approx = cr <= 0 && ir > 0;
      const eff = mix[0] * ir + mix[1] * orr + mix[2] * (approx ? ir : cr) + mix[3] * cw;
      return { model: c.m, price: c.p, eff, approx };
    });
  }
  return WI_CATALOG;
}

const money = v => (v > 0 && v < 0.005) ? '<$0.01'
  : '$' + v.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
const moneyLabel = v => v <= 0 ? '' : v < 0.005 ? '<$.01' : v < 10 ? '$' + v.toFixed(2)
  : v < 1000 ? '$' + Math.round(v) : v < 10000 ? '$' + (v / 1000).toFixed(1) + 'k'
  : '$' + Math.round(v / 1000) + 'k';
// Switch units before rounding to match formatting.human_tokens at boundaries.
const hTok = v => v >= 999.95e9 ? (v / 1e12).toFixed(1) + 'T' : v >= 999.95e6 ? (v / 1e9).toFixed(1) + 'B'
  : v >= 999.95e3 ? (v / 1e6).toFixed(1) + 'M' : v >= 1e3 ? (v / 1e3).toFixed(1) + 'k' : String(v);
// Chart labels drop the decimal from 10 units up, like formatting.token_label.
const tokLabel = v => { if (v <= 0) return '';
  for (const [size, suffix] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'k']]) {
    if (v >= size * 0.9995) { const x = v / size; return (x < 9.95 ? x.toFixed(1) : String(Math.round(x))) + suffix; }
  }
  return String(Math.round(v)); };
const pct = (p, w) => w <= 0 ? '-' : (p > 0 && 100 * p / w < 1) ? '<1%' : Math.round(100 * p / w) + '%';
// Keep duration units and zero-remainder handling aligned with the TUI.
const hDur = s => { s = Math.max(0, Math.floor(s)); if (s < 60) return s + 's';
  const m = Math.floor(s / 60); if (m < 60) return m + 'm';
  const hh = Math.floor(m / 60), mm = m % 60;
  if (hh < 24) return mm ? hh + 'h ' + mm + 'm' : hh + 'h';
  const d = Math.floor(hh / 24), rh = hh % 24; return rh ? d + 'd ' + rh + 'h' : d + 'd'; };
const cost = w => MODE === 'api' ? w.api : w.real;
const rootCost = w => MODE === 'api' ? w.apiRoot : w.realRoot;
const mCost = r => MODE === 'api' ? r.api : r.real;
const byTokens = () => METRIC === 'tokens';
const chartVal = r => byTokens() ? r.tokens : r.cost;
const wChartVal = w => byTokens() ? w.tokens : cost(w);
const chartLabel = v => byTokens() ? tokLabel(v) : moneyLabel(v);
const chartExact = v => byTokens() ? hTok(Math.round(v)) : money(v);
const chartNoun = () => byTokens() ? 'tokens' : 'spend';
function setChartMetric(metric) {
  METRIC = metric;
  render(false);
}
function setCostMode(mode) {
  const focus = toolFocusKey();
  MODE = mode;
  render(false);
  focusToolTarget(focus, focus === 'owner-turn');
}
const shortPath = p => META.home && p.startsWith(META.home) ? '~' + p.slice(META.home.length) : p;
const projName = p => { const parts = shortPath(p).split('/').filter(Boolean);
  return parts.length ? parts[parts.length - 1] : (p || '(no project)'); };
const MN = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const monthLabel = m => MN[+m.slice(5, 7) - 1] + ' ’' + m.slice(2, 4);
const dt = s => (s || '').slice(0, 16).replace('T', ' ');
function relAge(iso, now) {
  if (!iso) return '';
  const t = Date.parse(iso); if (isNaN(t)) return '';
  const s = ((now ? now.getTime() : Date.now()) - t) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return Math.floor(s / 60) + 'm ago';
  if (s < 86400) return Math.floor(s / 3600) + 'h ago';
  return Math.floor(s / 86400) + 'd ago';
}
function refreshMachine(name) {
  fetch('/api/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ machine: name }) }).then(() => location.reload());
}
// Match heatmap.week_key so both frontends use the same weekly buckets.
function weekMonday(dateStr) {
  const iso = (dateStr || '').slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return '';
  const d = new Date(iso + 'T00:00:00');
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}
function addDays(iso, n) {
  const d = new Date(iso + 'T00:00:00'); d.setDate(d.getDate() + n);
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}
function daysInMonth(m) { return new Date(+m.slice(0, 4), +m.slice(5, 7), 0).getDate(); }
const EIGHTHS = ' ▏▎▍▌▋▊▉';
function tbar(v, peak, cells = 7) {
  if (peak <= 0 || v <= 0) return ' '.repeat(cells);
  const e = Math.max(1, Math.min(Math.round((v / peak) * cells * 8), cells * 8));
  const full = Math.floor(e / 8), rem = e % 8;
  if (full >= cells) return '█'.repeat(cells);
  return ('█'.repeat(full) + EIGHTHS[rem]).padEnd(cells);
}

// Children become text nodes by default; callers must opt into attributes explicitly.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    if (k === 'class') el.className = v;
    else if (k === 'onclick') el.addEventListener('click', v);
    else if (k === 'oninput') el.addEventListener('input', v);
    else if (k === 'onkeydown') el.addEventListener('keydown', v);
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(9)) if (kid !== null && kid !== undefined)
    el.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}
const SVGNS = 'http://www.w3.org/2000/svg';
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    if (k === 'onclick') { el.addEventListener('click', v); }
    else if (k === 'tip') bindTip(el, v);
    else if (k === 'text') el.textContent = v;
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(9)) if (kid) el.appendChild(kid);
  return el;
}

const TIP = document.getElementById('tip');
function bindTip(el, text) {
  el.addEventListener('mouseenter', () => { TIP.textContent = typeof text === 'function' ? text() : text; TIP.hidden = false; });
  el.addEventListener('mousemove', e => {
    const r = TIP.getBoundingClientRect();
    TIP.style.left = Math.min(e.clientX + 14, innerWidth - r.width - 8) + 'px';
    TIP.style.top = Math.min(e.clientY + 14, innerHeight - r.height - 8) + 'px';
  });
  el.addEventListener('mouseleave', () => { TIP.hidden = true; });
}

const sum = (rows, f) => rows.reduce((a, r) => a + f(r), 0);
function groupBy(rows, keyFn) {
  const m = new Map();
  for (const r of rows) { const k = keyFn(r); if (!m.has(k)) m.set(k, []); m.get(k).push(r); }
  return m;
}
function scopeStats(ws) {
  return { cost: sum(ws, cost), sessions: ws.length, tokens: sum(ws, w => w.tokens),
    days: new Set(ws.map(w => w.date.slice(0, 10)).filter(d => /^\d/.test(d))).size,
    subagents: sum(ws, w => w.subagents) };
}
// Undated sessions remain in totals but cannot enter time-keyed groups.
function monthRows(ws) {
  return [...groupBy(ws, w => w.date.slice(0, 7))].filter(([m]) => /^\d{4}-\d{2}$/.test(m))
    .map(([month, g]) =>
      ({ month, cost: sum(g, cost), sessions: g.length, tokens: sum(g, w => w.tokens) }))
    .sort((a, b) => a.month < b.month ? -1 : 1);
}
function dayRows(ws) {
  return [...groupBy(ws, w => w.date.slice(0, 10))].filter(([d]) => /^\d{4}-\d{2}-\d{2}$/.test(d))
    .map(([day, g]) =>
      ({ day, cost: sum(g, cost), sessions: g.length, tokens: sum(g, w => w.tokens) }));
}
function projectRows(ws) {
  return [...groupBy(ws, w => w.project)].map(([project, g]) =>
    ({ project, cost: sum(g, cost), sessions: g.length, tokens: sum(g, w => w.tokens),
       last: g.reduce((a, w) => w.date > a ? w.date : a, '') }));
}
function sourceRows(ws) {
  return [...groupBy(ws, w => w.source || META.source)].map(([source, g]) => {
    const rows = modelAgg(g), complete = g.every(w => !w.tokens || (DATA.models[w.id] || []).length);
    return { source, cost: sum(g, cost), sessions: g.length, tokens: sum(g, w => w.tokens),
      ...Object.fromEntries(['input', 'cacheRead', 'cacheWrite', 'output', 'reasoning'].map(k =>
        [k, complete ? sum(rows, r => r[k]) : null])) };
  });
}
function machineRows(ws) {
  return [...groupBy(ws, w => w.machine || 'unknown')].map(([machine, g]) =>
    ({ machine, cost: sum(g, cost), sessions: g.length, tokens: sum(g, w => w.tokens) }));
}
function modelAgg(ws) {
  const m = new Map();
  for (const w of ws) {
    const rows = DATA.models[w.id]; if (!rows) continue;
    for (const r of rows) {
      let a = m.get(r.model);
      if (!a) { a = { model: r.model, runs: 0, real: 0, api: 0, tokens: 0, cacheRead: 0, cacheWrite: 0, output: 0, input: 0, reasoning: 0 }; m.set(r.model, a); }
      a.runs += r.runs; a.real += r.real; a.api += r.api; a.tokens += r.tokens;
      a.cacheRead += r.cacheRead; a.cacheWrite += r.cacheWrite; a.output += r.output;
      a.input += r.input; a.reasoning += r.reasoning;
    }
  }
  return [...m.values()];
}

// Shared with pricing.model_matches: model ids use word-anchored fuzzy matching;
// routes/vendors use substrings. Filtering never changes the caller's ranking.
const dashDots = t => String(t).toLowerCase().replace(/(\d)\.(?=\d)/g, '$1-');
// One-pass mirror of util.anchored_fuzzy_match; avoid backtracking regexes here.
const anchoredFuzzy = (q, t) => {
  if (!q || t.includes(q)) return true;
  let pos = 0;
  for (const ch of q) { pos = t.indexOf(ch, pos) + 1; if (!pos) return false; }
  const qa = Array.from(q), n = qa.length;
  const prefixAt = new Map();
  for (let i = n; i >= 1; i--) {
    if (!prefixAt.has(qa[i - 1])) prefixAt.set(qa[i - 1], []);
    prefixAt.get(qa[i - 1]).push(i);
  }
  const done = new Array(n + 1).fill(false); done[0] = true;
  let inWord = new Array(n + 1).fill(false);
  let start = true;
  for (const c of t) {
    const boundary = ' -_/.'.includes(c);
    for (const i of (prefixAt.get(c) || [])) {
      // Query separators match later separators without creating a word anchor.
      const ok = boundary ? done[i - 1] : (inWord[i - 1] || (start && done[i - 1]));
      if (ok) {
        if (i === n) return true;
        done[i] = true;
        if (!boundary) inWord[i] = true;
      }
    }
    if (boundary) { inWord = new Array(n + 1).fill(false); start = true; }
    else start = false;
  }
  return false;
};
function modelMatches(q, model, routes, familyLabel) {
  if (!q) return true;
  const qq = dashDots(q);
  if (anchoredFuzzy(qq, dashDots(model || ''))) return true;
  const fields = (routes || []).map(r => String(r).toLowerCase());
  if (familyLabel) fields.push(String(familyLabel).toLowerCase());
  return fields.some(f => f.includes(qq));
}

// Mirror api_equivalent_cost exactly; the effective-price cache fallback does not apply.
function whatifCost(tok, rates) {
  if (!tok || !rates) return 0;
  const [inp, out, reason, cr, cw, cw1h] = tok, [ir, orr, crr, cwr, cwr1h, rr] = rates;
  // cw1h replaces a subset of cw at the long-TTL rate; it is never extra volume.
  const long = Math.min(Math.max(cw1h || 0, 0), cw || 0);
  const write = (cw - long) * cwr + long * (cwr1h || cwr);
  // Reasoning bills at output unless the card publishes its own rate (sixth slot).
  return (inp * ir + out * orr + reason * (rr ?? orr) + cr * crr + write) / 1e6;
}
function requestRates(model, context) {
  let rates = WI_PRICE.get(model);
  if (context != null) for (const tier of (DATA.whatif?.tiers?.[model] || [])) {
    if (context > tier.context) rates = tier.price;
  }
  return rates;
}
function pricingSamples(r) {
  return Array.isArray(r.pricing) ? r.pricing : [{ context: r.context ?? null, tok: r.tok }];
}
function unknownTierContext(r, model = r.model) {
  return !!DATA.whatif?.tiers?.[model]?.length
    && pricingSamples(r).some(b => b.context == null && b.tok?.slice(0, 5).some(v => v > 0));
}
function whatifRowCost(r, model = r.model) {
  return sum(pricingSamples(r), b => whatifCost(b.tok, requestRates(model, b.context)));
}
function modelSessionUsage(w, model) {
  const rows = (DATA.models[w.id] || []).filter(r => r.model === model);
  // A local model has no API rate, and `rates` carries a fallback for every used model:
  // pricing one here would invent dollars the TUI's model_session_usage reports as none.
  const local = WI_LOCAL.has(model);
  return {
    runs: sum(rows, r => r.runs),
    tokens: sum(rows, r => r.tokens),
    listCost: local ? 0 : sum(rows, r => whatifRowCost(r)),
    est: !local && rows.some(r => r.tokens > 0 && (WI_UNPRICED.has(r.model) || unknownTierContext(r))),
  };
}
function modelScopeUsage(ws, model) {
  const rows = ws.map(w => modelSessionUsage(w, model));
  return { runs: sum(rows, r => r.runs), tokens: sum(rows, r => r.tokens),
    listCost: sum(rows, r => r.listCost), est: rows.some(r => r.est) };
}
const TOK_TYPES = ['Uncached input', 'Output', 'Reasoning', 'Cache read', 'Cache write'];
function tokenBreakdown(tok, recordedTotal, { outputLabel = 'Model output', shares = false } = {}) {
  if (!Array.isArray(tok) || tok.length < 5)
    return h('div', { class: 'token-breakdown hint' }, 'Token categories unavailable.');
  const values = tok.slice(0, 5).map(v => Number(v) || 0);
  const names = ['Uncached input', outputLabel, 'Reasoning', 'Cache read', 'Cache write'];
  const total = values.reduce((a, b) => a + b, 0), series = tokSeries();
  const rows = names.map((name, i) => ({ name, value: values[i], color: series[i],
    share: total ? values[i] / total : 0 }));
  const band = h('div', { class: 'sbar' },
    shares ? h('div', { class: 'lbl' }, 'Share of attributed token categories') : null,
    h('div', { class: 'track', 'aria-label': 'Token category composition' },
      rows.filter(r => r.value > 0).map(r => h('div', {
        class: 'seg', style: 'flex:' + r.share + ' 0 0;background:' + r.color
          + ';color:' + inkOn(r.color),
        title: r.name + ' · ' + exactTok(r.value) + ' · ' + fPct(r.share),
      }, shares && r.share > 0.075 ? fPct(r.share) : null))));
  const grid = h('table', null,
    shares ? h('thead', null, h('tr', null, h('th', null, 'Category'),
      h('th', { class: 'r' }, 'Tokens'), h('th', { class: 'r' }, 'Share'))) : null,
    h('tbody', null,
    rows.map(r => h('tr', null,
      h('td', null, h('span', { class: 'lgd', style: 'background:' + r.color }), r.name),
      h('td', { class: 'r' }, exactTok(r.value)),
      shares ? h('td', { class: 'r dim' }, fPct(r.share)) : null)),
    h('tr', null, h('td', null, '1h cache write'),
      h('td', { class: 'r' }, exactTok(tok[5] || 0),
        shares ? null : ' (subset of cache write)'),
      shares ? h('td', { class: 'r dim' }, 'subset of cache write') : null),
    h('tr', null, h('td', null, 'Category sum'), h('td', { class: 'r' }, exactTok(total))),
    h('tr', null, h('td', null, 'Recorded total'), h('td', { class: 'r' }, exactTok(recordedTotal)))));
  const recorded = Number(recordedTotal) || 0;
  // Compare as displayed: floating-point split shares drift by far less than a token.
  const mismatch = Math.round(total) !== Math.round(recorded)
    ? h('div', { class: 'token-mismatch' }, 'Categories sum to ' + exactTok(total)
        + '; recorded total is ' + exactTok(recorded) + '.') : null;
  return h('div', { class: 'token-breakdown' }, band, h('div', { class: 'scroll' }, grid), mismatch);
}
const turnTokenKey = index => 'turn-tokens:' + (EXTRAS.id || '') + ':' + index;
function turnTokenDetails(turn, index) {
  const key = turnTokenKey(index);
  const details = h('details', { class: 'token-details', open: EXPANDED.has(key) ? '' : null },
    h('summary', { 'data-tool-focus': 'turn-tokens:' + index,
      'aria-label': 'Token breakdown for turn ' + (index + 1) + ': '
      + exactTok(turn.tokens) + ' tokens' }, exactTok(turn.tokens)), tokenBreakdown(turn.tok, turn.tokens));
  details.addEventListener('click', e => e.stopPropagation());
  details.addEventListener('toggle', () => {
    if (details.getAttribute('open') != null) EXPANDED.add(key); else EXPANDED.delete(key);
  });
  return details;
}
// Token economics always uses list rates: recorded spend has no per-token-type split.
function tokenEconomics(ws, model) {
  const tokens = [0, 0, 0, 0, 0], cost = [0, 0, 0, 0, 0];
  let local = 0, est = false, missingCache = false, tierContextMissing = false;
  const estimateReasons = new Set();
  ws.forEach(w => (DATA.models[w.id] || []).forEach(r => {
    if (model && r.model !== model) return;
    (r.estimateReasons || []).forEach(reason => estimateReasons.add(reason));
    // The sixth slot refines cache-write pricing and must not enter token totals.
    const tok = (r.tok || [0, 0, 0, 0, 0]).slice(0, 5);
    if (WI_LOCAL.has(r.model)) { local += tok.reduce((a, b) => a + b, 0); return; }
    pricingSamples(r).forEach(b => {
      b.tok.slice(0, 5).forEach((v, i) => { tokens[i] += v; });
      const p = requestRates(r.model, b.context);
      if (!p) return;
      const [ir, orr, crr, cwr, cwr1h, rr] = p, bt = b.tok;
      const long1h = Math.min(Math.max(bt[5] || 0, 0), bt[4] || 0);
      cost[0] += bt[0] * ir / 1e6;
      cost[1] += bt[1] * orr / 1e6;
      cost[2] += bt[2] * (rr ?? orr) / 1e6;
      cost[3] += bt[3] * crr / 1e6;
      cost[4] += ((bt[4] - long1h) * cwr + long1h * (cwr1h || cwr)) / 1e6;
      if (crr <= 0 && bt[3] > 0 && ir > 0) missingCache = true;
    });
    if (unknownTierContext(r)) tierContextMissing = true;
    if (r.tokens > 0 && (WI_UNPRICED.has(r.model) || (r.estimateReasons || []).length)) est = true;
  }));
  const totalTokens = tokens.reduce((a, b) => a + b, 0);
  if (totalTokens <= 0) return null;
  return { tokens, cost, est, missingCache, local, tierContextMissing, estimateReasons: [...estimateReasons],
    totalTokens, totalCost: cost.reduce((a, b) => a + b, 0) };
}

// Both sides use per-model rows at list rates. Node rows expose only a dominant model,
// so they cannot produce an exact baseline after model switches. Overview and tree must
// both read this function, independent of the `$` mode.
function whatifTotals(id) {
  if (!WHATIF.model) return null;
  if (ALL_W.some(w => w.id === id && w.usageSeconds != null)) return null;
  const rows = DATA.models[id];
  if (!rows || !rows.length) return null;
  // Carry the 1h subset on both sides so same-model substitution is exactly zero.
  const actual = sum(rows, r => whatifRowCost(r));
  const whatif = sum(rows, r => whatifRowCost(r, WHATIF.model));
  // Zero-token fallback-priced rows do not make the baseline approximate.
  const est = rows.some(r => r.tokens > 0 && (WI_UNPRICED.has(r.model) || (r.estimateReasons || []).length
    || unknownTierContext(r) || unknownTierContext(r, WHATIF.model)));
  return { target: WHATIF.model, actual, whatif, delta: whatif - actual, est };
}

const moneyCell = v => h('span', { class: v === 0 ? 'm-zero' : 'm' }, money(v));
function modelCell(model) {
  const i = model.lastIndexOf('/');
  if (i < 0) return model;
  return [h('span', { class: 'mut' }, model.slice(0, i + 1)), h('wbr'), model.slice(i + 1)];
}
function barCell(v, peak) {
  const w = peak > 0 && v > 0 ? Math.max(2, Math.round(100 * v / peak)) : 0;
  return [moneyCell(v), h('span', { class: 'bar' }, h('i', { style: '--w:' + w + '%' }))];
}

function table(id, cols, rows, opts = {}) {
  const st = SORT[id] || opts.defaultSort;
  let sorted = rows.slice();
  if (st) {
    const c = cols.find(c => c.key === st.key);
    if (c) {
      const sv = c.sortVal || (r => r[c.key]);
      sorted.sort((a, b) => { const x = sv(a), y = sv(b); return (x < y ? -1 : x > y ? 1 : 0) * (st.desc ? -1 : 1); });
    }
  }
  const collapse = opts.collapse || Infinity;
  const open = EXPANDED.has(id);
  const shown = open ? sorted : sorted.slice(0, collapse);
  const head = h('tr', null, cols.map(c => h('th', {
    class: (c.align === 'r' ? 'r' : '') + (st && st.key === c.key ? ' sorted' : ''),
    onclick: () => {
      const cur = SORT[id];
      SORT[id] = { key: c.key, desc: cur && cur.key === c.key ? !cur.desc : c.asc !== true };
      render(false);
    },
  }, c.label, st && st.key === c.key ? (st.desc ? ' ▾' : ' ▴') : '')));
  const body = shown.map(r => {
    const row = h('tr',
      opts.onRow ? { class: 'rowlink', onclick: () => opts.onRow(r) } : null,
      cols.map(c => h('td', { class: [c.align === 'r' ? 'r' : '', c.cls || ''].join(' ').trim() || null },
        c.fmt ? c.fmt(r) : String(r[c.key] ?? ''))));
    if (opts.rowLabel && opts.onRow) {
      row.setAttribute('tabindex', '0');
      row.setAttribute('aria-label', opts.rowLabel(r));
      if (opts.rowKey) row.setAttribute('data-tool-focus', opts.rowKey(r));
      row.addEventListener('keydown', e => {
        if (e.metaKey || e.ctrlKey || e.altKey || STARTUP_WARNINGS.length || WHATS_NEW_OPEN || THEMEPICK
            || WHATIF.open || PRICES.open || TRENDS.open || RANGE.pick || TAGPICK) return;
        if (e.key === 'Tab') { e.stopPropagation(); return; }
        if (e.key === 'Enter' || e.key === ' ') opts.onRow(r);
        else if (e.key === 'j' || e.key === 'ArrowDown') row.nextElementSibling?.focus();
        else if (e.key === 'k' || e.key === 'ArrowUp') row.previousElementSibling?.focus();
        else return;
        e.preventDefault(); e.stopPropagation();
      });
    }
    return row;
  });
  const toggle = sorted.length > collapse
    ? h('button', { class: 'showall', onclick: () => { open ? EXPANDED.delete(id) : EXPANDED.add(id); render(false); } },
        open ? '▴ show top ' + collapse : '▾ show all ' + sorted.length)
    : null;
  // Totals cover all rows, never only the collapsed slice.
  const foot = opts.totals && rows.length > 1
    ? h('tfoot', null, h('tr', null,
        cols.map(c => h('td', { class: [c.align === 'r' ? 'r' : '', c.cls || ''].join(' ').trim() || null },
          opts.totals[c.key] != null ? opts.totals[c.key] : ''))))
    : null;
  return h('div', null,
    h('div', { class: 'scroll' }, h('table', null, h('thead', null, head), h('tbody', null, body), foot)),
    toggle);
}

function roundTop(x, y, w, hgt, r) {
  r = Math.max(0, Math.min(r, w / 2, hgt));
  return 'M' + x + ',' + (y + hgt) + 'v' + -(hgt - r) + 'q0,' + -r + ' ' + r + ',' + -r
    + 'h' + (w - 2 * r) + 'q' + r + ',0 ' + r + ',' + r + 'v' + (hgt - r) + 'z';
}
function barChart(rows) {
  const VW = 1000, VH = 190, padT = 22, padB = 22, padX = 6;
  const peak = Math.max(...rows.map(chartVal), 1e-9);
  const n = rows.length;
  const gap = 2;
  const bw = Math.max(3, Math.min(46, (VW - 2 * padX) / n - gap));
  const step = bw + gap;
  const valueEach = step >= 34;
  const x0 = (VW - (n * step - gap)) / 2;
  const plotH = VH - padT - padB;
  const svg = s('svg', { viewBox: '0 0 ' + VW + ' ' + VH, class: 'chart', role: 'img',
    'aria-label': chartNoun() + ' by month' });
  for (const f of [0.5, 1]) {
    const y = padT + (1 - f) * plotH;
    svg.appendChild(s('line', { x1: x0, y1: y, x2: VW - x0, y2: y, stroke: thc('line'), 'stroke-width': 1 }));
    if (f !== 1 && !valueEach) svg.appendChild(s('text', { x: VW - x0, y: y - 4, 'text-anchor': 'end', 'font-size': 10, fill: thc('mut'), text: chartLabel(peak * f) }));
  }
  svg.appendChild(s('line', { x1: x0, y1: VH - padB, x2: VW - x0, y2: VH - padB, stroke: thc('axis'), 'stroke-width': 1 }));
  const peakIdx = rows.findIndex(r => chartVal(r) === Math.max(...rows.map(chartVal)));
  const labelEvery = Math.max(1, Math.ceil(n / 14));
  rows.forEach((r, i) => {
    const x = x0 + i * step;
    const v = chartVal(r);
    const hgt = Math.max(v > 0 ? 2 : 0, plotH * v / peak);
    const y = VH - padB - hgt;
    const g = s('g', { class: 'bargroup', tip: () => monthLabel(r.month) + '\n' + money(r.cost) + ' · ' + hTok(r.tokens) + ' tokens · ' + r.sessions + ' session' + (r.sessions === 1 ? '' : 's'),
      onclick: () => { go('m', r.month); } });
    g.appendChild(s('rect', { class: 'hit', x, y: padT, width: step, height: VH - padT - padB }));
    if (hgt > 0) g.appendChild(s('path', { d: roundTop(x, y, bw, hgt, 3), fill: thc('accent') }));
    if (v > 0 && (valueEach || i === peakIdx))
      g.appendChild(s('text', { x: x + bw / 2, y: y - 5, 'text-anchor': 'middle', 'font-size': 10, fill: thc('ink2'), text: chartLabel(v) }));
    if (i % labelEvery === 0)
      g.appendChild(s('text', { x: x + bw / 2, y: VH - 7, 'text-anchor': 'middle', 'font-size': 9.5, fill: thc('mut'), text: monthLabel(r.month) }));
    svg.appendChild(g);
  });
  return svg;
}

function heatLevel(v, thresholds) {
  if (v <= 0) return 0;
  let lvl = 1;
  for (const t of thresholds) if (v >= t) lvl++;
  return Math.min(lvl, TH.heat.length - 1);
}
function calendar(year, byDate, onDay) {
  onDay = onDay || (date => go('d', date));
  const CELL = 11, GAP = 2, STEP = CELL + GAP, padL = 30, padT = 16;
  const first = new Date(+year, 0, 1);
  const today = nowDate();
  const last = +year === today.getFullYear() ? today : new Date(+year, 11, 31);
  const start = new Date(first);
  start.setDate(start.getDate() - ((first.getDay() + 6) % 7));
  const vals = [...byDate.values()].map(chartVal).filter(v => v > 0).sort((a, b) => a - b);
  const q = f => vals.length ? vals[Math.min(vals.length - 1, Math.floor(f * vals.length))] : 0;
  const thresholds = [q(0.25), q(0.5), q(0.75), q(0.93)];
  const weeks = Math.ceil(((last - start) / 86400000 + 1) / 7);
  const VW = padL + weeks * STEP, VH = padT + 7 * STEP + 2;
  const svg = s('svg', { class: 'cal', width: VW, height: VH, viewBox: '0 0 ' + VW + ' ' + VH, role: 'img', 'aria-label': 'daily ' + chartNoun() + ' calendar ' + year });
  [['Mon', 0], ['Wed', 2], ['Fri', 4]].forEach(([lbl, row]) =>
    svg.appendChild(s('text', { x: padL - 6, y: padT + row * STEP + CELL - 2, 'text-anchor': 'end', 'font-size': 9, fill: thc('mut'), text: lbl })));
  let col = 0, lastMonth = -1;
  for (let d = new Date(start); d <= last; d.setDate(d.getDate() + 1)) {
    const row = (d.getDay() + 6) % 7;
    if (row === 0 && d > start) col++;
    if (d < first) continue;
    const date = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    if (d.getMonth() !== lastMonth) {
      lastMonth = d.getMonth();
      svg.appendChild(s('text', { x: padL + col * STEP, y: padT - 6, 'font-size': 9, fill: thc('mut'), text: MN[lastMonth] }));
    }
    const info = byDate.get(date);
    const v = info ? chartVal(info) : 0;
    const attrs = { x: padL + col * STEP, y: padT + row * STEP, width: CELL, height: CELL, rx: 2,
      fill: TH.heat[heatLevel(v, thresholds)],
      tip: () => date + '\n' + (info ? money(info.cost) + ' · ' + hTok(info.tokens) + ' tokens · ' + info.sessions + ' session' + (info.sessions === 1 ? '' : 's') : 'no usage') };
    if (info) { attrs.onclick = () => { onDay(date); }; attrs.style = 'cursor:pointer'; }
    svg.appendChild(s('rect', attrs));
  }
  const legend = h('div', { class: 'cal-legend' }, 'less',
    TH.heat.map(c => h('span', { style: 'background:' + c })), 'more');
  return h('div', null, h('div', { class: 'cal-wrap' }, svg), legend);
}

function go(kind, arg) {
  location.hash = kind ? '#/' + kind + '/' + encodeURIComponent(arg) : '#/';
}
function curScope() {
  // Firefox may pre-decode the hash; split only once so path-like args survive.
  const raw = location.hash.replace(/^#\/?/, '');
  const slash = raw.indexOf('/');
  const kind = slash < 0 ? raw : raw.slice(0, slash);
  let arg = slash < 0 ? '' : raw.slice(slash + 1);
  try { arg = decodeURIComponent(arg); } catch (e) { /* Keep undecodable deep links navigable. */ }
  if (kind === 'y' && arg) return { kind: 'y', year: arg };
  if (kind === 'm' && arg) return { kind: 'm', month: arg, year: arg.slice(0, 4) };
  if (kind === 'd' && arg) return { kind: 'd', day: arg, month: arg.slice(0, 7), year: arg.slice(0, 4) };
  if (kind === 'p' && arg) return { kind: 'p', project: arg };
  if (kind === 'h') return arg ? { kind: 'h', source: arg } : { kind: 'H' };
  if (kind === 'M' && arg) return { kind: 'M', machine: arg };
  if (kind === 's' && arg) {
    const w = ALL_W.find(x => x.id === arg);
    return { kind: 's', id: arg, session: w, month: w ? w.date.slice(0, 7) : null,
      day: w ? w.date.slice(0, 10) : null, year: w ? w.date.slice(0, 4) : null };
  }
  return { kind: 'all' };
}

// A static file is a snapshot: "today" is the day it was exported, so relative ranges,
// per-day averages and the calendar read the same whenever the file is opened.
function nowDate() {
  if (META.serve) return new Date();
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(META.generated || '');
  return m ? new Date(+m[1], +m[2] - 1, +m[3], 12) : new Date();
}
// Home reads a static file as of the moment it was exported, to the second, so its
// today, chart and running sessions agree with the explorer's snapshot day.
function homeNow() {
  if (META.serve) return new Date();
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(META.generated || '');
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : nowDate();
}
function isoToday() { const d = nowDate(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); }
function isoDaysAgo(n) { const d = nowDate(); d.setDate(d.getDate() - n); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); }
function isoMonthsAgo(n) { const d = nowDate(); d.setMonth(d.getMonth() - n, 1); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-01'; }
function filterRange(rows) {
  const r = RANGE, d = w => w.date.slice(0, 10);
  if (r.kind === 'days') { const cut = isoDaysAgo(r.n); return rows.filter(w => d(w) >= cut); }
  if (r.kind === 'months') { const cut = isoMonthsAgo(r.n); return rows.filter(w => d(w) >= cut); }
  if (r.kind === 'ytd') { const y = isoToday().slice(0, 4); return rows.filter(w => w.date.slice(0, 4) === y); }
  if (r.kind === 'since') return rows.filter(w => (!r.since || d(w) >= r.since) && (!r.until || d(w) <= r.until));
  return rows;
}
function applyRange(desc) {
  RANGE = desc;
  W = filterRange(ALL_W);
  closeRange();
  RETURN = null; // A range change is not a Back hop into the previous model scope.
  // Reset before navigation because an unchanged root hash emits no hashchange event.
  resetScopeState();
  go('', '');
  render(false);
}
function rangeLabel() {
  const r = RANGE;
  if (r.kind === 'days') return 'last ' + r.n + 'd';
  if (r.kind === 'months') return 'last ' + r.n + 'm';
  if (r.kind === 'ytd') return isoToday().slice(0, 4);
  if (r.kind === 'since') return (r.since || '…') + '..' + (r.until || 'now');
  return r.label || 'all time';
}
const distinctYears = ws => [...new Set(ws.map(w => w.date.slice(0, 4)))]
  .filter(y => /^\d{4}$/.test(y)).sort().reverse();
const scopeYear = sc => sc.year || null;
// Render directly when mode changes do not change the hash.
function setBrowse(mode) {
  if (typeof WORK_PICK !== 'undefined' && WORK_PICK) closeWorkPick();
  if (mode === 'work') { if (workOn()) { BROWSE = mode; if (curScope().kind === 's') go('', ''); else render(false); } return; }
  if (typeof WORK_DETAIL !== 'undefined') WORK_DETAIL = null;
  if (mode === 'tags') { if (tagsOn()) { BROWSE = mode; render(false); } return; }
  BROWSE = mode;
  FOCUS = mode === 'projects' ? 'projects' : mode === 'harnesses' ? 'harnesses'
    : mode === 'machines' ? 'machines' : 'months';
  const k = curScope().kind;
  const forced = (k === 'y' || k === 'm' || k === 'd') ? 'time'
    : k === 'p' ? 'projects' : (k === 'h' || k === 'H') ? 'harnesses'
    : k === 'M' ? 'machines' : null;
  if (mode === 'harnesses' && forced !== 'harnesses') go('h', '');
  else if (forced && forced !== mode) go('', '');
  else render(false);
}
function scopeWorkflows(sc) {
  if (sc.kind === 'y') return W.filter(w => w.date.startsWith(sc.year));
  if (sc.kind === 'm') return W.filter(w => w.date.startsWith(sc.month));
  if (sc.kind === 'd') return W.filter(w => w.date.startsWith(sc.day));
  if (sc.kind === 'p') return W.filter(w => w.project === sc.project);
  if (sc.kind === 'h') return W.filter(w => (w.source || META.source) === sc.source);
  if (sc.kind === 'M') return W.filter(w => (w.machine || 'unknown') === sc.machine);
  if (sc.kind === 's') return sc.session ? [sc.session] : [];
  return W;
}
// Keep per-scope tab order aligned with the TUI.
function tabsFor(sc) {
  if (typeof workOn !== 'undefined' && workOn() && BROWSE === 'work' && sc.kind !== 's') return ['Work'];
  if (tagsOn() && BROWSE === 'tags' && sc.kind !== 's') return ['Tags'];
  if (sc.kind === 's') {
    const t = ['Overview', 'Subagents'];
    const mine = EXTRAS.id === sc.id;
    if (mine && EXTRAS.loading) t.push('Turns', 'Tools', 'Context');
    else {
      if (mine && EXTRAS.turns.length) t.push('Turns');
      if (mine && EXTRAS.tools.length) t.push('Tools');
      if (mine && EXTRAS.context) t.push('Context');
    }
    return t;
  }
  if (MSUB && MSUB.dim === 'model') return ['Economics', 'Sessions'];
  if (sc.kind === 'h' || sc.kind === 'H') {
    return ['Overview'].concat(META.machines ? ['Machines'] : [], ['Models', 'Projects', 'Sessions']);
  }
  const base = { all: ['Overview', 'Models', 'Projects', 'Sessions'],
    y: ['Overview', 'Models', 'Projects', 'Sessions'],
    m: ['Overview', 'Models', 'Projects', 'Sessions'],
    d: ['Overview', 'Models', 'Projects', 'Sessions'],
    p: ['Overview', 'Models', 'Sessions'],
    M: ['Overview', 'Sessions', 'Models', 'Projects'] }[sc.kind].slice();
  if (META.combined) base.splice(1, 0, 'Harnesses');
  // A machine scope is already one box and needs no machine breakdown tab.
  if (META.machines && sc.kind !== 'M') {
    const cut = base.indexOf('Harnesses');
    base.splice(cut >= 0 ? cut + 1 : 1, 0, 'Machines');
  }
  return base;
}

// Time rows pass tokens so their figure and bar follow the chart metric together.
function sideRow(sel, onclick, lab, n, costV, peak, tokens = null) {
  const v = tokens !== null && byTokens() ? tokens : costV;
  const label = tokens !== null && byTokens() ? (v > 0 ? hTok(v) : '') : moneyLabel(v);
  return h('div', { class: 'row' + (sel ? ' sel' : ''), onclick },
    h('span', { class: 'lab' }, lab),
    n ? h('span', { class: 'n' }, n) : null,
    h('span', { class: 'cost' + (v > 0 ? '' : ' zero') }, label || '·'),
    h('span', { class: 'tb' }, tbar(v, peak)));
}
function sidePane(title, focusKey, rows) {
  return h('section', { class: 'pane' + (FOCUS === focusKey ? ' focus' : ''),
    onclick: () => { FOCUS = focusKey; } }, h('h3', null, title), h('div', { class: 'rows' }, rows));
}
const BROWSE_TABS = [['time', 'Time'], ['projects', 'Projects'], ['harnesses', 'Harnesses'], ['machines', 'Machines']];
function renderSidebar(sc) {
  const side = document.getElementById('side');
  side.textContent = '';
  side.appendChild(h('div', { class: 'mode' },
    h('button', { title: 'Home (.)', onclick: openHome }, 'Home'),
    ...BROWSE_TABS.map(([mode, label]) => h('button', { class: BROWSE === mode ? 'on' : null, onclick: () => setBrowse(mode) }, label)),
    tagsOn() ? h('button', { class: BROWSE === 'tags' ? 'on' : null, onclick: () => setBrowse('tags') }, 'Tags') : null,
    workOn() ? h('button', { class: BROWSE === 'work' ? 'on' : null, onclick: () => setBrowse('work') }, 'Work') : null));
  if (BROWSE === 'work' && workOn()) {
    side.appendChild(sidePane(WORK.incomplete ? 'Work snapshot' : 'Work · all dates', 'months',
      ['open','done','unknown','archived'].map(section => h('button', { class: 'hbtn' + (WORK_SECTION === section ? ' on' : ''),
        onclick: () => { WORK_SECTION = section; WORK_DETAIL = null; render(false); } }, section + ' · ' + WORK.items.filter(i => workSection(i) === section).length))));
    side.appendChild(h('div', { class: 'hint' }, WORK.incomplete ? 'Incomplete, read-only catalog snapshot; not a live agenda.' : 'Open work ignores the accounting date range. Totals include all available nonignored linked roots.'));
    return;
  }
  if (BROWSE === 'harnesses') {
    const rows = sourceRows(W).sort((a, b) => b.cost - a.cost || a.source.localeCompare(b.source));
    const peak = Math.max(...rows.map(r => r.cost), 0);
    side.appendChild(sidePane('Harnesses', 'harnesses', [
      sideRow(sc.kind === 'H', () => go('h', ''), '∑ all harnesses', String(W.length), sum(W, cost), sum(W, cost)),
      rows.map(r => sideRow(sc.kind === 'h' && sc.source === r.source, () => go('h', r.source),
        r.source, String(r.sessions), r.cost, peak))]));
    if (!META.combined) side.appendChild(h('div', { class: 'hint' },
      'This report contains loaded sources only. Run with --harness all to compare harnesses.'));
    return;
  }
  if (BROWSE === 'machines') {
    const rows = machineRows(W).sort((a, b) =>
      ((MMETA[b.machine] || {}).live ? 1 : 0) - ((MMETA[a.machine] || {}).live ? 1 : 0) || b.cost - a.cost);
    const peak = Math.max(...rows.map(r => r.cost), 0);
    side.appendChild(sidePane('Machines', 'machines', [
      sideRow(sc.kind === 'all', () => go('', ''), '∑ all machines', '', sum(W, cost), sum(W, cost)),
      rows.map(r => sideRow(sc.kind === 'M' && sc.machine === r.machine, () => go('M', r.machine),
        ((MMETA[r.machine] || {}).live ? '● ' : '○ ') + r.machine, String(r.sessions), r.cost, peak))]));
    return;
  }
  if (BROWSE === 'projects') {
    const rows = projectRows(W).sort((a, b) => b.cost - a.cost);
    const peak = Math.max(...rows.map(r => r.cost), 0);
    side.appendChild(sidePane('Projects', 'projects', [
      sideRow(sc.kind === 'all', () => go('', ''), '∑ all projects', '', sum(W, cost), sum(W, cost)),
      rows.map(r => sideRow(sc.kind === 'p' && sc.project === r.project,
        () => go('p', r.project), projName(r.project), String(r.sessions), r.cost, peak))]));
    return;
  }
  const years = distinctYears(W);
  const selYear = scopeYear(sc);
  if (years.length > 1) {
    const yr = years.map(y => { const g = W.filter(w => w.date.startsWith(y));
      return { year: y, cost: sum(g, cost), tokens: sum(g, w => w.tokens), sessions: g.length }; });
    const yPeak = Math.max(...yr.map(chartVal), 0);
    side.appendChild(sidePane('Years', 'years', [
      sideRow(!selYear, () => go('', ''), '∑ all years', '', sum(W, cost), sum(W, wChartVal), sum(W, w => w.tokens)),
      yr.map(r => sideRow(selYear === r.year, () => go('y', r.year),
        r.year, String(r.sessions), r.cost, yPeak, r.tokens))]));
  }
  const monthSrc = selYear ? W.filter(w => w.date.startsWith(selYear)) : W;
  const months = monthRows(monthSrc).slice().reverse();
  const mPeak = Math.max(...months.map(chartVal), 0);
  const monthRowsUi = [];
  // Keep an all-time route when the Years panel is absent.
  if (years.length <= 1)
    monthRowsUi.push(sideRow(sc.kind === 'all', () => go('', ''), '∑ all time', '', sum(W, cost), sum(W, wChartVal), sum(W, w => w.tokens)));
  months.forEach(r => monthRowsUi.push(sideRow(sc.month === r.month, () => go('m', r.month),
    r.month, String(r.sessions), r.cost, mPeak, r.tokens)));
  side.appendChild(sidePane(selYear ? 'Months · ' + selYear : 'Months', 'months', monthRowsUi));
  const dayMonth = sc.month || (months.length ? months[0].month : null);
  if (dayMonth) {
    const days = dayRows(W.filter(w => w.date.startsWith(dayMonth))).sort((a, b) => b.day < a.day ? -1 : 1);
    const dPeak = Math.max(...days.map(chartVal), 0);
    side.appendChild(sidePane('Days · ' + dayMonth, 'days',
      days.map(r => sideRow(sc.kind === 'd' && sc.day === r.day, () => go('d', r.day),
        r.day.slice(5), String(r.sessions), r.cost, dPeak, r.tokens))));
  }
}

const pane = (title, ...kids) => h('section', { class: 'pane' }, title ? h('h3', null, title) : null, ...kids);
function tiles(items) {
  return h('div', { class: 'tiles' }, items.map(([k, v, note, moneyish]) =>
    h('div', { class: 'tile' }, h('div', { class: 'k' }, k),
      h('div', { class: 'v' + (moneyish ? ' money' : '') }, v),
      note ? h('div', { class: 'n' }, note) : null)));
}
function statTiles(ws) {
  const st = scopeStats(ws);
  return tiles([
    ['total spend' + (MODE === 'api' ? ' (est.)' : ''), money(st.cost), null, true],
    ['sessions', st.sessions.toLocaleString('en-US'), st.subagents ? '+' + st.subagents.toLocaleString('en-US') + ' subagents' : null],
    ['tokens', hTok(st.tokens)],
    ['active days', st.days.toLocaleString('en-US')],
  ]);
}
function tokenColumns(rows) {
  const columns = [['input', 'Input'], ['cacheRead', 'CacheR'], ['cacheWrite', 'CacheW'], ['output', 'Output']];
  if (rows.some(r => r.reasoning > 0)) columns.push(['reasoning', 'Reason']);
  return columns.map(([key, label]) => ({ key, label, align: 'r',
    fmt: r => r[key] == null ? '-' : hTok(r[key]), cls: 'dim' }));
}
function tokenTotals(rows) {
  return Object.fromEntries(tokenColumns(rows).map(({key}) =>
    [key, rows.some(r => r[key] == null) ? '-' : hTok(sum(rows, r => r[key]))]));
}
function modelsTable(id, rows, collapse, onRow) {
  const totalCost = sum(rows, mCost), totalTok = sum(rows, r => r.tokens);
  // Share always means cost share; a zero-cost table has no denominator.
  const share = r => totalCost > 0 ? mCost(r) / totalCost : null;
  return table(id, [
    { key: 'model', label: 'Model', asc: true, cls: 'grow', fmt: r => modelCell(r.model) },
    { key: 'runs', label: 'Msgs', align: 'r' },
    { key: 'cost', label: 'Cost', align: 'r', sortVal: mCost, fmt: r => moneyCell(mCost(r)) },
    { key: 'share', label: 'Share', align: 'r', sortVal: r => share(r) || 0, fmt: r => share(r) === null ? '-' : [pct(share(r), 1), h('span', { class: 'bar' }, h('i', { style: '--w:' + Math.round(100 * share(r)) + '%' }))] },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
    ...tokenColumns(rows),
  ], rows, { defaultSort: { key: 'cost', desc: true }, collapse: collapse || 25, onRow: onRow || null,
    totals: { model: 'TOTAL', runs: String(sum(rows, r => r.runs)), cost: moneyCell(totalCost),
      tokens: hTok(totalTok), ...tokenTotals(rows) } });
}
// Token economics needs more precision than the shared display percentage.
function tokShare(v, tot) {
  const s = tot > 0 ? 100 * v / tot : 0;
  if (s >= 10 || s === 0) return s.toFixed(0) + '%';
  if (s >= 1) return s.toFixed(1) + '%';
  return s >= 0.005 ? s.toFixed(2) + '%' : '<0.01%';
}

// Keep one token-type colour across both bars and the non-sortable detail table.
function tokenEconomicsPane(ws, label, model) {
  const e = tokenEconomics(ws, model);
  if (!e) return null;
  const approx = e.est || e.tierContextMissing ? '~' : '';
  const SER = tokSeries();
  const rows = TOK_TYPES.map((t, i) => ({ t, i, tok: e.tokens[i], cost: e.cost[i] }))
    .filter(r => r.tok > 0 || r.cost > 0)
    .sort((a, b) => b.cost - a.cost || b.tok - a.tok);
  const stack = (caption, total, get, fmt) => h('div', { class: 'sbar' },
    h('div', { class: 'lbl' }, h('span', null, caption), h('span', null, fmt(total))),
    h('div', { class: 'track' }, rows.map(r => {
      const v = get(r), share = total > 0 ? v / total : 0;
      return h('div', {
        class: 'seg',
        style: 'flex:' + share + ' 0 0;background:' + SER[r.i] + ';color:' + inkOn(SER[r.i]),
        title: r.t + ' · ' + fmt(v) + ' · ' + tokShare(v, total),
      }, share > 0.075 ? tokShare(v, total) : null);
    })));
  const grid = h('div', { class: 'scroll' }, h('table', null,
    h('thead', null, h('tr', null,
      ['Type', 'Tokens', 'Volume', 'Cost', 'Spend'].map((c, i) =>
        h('th', { class: i ? 'r' : null }, c)))),
    h('tbody', null, rows.map(r => h('tr', null,
      h('td', null, h('span', { class: 'lgd', style: 'background:' + SER[r.i] }), r.t),
      h('td', { class: 'r' }, hTok(r.tok)),
      h('td', { class: 'r' }, tokShare(r.tok, e.totalTokens)),
      h('td', { class: 'r' }, moneyCell(r.cost)),
      h('td', { class: 'r' }, tokShare(r.cost, e.totalCost))))),
    h('tfoot', null, h('tr', null,
      h('td', null, 'TOTAL'), h('td', { class: 'r' }, hTok(e.totalTokens)),
      h('td', null, ''), h('td', { class: 'r' }, approx + money(e.totalCost)),
      h('td', null, '')))));
  const body = h('div', null,
    tiles([['spend · list rates', approx + money(e.totalCost), null, true],
      ['tokens', hTok(e.totalTokens)]]),
    stack('share of tokens used', e.totalTokens, r => r.tok, hTok),
    stack('share of dollars billed', e.totalCost, r => r.cost, money),
    h('div', { class: 'tk-legend' }, rows.map(r =>
      h('span', null, h('i', { style: 'background:' + SER[r.i] }), r.t))),
    grid);
  const notes = [];
  if (e.est && !(e.estimateReasons || []).length) notes.push('~ a model here has no known list rate — its tokens use a generic estimate');
  if ((e.estimateReasons || []).includes('cache_write_inferred')) notes.push('~ Copilot GPT-5.6+ cache writes inferred from uncached input; recorded tokens unchanged');
  if ((e.estimateReasons || []).includes('copilot_rate_fallback')) notes.push('~ Copilot route rates incomplete or unavailable; fallback list rates estimated');
  if (e.tierContextMissing) notes.push('~ request context sizes unavailable for some tiered usage — base rates estimated');
  if (e.missingCache) notes.push('a model here has no cache-read rate on file — its reads '
    + 'price at $0, so Cache read is understated');
  if (e.local) notes.push(hTok(e.local) + ' local-model tokens excluded — no API rate to price them at');
  return pane('Token economics · ' + label,
    h('div', { class: 'hint' }, 'always at list rates — no backend records which token '
      + 'type your spend went to, so this is the only decomposition there is'),
    body,
    notes.map(n => h('div', { class: 'hint' }, n)));
}

function renderModelEconomics(root, ws, selectedModel) {
  const model = selectedModel || (MSUB && MSUB.dim === 'model' ? MSUB.value : null);
  if (!model) return;
  const rows = selectedModel
    ? ws.filter(w => (DATA.models[w.id] || []).some(r => r.model === model))
    : msubFilter(ws);
  const usage = modelScopeUsage(rows, model);
  const local = WI_LOCAL.has(model);
  root.appendChild(pane('Model · ' + model, tiles([
    ['sessions', rows.length.toLocaleString('en-US')],
    ['messages', usage.runs.toLocaleString('en-US')],
    ['tokens', hTok(usage.tokens)],
    ['list cost', local ? 'local model' : (usage.est ? '~' : '') + money(usage.listCost), null, !local],
  ])));
  const econ = tokenEconomicsPane(rows, model, model);
  if (econ) root.appendChild(econ);
  else root.appendChild(pane('Token economics · ' + model,
    h('div', { class: 'hint' }, 'No API list rate: token volume is shown above without inventing spend.')));
}

// Width follows the live Cost column. Nodes expose depth but not parentage, so all
// subagents share one band and nested executions are marked rather than invented.
const FLAME_SELF_SLOT = 0, FLAME_CHILD_SLOTS = [1, 2, 3, 4];
const NAMED = 0.06;
// Shared with util.DULL_AGENT_NAMES for TUI/web label parity.
const DULL_AGENTS = new Set(['', '-', 'subagent', 'unknown', '(untitled)']);
// Match Renderer._flame_pct at both display boundaries.
function fPct(frac) {
  if (frac >= 1) return '100%';
  if (frac <= 0) return '0%';
  const share = 100 * frac;
  if (share >= 99.5) return '>99%';
  if (share < 0.5) return '<1%';
  return Math.round(share) + '%';
}
// Some OpenCode rows encode a missing agent field as an "(@agent)" title tag.
const FLAME_AGENT_TAG = /\(@([\w.-]+)/;
const flameModel = m => String(m || '').split('/').pop()
  .replace(/-(?:\d{8}|\d{4}-\d{2}-\d{2})$/, '').replace(/-(?:minimal|low|medium|high|xhigh)$/, '');
function flameLabel(n) {
  const agent = (n.agent || '').trim();
  let name = DULL_AGENTS.has(agent.toLowerCase()) ? '' : agent;
  if (!name) {
    const tag = FLAME_AGENT_TAG.exec(n.title || '');
    name = tag ? tag[1] : 'subagent';
  }
  return (n.depth > 1 ? '↳ ' : '') + name;
}
function flameLabels(rows) {
  // User-controlled labels require Map, not prototype-bearing object keys.
  const base = rows.map(flameLabel), n = new Map();
  base.forEach(l => n.set(l, (n.get(l) || 0) + 1));
  const many = l => n.get(l) > 1;
  if (!base.some(many)) return base;
  for (const end of [16, 19]) {
    const stamped = base.map((l, i) => many(l) ? (l + ' ' + (rows[i].date || '').slice(11, end)).trim() : l);
    if (new Set(stamped).size === stamped.length) return stamped;
  }
  const seen = new Set();
  return base.map((l, i) => {
    let name = many(l) ? l + ' #' + (i + 1) : l;
    while (seen.has(name)) name += ' ·';
    seen.add(name);
    return name;
  });
}
function sessionFlame(nodes) {
  if (!nodes || !nodes.length) return null;
  const paid = nodes.reduce((a, n) => a + mCost(n), 0);
  // A zero-cost hierarchy falls back to token width instead of rendering blank.
  const unit = paid > 0 ? 'cost' : 'tokens';
  const val = n => unit === 'cost' ? mCost(n) : n.tokens;
  const total = unit === 'cost' ? paid : nodes.reduce((a, n) => a + n.tokens, 0);
  if (!(total > 0)) return null;
  const segments = [];
  const own = nodes.filter(n => !n.depth).reduce((a, n) => a + val(n), 0);
  const rootNode = nodes.find(n => !n.depth);
  if (own > 0) segments.push({ label: 'root (self)', agent: 'root (self)',
    model: flameModel(rootNode && rootNode.model), value: own, share: own / total,
    slot: FLAME_SELF_SLOT, depth: 0 });
  // Python orders title ties by Unicode code point; JS string comparison uses UTF-16.
  const byTitle = (a, b) => {
    const x = Array.from(String(a.title)), y = Array.from(String(b.title));
    for (let i = 0; i < Math.min(x.length, y.length); i++) {
      const d = y[i].codePointAt(0) - x[i].codePointAt(0);
      if (d) return d;
    }
    return y.length - x.length;
  };
  const kids = nodes.filter(n => n.depth > 0)
    .sort((a, b) => val(b) - val(a) || b.tokens - a.tokens || byTitle(a, b));
  const drawn = kids.filter(n => val(n) > 0), labels = flameLabels(drawn);
  drawn.forEach((n, i) => segments.push({ label: labels[i], agent: flameLabel(n),
    model: flameModel(n.model), value: val(n), share: val(n) / total,
    slot: FLAME_CHILD_SLOTS[i % FLAME_CHILD_SLOTS.length], depth: n.depth }));
  // Approximation applies only to visible cost widths; token widths were never priced.
  const models = new Set(segments.map(s => s.model).filter(Boolean));
  return { segments, total, unit,
    est: unit === 'cost' && MODE === 'api' && nodes.some(n => !n.real && val(n) > 0),
    deep: drawn.filter(n => n.depth > 1).length, silent: kids.length - drawn.length,
    selfShare: own / total, oneModel: models.size === 1 ? [...models][0] : '' };
}
function flamePane(nodes) {
  const f = sessionFlame(nodes);
  if (!f || !f.segments.length) return null;
  const SER = tokSeries(), fmt = f.unit === 'cost' ? money : hTok, approx = f.est ? '~' : '';
  const kids = f.segments.filter(s => s.depth > 0);
  const own = f.total - kids.reduce((a, s) => a + s.value, 0);
  const parts = kids.length
    ? ['root kept ', h('b', null, fPct(f.selfShare)), ' (' + fmt(own) + ') · ',
       kids.length + ' subagent' + (kids.length === 1 ? '' : 's') + ' split ' + fmt(kids.reduce((a, s) => a + s.value, 0))]
    : ['root kept all ' + approx + fmt(f.total) + ' — no subagent recorded a share'];
  if (kids.length > 1) parts.push(' · biggest ' + kids[0].agent + ' ' + fPct(kids[0].share));
  const band = h('div', { class: 'track' }, f.segments.map(s => h('div', {
    class: 'seg',
    style: 'flex:' + s.share + ' 0 0;background:' + SER[s.slot] + ';color:' + inkOn(SER[s.slot]),
    title: s.label + (s.model ? ' · ' + s.model : '') + ' · ' + fmt(s.value) + ' · ' + fPct(s.share),
  }, s.share > NAMED ? fPct(s.share) : null)));
  const labelRow = textOf => h('div', { class: 'names' }, f.segments.map(s =>
    h('div', { style: 'flex:' + s.share + ' 0 0;color:' + SER[s.slot] },
      s.share > NAMED ? textOf(s) : null)));
  const notes = [];
  if (f.unit !== 'cost') notes.push('nothing here recorded a cost, so width is TOKENS — press $ to divide list-price dollars instead');
  else if (f.est) notes.push('widths include list-price estimates for what recorded no cost');
  if (f.deep) notes.push(f.deep + ' execution' + (f.deep === 1 ? '' : 's') + ' ran under another subagent (↳) — shown alongside, since the tree records depth but not parents');
  if (f.silent) notes.push(f.silent + ' subagent' + (f.silent === 1 ? '' : 's') + ' recorded no '
    + (f.unit === 'cost' ? 'spend' : 'tokens') + ' — no width to draw, still in the table below');
  const rest = f.segments.filter(s => !(s.share > NAMED));
  const caption = 'session · width = ' + (f.unit === 'cost' ? 'dollars' : 'tokens')
    + (f.oneModel ? ' · all on ' + f.oneModel : '');
  return pane('Where the money went · ' + approx + fmt(f.total),
    h('div', { class: 'flame-head' }, ...parts),
    h('div', { class: 'flame' },
      h('div', { class: 'lbl' }, h('span', null, caption), h('span', null, approx + fmt(f.total))),
      band, labelRow(s => s.agent),
      f.oneModel ? null : labelRow(s => s.model)),
    rest.length ? h('div', { class: 'tk-legend' }, rest.map(s =>
      h('span', { title: fmt(s.value) + ' · ' + fPct(s.share) }, h('i', { style: 'background:' + SER[s.slot] }),
        s.label + (!f.oneModel && s.model ? ' ' + s.model : '')))) : null,
    notes.map(n => h('div', { class: 'hint' }, n)));
}

function projectsTable(id, ws, collapse, onRow) {
  const rows = projectRows(ws);
  const peak = Math.max(...rows.map(r => r.cost), 0);
  // undefined drills to project scope; null is read-only; a function drills in place.
  return table(id, [
    { key: 'project', label: 'Project', asc: true, sortVal: r => projName(r.project).toLowerCase(),
      fmt: r => [projName(r.project), ' ', h('span', { class: 'mut' }, shortPath(r.project))], cls: 'grow' },
    { key: 'sessions', label: 'Sessions', align: 'r' },
    { key: 'cost', label: 'Cost', align: 'r', fmt: r => barCell(r.cost, peak) },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
    { key: 'last', label: 'Last active', align: 'r', fmt: r => h('span', { class: 'dim' }, dt(r.last).slice(0, 10)) },
  ], rows, { defaultSort: { key: 'cost', desc: true }, collapse: collapse || 25,
    onRow: onRow === undefined ? (r => { go('p', r.project); }) : onRow });
}
function refocusFilter() {
  const el = document.getElementById('filter-input');
  if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
}
function setFilter(v) { FILTER = v; TAG_SUGGEST = 0; render(false); refocusFilter(); }
function filterInput() {
  const input = h('input', { class: 'filter', id: 'filter-input', value: FILTER, autocomplete: 'off',
    placeholder: tagsOn() ? 'filter sessions… #tag' : 'filter sessions…', 'aria-label': 'filter sessions',
    oninput: e => setFilter(e.target.value) });
  input.addEventListener('keydown', e => {
    const rows = tagSuggestions();
    if (!rows.length) return;
    if (e.key === 'Tab') {
      e.preventDefault(); completeTagSuggestion(rows[TAG_SUGGEST % rows.length]);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault(); TAG_SUGGEST = (TAG_SUGGEST + (e.key === 'ArrowDown' ? 1 : rows.length - 1)) % rows.length;
      render(false); refocusFilter();
    }
  });
  return h('span', { class: 'fbox' }, input, tagSuggestBox());
}
function sessionCols(model) {
  const cols = [
    { key: 'date', label: 'Date', align: 'r', fmt: r => h('span', { class: 'dim' }, dt(r.date)) },
    { key: 'dur', label: 'Worked', align: 'r', sortVal: r => r.dur || 0,
      fmt: r => r.dur == null ? h('span', { class: 'mut' }, '·') : h('span', { class: 'dim' }, hDur(r.dur)) },
    { key: 'title', label: 'Title', asc: true, sortVal: r => r.title.toLowerCase(), cls: 'grow',
      fmt: tagsOn() || workOn() ? (r => [r.title, tagChips(r, true), workSessionControls(r)]) : undefined },
    { key: 'project', label: 'Project', asc: true, sortVal: r => projName(r.project).toLowerCase(), fmt: r => h('span', { class: 'dim' }, projName(r.project)) },
  ];
  if (tagsEditable()) cols.unshift({ key: 'selected', label: 'Select',
    fmt: r => {
      const box = stopRowKeys(h('input', { type: 'checkbox', 'aria-label': 'Select ' + r.title }));
      box.checked = TAG_SELECTED.has(r.key);
      box.addEventListener('click', e => e.stopPropagation());
      box.addEventListener('change', () => {
        if (box.checked && TAG_SELECTED.size >= 500) { box.checked = false; return; }
        box.checked ? TAG_SELECTED.set(r.key, tagRev(r.key)) : TAG_SELECTED.delete(r.key);
        render(false);
      });
      return box;
    } });
  if (model) cols.push(
    { key: 'modelCost', label: 'Model list', align: 'r',
      fmt: r => [r.modelEst ? '~' : null, moneyCell(r.modelCost)] },
    { key: 'modelTokens', label: 'Model tok', align: 'r', fmt: r => hTok(r.modelTokens) },
    { key: 'cost', label: 'Session cost', align: 'r', sortVal: cost, fmt: r => moneyCell(cost(r)) });
  else cols.push(
    { key: 'cost', label: 'Cost', align: 'r', sortVal: cost, fmt: r => moneyCell(cost(r)) },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) });
  cols.push({ key: 'subagents', label: 'Subagents', align: 'r', fmt: r => r.subagents || h('span', { class: 'mut' }, '·') });
  if (META.combined) cols.push({ key: 'source', label: 'Hns', asc: true, fmt: r => h('span', { class: 'mut' }, r.source) });
  if (META.machines) cols.push({ key: 'machine', label: 'Machine', asc: true, fmt: r => h('span', { class: 'mut' }, r.machine || '?') });
  return cols;
}
function sessionsTable(id, ws, model) {
  let rows = ws;
  rows = textFiltered(ws);
  if (tagsOn()) {
    TAG_BASE = rows;
    rows = tagFilter() ? uniqueTagRoots(rows.filter(tagMatches)) : rows;
  }
  if (model) rows = rows.map(w => {
    const usage = modelSessionUsage(w, model);
    return { ...w, modelCost: usage.listCost, modelTokens: usage.tokens, modelEst: usage.est };
  });
  const tq = tagQuery();
  const empty = tq && tq.unknown.length && !rows.length
    ? h('div', { class: 'hint' }, 'No tag named ' + tq.unknown.join(', ') + ' — edit the filter.')
    : tagFilter() && !rows.length ? h('div', { class: 'hint' }, 'No sessions match ' + tagFilterLabel() + '.') : null;
  const summary = tagFilter() && rows.length ? h('div', { class: 'hint' }, ...tagSummary(rows)) : null;
  return h('div', null, filterInput(), bulkTagControls(), empty, summary,
    table(id, sessionCols(model), rows, { defaultSort: { key: model ? 'modelCost' : 'cost', desc: true }, collapse: 25,
      rowLabel: tagsOn() ? (r => 'Open session ' + r.title) : undefined,
      onRow: r => { openSession(r.id); } }));
}
// -- experimental session tags (explicit static snapshots are read-only) ----------
let TAGS = DATA.tags || null;
let TAG_SUGGEST = 0;   // highlighted #tag completion
let TAGPICK = null;    // the open tag editor
let TAG_REQ = 0;
let TAG_BASE = [];     // the last session list before the tag filter, for counts
let TAG_SELECTED = new Map(); // exact key => revision captured at selection, never all matches
const tagsOn = () => !!(TAGS && !META.demo);
const tagsEditable = () => !!(tagsOn() && META.serve && TAGS.editable);
const tagFold = v => v.toLocaleLowerCase();
function tagDefs() {
  return (TAGS ? TAGS.defs : []).slice().sort((a, b) => tagFold(a.label) < tagFold(b.label) ? -1 : tagFold(a.label) > tagFold(b.label) ? 1 : 0);
}
function tagLabel(id) { const d = TAGS && TAGS.defs.find(x => x.id === id); return d ? d.label : '?' + id; }
function tagIds(w) { const a = tagsOn() && w.key ? TAGS.assign[w.key] : null; return a ? a.ids : []; }
function tagRev(key) { const a = TAGS && TAGS.assign[key]; return a ? a.rev : 0; }
function tagLabels(w) {
  const ids = tagIds(w);
  const known = ids.filter(id => TAGS.defs.some(d => d.id === id)).map(tagLabel).sort((a, b) => tagFold(a) < tagFold(b) ? -1 : 1);
  return known.concat(ids.filter(id => !TAGS.defs.some(d => d.id === id)).map(id => '?' + id));
}
// `#tag` tokens in the filter box, parsed exactly like the TUI's (annotations.parse_tag_query):
// spaces mean all-of, `|` any-of, an exact name wins over a prefix, `#untagged` means none.
// Mirrors session_tags.label_key: NFC, lower-case (not locale), spaces and _ as -.
// WS mirrors session_tags.WHITESPACE: the whitespace both runtimes agree on.
const TAG_WS = '\t\n\v\f\r    -     　';
const TAG_SPACES = new RegExp('[' + TAG_WS + ']+'), TAG_SEPS = new RegExp('[' + TAG_WS + '_]+', 'g');
const tagTokenKey = v => v.normalize('NFC').replace(new RegExp('^[' + TAG_WS + ']+|[' + TAG_WS + ']+$', 'g'), '').toLowerCase().normalize('NFC').replace(TAG_SEPS, '-');
const tagToken = v => '#' + v.replace(new RegExp('^[' + TAG_WS + ']+|[' + TAG_WS + ']+$', 'g'), '').replace(TAG_SEPS, '-');
let TAGQ_MEMO = null;
function tagQuery() {
  if (!tagsOn()) return null;
  // Keyed on the definitions array: every save that changes names replaces it.
  if (TAGQ_MEMO && TAGQ_MEMO.q === FILTER && TAGQ_MEMO.defs === TAGS.defs) return TAGQ_MEMO.parsed;
  const byKey = new Map();
  TAGS.defs.forEach(d => { const k = tagTokenKey(d.label); byKey.set(k, (byKey.get(k) || []).concat(d.id)); });
  const words = [], groups = [], unknown = [], tokens = FILTER.split(TAG_SPACES).filter(Boolean);
  tokens.forEach(t => {
    if (!t.startsWith('#')) { words.push(t); return; }
    const parts = t.slice(1).split('|').map(p => p.replace(/^#+/, '')).filter(Boolean);
    if (!parts.length) return;
    const group = new Set();
    parts.forEach(part => {
      const key = tagTokenKey(part);
      if (key === 'untagged') group.add('');  // always synthetic, like the TUI
      else if (byKey.has(key)) byKey.get(key).forEach(id => group.add(id));
      else {
        const hits = [...byKey].filter(([k]) => k.startsWith(key)).flatMap(([, ids]) => ids);
        hits.forEach(id => group.add(id));
        if (!hits.length) unknown.push('#' + part);
      }
    });
    groups.push(group);
  });
  const last = tokens[tokens.length - 1];
  const partial = last && !TAG_SPACES.test(FILTER.slice(-1)) && last.startsWith('#') ? last.split('|').pop().replace(/^#+/, '') : null;
  const parsed = { text: words.join(' '), groups, unknown, partial };
  TAGQ_MEMO = { q: FILTER, defs: TAGS.defs, parsed };
  return parsed;
}
function tagFilter() { const q = tagQuery(); return q && q.groups.length ? q : null; }
function filterText() { const q = tagQuery(); return q ? q.text : FILTER; }
function textFiltered(ws) {
  const q = filterText().toLowerCase();
  return q ? ws.filter(w => (w.title + ' ' + w.project + ' ' + w.id).toLowerCase().includes(q)) : ws;
}
function tagMatches(w) {
  const f = tagFilter();
  if (!f) return true;
  const ids = new Set(tagIds(w));
  return f.groups.every(g => [...g].some(id => id ? ids.has(id) : !ids.size));
}
function tagFilterLabel() { return FILTER.split(/\s+/).filter(t => t.length > 1 && t.startsWith('#')).join(' '); }
function tagSuggestions() {
  const q = tagQuery();
  if (!q || q.partial === null || document.activeElement?.id !== 'filter-input' && !TAG_SUGGEST_OPEN) return [];
  const key = tagTokenKey(q.partial), known = new Set(TAGS.defs.map(d => d.id));
  return tagAggregateRows(uniqueTagRoots(TAG_BASE))
    .filter(r => (r.id === null || known.has(r.id)) && tagTokenKey(r.id === null ? 'untagged' : r.label).startsWith(key))
    .sort((a, b) => (a.id === null) - (b.id === null) || b.sessions - a.sessions);
}
let TAG_SUGGEST_OPEN = false;
// Mirrors annotations.complete_tag_query: replace the last alternative being typed.
function completedFilter(q, label) {
  const gaps = [...q.matchAll(new RegExp('[' + TAG_WS + ']+', 'g'))], last = gaps[gaps.length - 1];
  const cut = last ? last.index + last[0].length : 0, tail = q.slice(cut);
  const token = tail.includes('|') ? tail.slice(0, tail.lastIndexOf('|') + 1) + tagToken(label).slice(1) : tagToken(label);
  return q.slice(0, cut) + token + ' ';
}
function completeTagSuggestion(r) { setFilter(completedFilter(FILTER, r.id === null ? 'untagged' : r.label)); }
function tagSuggestBox() {
  TAG_SUGGEST_OPEN = true;
  const rows = tagSuggestions();
  TAG_SUGGEST_OPEN = false;
  if (!rows.length) return null;
  const at = TAG_SUGGEST % rows.length, shown = Math.min(rows.length, 8);
  const start = Math.max(0, Math.min(at - shown + 1, rows.length - shown));
  const more = rows.length - shown;
  return h('div', { class: 'tsug', role: 'listbox', 'aria-label': 'tag suggestions' },
    rows.slice(start, start + shown).map((r, k) => {
      const i = start + k;
      return h('button', { class: i === at ? 'on' : null, role: 'option', 'aria-selected': i === at ? 'true' : 'false', tabindex: '-1',
        onclick: () => completeTagSuggestion(r) },
        h('span', null, r.id === null ? '#untagged' : '#' + r.label),
        h('span', null, r.sessions + (r.sessions === 1 ? ' session' : ' sessions')),
        h('span', null, tagTime(r)),
        h('span', null, tagCost(r)));
    }),
    more > 0 ? h('div', { class: 'tsug-more' }, '+' + more + ' more') : null);
}
function tagSummary(rows) {
  const a = tagAccounting(rows);
  return [a.sessions + (a.sessions === 1 ? ' session' : ' sessions') + ' · ' + (MODE === 'api' ? 'API estimate ' : 'recorded '),
    tagCost(a), ' · agent time ' + tagTime(a)];
}
function stopRowKeys(el) {
  // Chips live inside clickable rows: activating one must not also open the session.
  el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') e.stopPropagation(); });
  return el;
}
function tagChips(w, preview) {
  if (!tagsOn() || !w.key) return null;
  const labels = tagLabels(w);
  const shown = preview ? labels.slice(0, 1) : labels;
  if (!tagsEditable()) return h('span', { class: 'tagbar', title: labels.join(', ') },
    shown.map(l => h('span', { class: 'tag' }, '#' + l)),
    preview && labels.length > shown.length ? h('span', { class: 'tag' }, '+' + (labels.length - shown.length)) : null);
  const open = e => { e.stopPropagation(); openTagEditor(w); };
  const kids = shown.map(l => stopRowKeys(h('button', { class: 'tag', title: 'edit tags', onclick: open }, '#' + l)));
  if (preview && labels.length > 1) kids.push(stopRowKeys(h('button', { class: 'tag', title: labels.map(l => '#' + l).join(' '), onclick: open }, '+' + (labels.length - 1))));
  if (!preview || !labels.length) kids.push(stopRowKeys(h('button', { class: 'tag add', title: 'edit tags', 'aria-label': 'edit tags', onclick: open }, labels.length ? 'edit' : '+ tag')));
  return h('span', { class: 'tagbar' }, kids);
}
function openTagEditor(w) {
  if (!tagsEditable()) return;
  TAGPICK = { kind: 'edit', key: w.key, title: w.title, rev: tagRev(w.key), checked: new Set(tagIds(w)),
    drafts: [], q: '', error: '', conflict: null, pending: false, opener: document.activeElement };
  renderTagPick(true);
}
function closeTagPick() {
  const opener = TAGPICK && TAGPICK.opener;
  TAGPICK = null;
  TAG_REQ += 1;  // a late save response may still update data, never this dialog
  renderTagPick();
  if (opener && opener.isConnected) opener.focus();
}
function tagDraftKey(v) { return tagTokenKey(v); }
function tagTyped(q) { return q.trim().replace(/^#+/, '').trim(); }
function tagPickCommit(q) {
  // Enter in the search box: check the exact match, or stage a new tag.
  const label = tagTyped(q);
  if (!label) return false;
  // An exact spelling wins over the shared key, as in session_tags._owner.
  const hit = TAGS.defs.find(d => d.label === label.normalize('NFC'))
    || TAGS.defs.find(d => tagDraftKey(d.label) === tagDraftKey(label));
  if (hit) TAGPICK.checked.add(hit.id);
  else if (TAGPICK.kind === 'edit' && !TAGPICK.drafts.some(d => tagDraftKey(d) === tagDraftKey(label))) {
    // Count characters like the server (code points after NFC), not UTF-16 units.
    if ([...label.normalize('NFC')].length > 40) { TAGPICK.error = 'Tag names are limited to 40 characters.'; return true; }
    TAGPICK.drafts.push(label);
  }
  TAGPICK.q = '';
  return true;
}
function tagCheckRow(id, label, checked, count, onchange) {
  const box = h('input', { type: 'checkbox' });
  box.checked = checked;
  box.addEventListener('change', () => onchange(box.checked));
  return h('label', { class: 'tp-row' }, box, label, count == null ? null : h('span', { class: 'n' }, count));
}
function renderTagPick(focusSearch) {
  const host = document.getElementById('tagpick');
  if (!TAGPICK) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const tp = TAGPICK;
  const fold = tagFold(tagTyped(tp.q));
  const search = h('input', { class: 'tp-search', id: 'tp-search', placeholder: 'search or create a tag…',
    value: tp.q, 'aria-label': 'search tags' });
  search.addEventListener('input', () => { tp.q = search.value; renderTagPick(true); });
  search.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeTagPick(); }
    else if (e.key === 'Enter') {
      e.preventDefault(); e.stopPropagation();
      if (!tagPickCommit(tp.q)) saveTags();
      else renderTagPick(true);
    }
  });
  const list = h('div', { class: 'tp-list', role: 'group', 'aria-label': 'tags' });
  {
    const current = (TAGS.assign[tp.key] || { ids: [] }).ids;
    const ids = tagDefs().map(d => d.id).concat(current.filter(id => !TAGS.defs.some(d => d.id === id)));
    const typed = tagTyped(tp.q);
    const exact = typed && (TAGS.defs.some(d => tagDraftKey(d.label) === tagDraftKey(typed)) || tp.drafts.some(d => tagDraftKey(d) === tagDraftKey(typed)));
    if (typed && !exact) list.append(h('button', { class: 'tp-create', onclick: () => { tagPickCommit(typed); renderTagPick(true); } }, '+ Create #' + typed));
    ids.filter(id => !fold || tagFold(tagLabel(id)).includes(fold)).forEach(id =>
      list.append(tagCheckRow(id, '#' + tagLabel(id), tp.checked.has(id), null, on => { on ? tp.checked.add(id) : tp.checked.delete(id); })));
    tp.drafts.filter(d => !fold || tagFold(d).includes(fold)).forEach(d =>
      list.append(tagCheckRow(d, '#' + d + ' (new)', true, null, on => { if (!on) { tp.drafts = tp.drafts.filter(x => x !== d); renderTagPick(); } })));
    if (!ids.length && !tp.drafts.length && !typed) list.append(h('div', { class: 'hint' }, 'No tags yet — type a name and press Enter.'));
  }
  const buttons = [
    h('button', { class: 'hbtn primary', onclick: saveTags, disabled: tp.pending ? '' : null }, tp.pending ? 'saving…' : (tp.conflict ? 'replace with mine' : 'apply')),
    tp.conflict ? h('button', { class: 'hbtn', onclick: reloadTagsForConflict }, 'reload and review') : null,
    h('button', { class: 'hbtn', onclick: closeTagPick }, 'cancel')];
  const panel = h('div', { class: 'tr-panel tp-panel' },
    h('div', { class: 'tr-head' }, h('h3', { id: 'tp-title' }, 'Session tags'),
      h('button', { class: 'tr-close', style: 'margin-left:auto', onclick: closeTagPick }, 'esc ✕')),
    h('div', { class: 'tp-note' }, tp.title),
    search, list,
    tp.error ? h('div', { class: 'tp-msg', role: 'alert' }, tp.error) : null,
    h('div', { class: 'tp-foot' }, buttons));
  panel.addEventListener('click', e => e.stopPropagation());
  host.onclick = () => closeTagPick();
  host.appendChild(panel);
  if (focusSearch) { search.focus(); search.setSelectionRange(search.value.length, search.value.length); }
}
function tagsGone() {
  TAGS = null; TAG_SELECTED.clear();
  if (BROWSE === 'tags') BROWSE = 'time';
  closeTagPick(); render(false);
}
function saveTags() {
  const tp = TAGPICK;
  if (!tp || tp.kind !== 'edit' || tp.pending || !tagsEditable()) return;
  tp.error = '';
  tagPickCommit(tp.q);
  if (tp.error) { renderTagPick(true); return; }  // a refused name must not be dropped silently
  tp.pending = true;
  const req = ++TAG_REQ, key = tp.key;
  renderTagPick();
  fetch('/api/tags', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, expected: tp.rev, tagIds: [...tp.checked], create: tp.drafts }) })
    .then(r => r.json().catch(() => ({ ok: false, code: 'bad_response', message: 'unexpected server response' })))
    .then(x => {
      if (req !== TAG_REQ || TAGPICK !== tp) return;
      if (x.defs && TAGS) TAGS.defs = x.defs;
      if (x.ok && TAGS) TAGS.assign[key] = x.assignment;  // authoritative for that key only
      if (x.revision != null && TAGS) TAGS.revision = x.revision;
      if (x.code === 'disabled') { tagsGone(); return; }
      if (req !== TAG_REQ || !TAGPICK) { render(false); return; }
      if (x.ok) { closeTagPick(); render(false); return; }
      tp.pending = false;
      if (x.code === 'stale' && x.current) {
        tp.conflict = x.current; tp.rev = x.current.rev;
        tp.error = 'Changed elsewhere (now ' + (x.current.ids.map(id => '#' + tagLabel(id)).join(' ') || 'no tags') + '). Apply again to replace it, or reload and review.';
      } else tp.error = 'Not saved: ' + (x.message || 'error');
      renderTagPick();
    })
    .catch(() => {
      if (req !== TAG_REQ || !TAGPICK) return;
      tp.pending = false; tp.error = 'Not saved: the OpenTab server is unreachable.';
      renderTagPick();
    });
}
function reloadTagsForConflict() {
  const tp = TAGPICK, req = ++TAG_REQ;
  fetch('/api/tags').then(r => r.json()).then(x => {
    if (req !== TAG_REQ || TAGPICK !== tp) return;
    if (!x.tags) { tagsGone(); return; }
    TAGS = x.tags;
    if (req !== TAG_REQ || TAGPICK !== tp) { render(false); return; }
    tp.checked = new Set(tagRev(tp.key) ? TAGS.assign[tp.key].ids : []);
    tp.rev = tagRev(tp.key); tp.conflict = null; tp.error = '';
    render(false); renderTagPick();
  }).catch(() => { if (TAGPICK === tp) { tp.error = 'Could not reload tags.'; renderTagPick(); } });
}
function uniqueTagRoots(ws) {
  const roots = new Map();
  ws.forEach(w => { if (w.key && !roots.has(w.key)) roots.set(w.key, w); });
  return [...roots.values()];
}
function tagAccounting(ws) {
  const roots = uniqueTagRoots(ws), measured = roots.filter(w => w.dur != null),
    priced = roots.filter(w => cost(w) != null && (cost(w) !== 0 || !w.unpriced));
  return { sessions: roots.length, seconds: sum(measured, w => w.dur), timeMeasured: measured.length,
    cost: sum(priced, cost), costMeasured: priced.length, unpriced: sum(roots, w => w.unpriced || 0),
    approximate: roots.filter(w => (DATA.models[w.id] || []).some(r => r.tokens > 0 &&
      (WI_UNPRICED.has(r.model) || (r.estimateReasons || []).length || unknownTierContext(r)))).length };
}
// Coverage shows only when some sessions lack data; a missing value is "—", never zero.
const tagPart = (n, a) => 0 < n && n < a.sessions ? ' (' + n + '/' + a.sessions + ')' : '';
function tagTime(a) { return (a.timeMeasured ? hDur(a.seconds) : '—') + tagPart(a.timeMeasured, a); }
function tagCost(a) {
  const mark = MODE === 'api' ? (a.approximate ? ['~', 'some sessions use fallback rates or partial context'] : null)
    : a.unpriced ? ['!', 'some usage has no recorded cost'] : null;
  const text = (a.costMeasured ? money(a.cost) : '—') + tagPart(a.costMeasured, a);
  return mark ? h('span', { title: mark[1] }, text + ' ' + mark[0]) : text;
}
function tagAggregateRows(ws) {
  const roots = uniqueTagRoots(ws), ids = new Set(tagDefs().map(d => d.id));
  roots.forEach(w => tagIds(w).forEach(id => ids.add(id)));
  return [...ids, null].map(id => {
    const matches = roots.filter(w => id === null ? !tagIds(w).length : tagIds(w).includes(id));
    return { id, label: id === null ? 'Untagged' : tagLabel(id), roots: matches, ...tagAccounting(matches) };
  });
}
function renderTagsBrowse(sc, ws) {
  const root = document.getElementById('view');
  root.textContent = '';
  TAG_BASE = uniqueTagRoots(msubFilter(ws));
  TAG_BASE = textFiltered(TAG_BASE);
  root.appendChild(pane('Tags · ' + scopeLabel(sc) + ' · ' + rangeLabel(),
    h('div', { class: 'hint' }, 'A session can carry several tags, so rows overlap and do not add up.'),
    table('tag-totals', [
      { key: 'label', label: 'Tag', asc: true },
      { key: 'sessions', label: 'Sessions', align: 'r' },
      { key: 'seconds', label: 'Agent time', fmt: tagTime },
      { key: 'cost', label: MODE === 'api' ? 'API estimate' : 'Recorded cost', fmt: tagCost },
      { key: 'maintenance', label: '', fmt: r => tagsEditable() && r.id !== null && TAGS.defs.some(d => d.id === r.id)
        ? [stopRowKeys(h('button', { class: 'hbtn', onclick: e => { e.stopPropagation(); openTagMaintenance(r.id, 'rename'); } }, 'rename')),
           stopRowKeys(h('button', { class: 'hbtn', onclick: e => { e.stopPropagation(); openTagMaintenance(r.id, 'delete'); } }, 'delete'))] : null },
    ], tagAggregateRows(TAG_BASE), { defaultSort: { key: 'cost', desc: true }, collapse: 1000,
      rowLabel: r => 'Filter sessions by ' + (r.id === null ? '#untagged' : tagToken(r.label)),
      onRow: r => { FILTER = (r.id === null ? '#untagged' : tagToken(r.label)) + ' '; render(false); } })));
  root.appendChild(pane('Sessions', sessionsTable('tag-sessions', TAG_BASE)));
}
function bulkTagControls() {
  if (!tagsEditable()) return null;
  return h('span', { class: 'tagbar' }, h('span', null, TAG_SELECTED.size + ' selected roots (not all matches)'),
    h('button', { class: 'hbtn', disabled: TAG_SELECTED.size ? null : '', onclick: () => openBulkTags('add') }, 'bulk add'),
    h('button', { class: 'hbtn', disabled: TAG_SELECTED.size ? null : '', onclick: () => openBulkTags('remove') }, 'bulk remove'),
    h('button', { class: 'hbtn', onclick: () => { TAG_SELECTED.clear(); render(false); } }, 'clear selection'));
}
function openBulkTags(op) {
  if (!tagsEditable() || !TAG_SELECTED.size) return;
  TAGPICK = { kind: 'bulk', op, targets: Object.fromEntries(TAG_SELECTED), checked: new Set(), q: '',
    pending: false, error: '', opener: document.activeElement };
  renderTagOperation(true);
}
function openTagMaintenance(id, op) {
  if (!tagsEditable()) return;
  const def = TAGS.defs.find(d => d.id === id);
  TAGPICK = { kind: 'maintenance', op, id, expected: def.rev, expectedDocument: TAGS.revision,
    affected: def.affected, label: def.label, pending: false, error: '', opener: document.activeElement };
  renderTagOperation(true);
}
function renderTagOperation(focus) {
  const tp = TAGPICK, host = document.getElementById('tagpick');
  if (!tp) return;
  host.hidden = false; host.textContent = '';
  const input = h('input', { class: 'tp-search', value: tp.label || '', 'aria-label': 'new tag label' });
  input.addEventListener('input', () => { tp.label = input.value; });
  const body = tp.kind === 'bulk' ? tagDefs().map(d => tagCheckRow(d.id, '#' + d.label, tp.checked.has(d.id), null,
    on => { on ? tp.checked.add(d.id) : tp.checked.delete(d.id); }))
    : tp.op === 'rename' ? input : h('div', { class: 'tp-note' }, 'Delete #' + tp.label + ' globally from ' + tp.affected + ' assignments, including retained missing roots? This removes the definition and its memberships.');
  const panel = h('div', { class: 'tr-panel tp-panel' },
    h('h3', { id: 'tp-title' }, tp.kind === 'bulk' ? 'Bulk ' + tp.op + ' · ' + Object.keys(tp.targets).length + ' selected roots' : 'Confirm ' + tp.op),
    h('div', { class: 'tp-list' }, body), tp.error ? h('div', { role: 'alert', class: 'tp-msg' }, tp.error) : null,
    h('div', { class: 'tp-foot' },
      h('button', { class: 'hbtn primary', disabled: tp.pending ? '' : null, onclick: saveTagOperation }, tp.pending ? 'saving…' : 'confirm ' + tp.op),
      h('button', { class: 'hbtn', onclick: closeTagPick }, 'cancel')));
  panel.addEventListener('click', e => e.stopPropagation()); host.onclick = closeTagPick; host.appendChild(panel);
  if (focus) {
    const first = panel.querySelector('input:not([disabled]), button:not([disabled])');
    if (first) first.focus();
  }
}
// Keep an active `#old` filter on a renamed tag, like the TUI's _rename_query_token.
function renameFilterToken(oldLabel, newLabel) {
  const oldKey = tagTokenKey(oldLabel), token = tagToken(newLabel).slice(1);
  FILTER = FILTER.split(new RegExp('([' + TAG_WS + ']+)')).map((word, i) => i % 2 || !word.startsWith('#') ? word
    : '#' + word.slice(1).split('|').map(p => tagTokenKey(p.replace(/^#+/, '')) === oldKey ? token : p).join('|')).join('');
}
function saveTagOperation() {
  const tp = TAGPICK;
  if (!tp || tp.pending || !tagsEditable()) return;
  const body = tp.kind === 'bulk' ? { op: 'bulk', targets: tp.targets, [tp.op]: [...tp.checked] }
    : tp.op === 'rename' ? { op: 'rename', id: tp.id, expected: tp.expected, label: tp.label }
    : { op: 'delete', id: tp.id, expected: tp.expected, expectedDocument: tp.expectedDocument, confirm: true };
  tp.pending = true; tp.error = ''; const req = ++TAG_REQ;
  renderTagOperation();
  fetch('/api/tags', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .then(r => r.json()).then(x => {
      if (req !== TAG_REQ || TAGPICK !== tp) return;
      if (x.code === 'disabled') { tagsGone(); return; }
      if (x.ok) {
        const before = tp.kind === 'maintenance' && tp.op === 'rename' ? tagLabel(tp.id) : null;
        TAGS = x.tags; TAG_SELECTED.clear();
        if (before !== null) renameFilterToken(before, tagLabel(tp.id));
        closeTagPick(); render(false); return;
      }
      tp.pending = false; tp.error = 'Not saved: ' + (x.message || 'error') + (x.code === 'stale' ? '. Cancel, refresh and review the captured targets before retrying.' : '');
      renderTagOperation();
    }).catch(() => {
      if (req !== TAG_REQ || TAGPICK !== tp) return;
      tp.pending = false; tp.error = 'Not saved: server unreachable.'; renderTagOperation();
    });
}
// -- independent experimental Work view ---------------------------------------------
let WORK = DATA.work || null, WORK_SECTION = 'open', WORK_DETAIL = null, WORK_PICK = null, WORK_REQ = 0;
let WORK_SEARCH = '', WORK_SCOPE = { project:'', source:'', machine:'' };
const workOn = () => !!(WORK && !META.demo);
const workEditable = () => !!(workOn() && META.serve && WORK.editable);
function workState(id) { return WORK.states.find(s => s.id === id); }
// Org-style keyword: bold, in the state's shade for the current theme brightness.
function stateChip(id) {
  const s = workState(id), c = s && s.colors ? s.colors[TH.dark ? 0 : 1] : null;
  return h('span', { class: 'wstate' + (s ? '' : ' unknown'), style: c ? 'color:' + c : null }, s ? s.label : 'Unknown · ' + id);
}
function workSection(item) { const state = workState(item.stateId); return item.archived ? 'archived' : !state ? 'unknown' : state.done ? 'done' : 'open'; }
function workMembership(key) { return WORK.memberships[key] || {itemId:null,rev:0}; }
function workItem(id) { return WORK.items.find(i => i.id === id); }
function workKeys(id) { return Object.keys(WORK.memberships).filter(key => WORK.memberships[key].itemId === id); }
function workTotals(item) {
  const keys = workKeys(item.id), roots = new Map(WORK.roots.map(r => [r.key,r]));
  const available = keys.map(k => roots.get(k)).filter(Boolean);
  const costs = available.map(cost).filter(v => v != null && Number.isFinite(v) && v >= 0);
  const times = available.map(r => r.dur).filter(v => v != null && Number.isFinite(v) && v >= 0);
  const linked = WORK.incomplete ? item.linked : keys.length;
  return {linked,available:available.length,unavailable:linked-available.length,
    cost:costs.length ? costs.reduce((a,b)=>a+b,0) : null,costMeasured:costs.length,
    seconds:times.length ? times.reduce((a,b)=>a+b,0) : null,timeMeasured:times.length};
}
function workCoverage(item) {
  const a = workTotals(item);
  return (a.linked ? a.available + '/' + a.linked + ' linked roots available' : 'No linked sessions') +
    ' · Agent time ' + (a.seconds == null ? '—' : hDur(a.seconds)) + ' · ' + a.timeMeasured + '/' + a.linked + ' measured' +
    ' · ' + (MODE === 'api' ? 'API estimate ' : 'Recorded cost ') + (a.cost == null ? '—' : money(a.cost)) + ' · ' + a.costMeasured + '/' + a.linked + ' measured';
}
function workRootMatches(root, sc) {
  if (sc.kind === 'p' && root.project !== sc.project || sc.kind === 'h' && root.source !== sc.source || sc.kind === 'M' && root.machine !== sc.machine) return false;
  if (Object.entries(WORK_SCOPE).some(([key,value]) => value && root[key] !== value)) return false;
  const tf = tagFilter();
  if (tf) {
    const ids = new Set(root.tagIds || (TAGS.assign[root.key] || {}).ids || []);
    if (!tf.groups.every(g => [...g].some(id => id ? ids.has(id) : !ids.size))) return false;
  }
  return true;
}
function workRows(sc) {
  const filter = ['p','h','M'].includes(sc.kind) || Object.values(WORK_SCOPE).some(Boolean) || !!tagFilter();
  const roots = WORK.roots.filter(r => workRootMatches(r,sc));
  const eligible = new Set(roots.map(r=>workMembership(r.key).itemId));
  return WORK.items.filter(i => workSection(i) === WORK_SECTION && (!filter || eligible.has(i.id)) &&
    (!WORK_SEARCH || (i.title + ' ' + (i.nextStep || '')).toLowerCase().includes(WORK_SEARCH.toLowerCase())))
    .map(i => ({...i,...workTotals(i)}));
}
function workSelect(label, values, value, change) {
  const select = h('select', {'aria-label':label}, values.map(([id,text]) => h('option', {value:id},text)));
  select.value = value;
  select.addEventListener('change', () => change(select.value));
  return h('label', {class:'tagbar'}, label + ' ', select);
}
function workSessionControls(w) {
  if (!workOn() || !w.key) return null;
  const item = workItem(workMembership(w.key).itemId);
  const root = WORK.roots.find(r => r.key === w.key);
  const buttons = item ? [stopRowKeys(h('button', {class:'tag', onclick:e=>{e.stopPropagation();openWorkDetail(item.id);}},
    [stateChip(item.stateId), ' ' + item.title]))] : [];
  if (workEditable() && root) {
    buttons.push(stopRowKeys(h('button', {class:'tag add', onclick:e=>{e.stopPropagation();openWorkMembership(root);}},item ? 'move / detach' : 'attach work')));
    if (!item) buttons.push(stopRowKeys(h('button', {class:'tag add', onclick:e=>{e.stopPropagation();openWorkEditor(null,root);}},'create work')));
  }
  return h('span', {class:'tagbar'},buttons);
}
function openWorkDetail(id) { if (!workOn() || !workItem(id)) return; closeWorkPick(); WORK_DETAIL=id; BROWSE='work'; if (curScope().kind==='s') go('',''); else render(false); }
function renderWorkBrowse(sc) {
  const view = document.getElementById('view'); view.textContent='';
  if (WORK_DETAIL && workItem(WORK_DETAIL)) { renderWorkDetail(view,workItem(WORK_DETAIL)); return; }
  const search = h('input',{class:'filter','aria-label':'Search work',placeholder:'search work…',value:WORK_SEARCH});
  search.addEventListener('input',()=>{WORK_SEARCH=search.value;render(false); const input=document.getElementById('work-search');if(input)input.focus();});
  search.id='work-search';
  TAG_BASE = WORK.roots;
  const controls = Object.keys(WORK_SCOPE).map(key => workSelect(key,
    [['','all '+key],...([...new Set(WORK.roots.map(r=>r[key]).filter(Boolean))].sort().map(v=>[v,v]))],WORK_SCOPE[key],
    value=>{WORK_SCOPE[key]=value;render(false);}));
  view.appendChild(pane(WORK_SECTION + ' work · ' + (WORK.incomplete ? 'incomplete snapshot' : 'all dates'),
    h('div',{class:'hint'},'Session project/harness/machine/tag filters select items having an eligible linked root; item totals retain every available nonignored linked root, across all dates. Whole-session assignment is approximate. Agent time is summed active time, including parallel work.'),
    search,controls,workEditable()?h('button',{class:'hbtn',onclick:()=>openWorkEditor()},'create empty work item'):null,
    WORK.error ? h('div',{role:'alert'},WORK.error) : null,
    table('work-items',[
      {key:'title',label:'Work',asc:true},{key:'stateId',label:'State',fmt:i=>stateChip(i.stateId)},
      {key:'linked',label:'Sessions',fmt:i=>i.available+'/'+i.linked+' available'},
      {key:'seconds',label:'Agent time',fmt:i=>(i.seconds==null?'—':hDur(i.seconds))+' · '+i.timeMeasured+'/'+i.linked+' measured'},
      {key:'cost',label:MODE==='api'?'API estimate':'Recorded cost',fmt:i=>(i.cost==null?'—':money(i.cost))+' · '+i.costMeasured+'/'+i.linked+' measured'},
    ],workRows(sc),{defaultSort:{key:'title',desc:false},collapse:100,rowLabel:i=>'Open work '+i.title,onRow:i=>openWorkDetail(i.id)})));
  if (!workRows(sc).length) view.appendChild(h('div',{class:'hint'},'No '+WORK_SECTION+' items match. Change the section or clear session filters.'));
}
function renderWorkDetail(view,item) {
  const state = workState(item.stateId), keys=workKeys(item.id);
  const rootMap = new Map(WORK.roots.map(r=>[r.key,r]));
  view.appendChild(pane(item.title,
    h('button',{class:'hbtn',onclick:()=>{WORK_DETAIL=null;render(false);}},'Back to '+WORK_SECTION+' work'),
    h('div',null,stateChip(item.stateId),item.archived?' · archived':''),
    h('div',{class:'hint'},workCoverage(item)),
    WORK.incomplete ? h('div',{class:'hint'},'Incomplete catalog snapshot. Missing/omitted memberships have no links or reconstructed usage; this is not a live agenda.') :
      h('div',null,h('h3',null,'Next step'),h('div',{style:'white-space:pre-wrap;overflow-wrap:anywhere'},item.nextStep || 'No next step authored.')),
    workEditable()?h('div',{class:'tagbar'},
      h('button',{class:'hbtn',onclick:()=>openWorkEditor(item)},'edit title / next step / state'),
      h('button',{class:'hbtn',onclick:()=>openWorkMembership(null,item.id)},'attach session'),
      h('button',{class:'hbtn',onclick:()=>openWorkAction(item,{archived:!item.archived})},item.archived?'unarchive':'archive'),
      workSection(item)!=='open'?h('button',{class:'hbtn',onclick:()=>{
        const open=WORK.states.find(s=>!s.done); if(open)openWorkAction(item,{stateId:open.id,archived:false});else openWorkEditor(item);
      }},'reopen'):null):null));
  if (!keys.length) view.appendChild(h('div',{class:'hint'},WORK.incomplete?'No in-catalog linked sessions.':'Empty item: attach a session when work starts.'));
  view.appendChild(table('work-roots',[
    {key:'title',label:'Linked session',fmt:r=>r.title || 'Unavailable retained root'},
    {key:'source',label:'Harness'},{key:'machine',label:'Machine'},
    {key:'date',label:'Started',fmt:r=>r.date || '—'},
    {key:'availability',label:'Availability / handoff',fmt:r=>r.missing?'Missing, ignored, unloaded or ambiguous root; usage unavailable':
      [h('span',null,'Available'),r.resume?h('button',{class:'hbtn',onclick:()=>openWorkHandoff(r)},'copy resume command'):META.serve?h('span',{class:'hint'},r.resumeReason):null,
       ALL_W.filter(w=>w.id===r.id).length===1 && ALL_W.some(w=>w.key===r.key)?h('button',{class:'hbtn',onclick:()=>openSession(r.id)},'session detail'):h('span',{class:'hint'},'Outside ordinary accounting catalog or ambiguous detail identity')]},
    {key:'actions',label:'',fmt:r=>workEditable()?h('div',{class:'tagbar'},
      h('button',{class:'hbtn',onclick:()=>openWorkDetach(r.key)},'detach'),
      !r.missing?h('button',{class:'hbtn',onclick:()=>openWorkMembership(r)},'move explicitly'):null):null},
  ],keys.map(key=>rootMap.get(key)||{key,missing:true}),{collapse:100}));
}
function closeWorkPick() {
  const opener=WORK_PICK&&WORK_PICK.opener;WORK_PICK=null;WORK_REQ++;
  const host=document.getElementById('workpick');host.hidden=true;host.textContent='';
  if(opener&&opener.isConnected)opener.focus();
}
function startWorkPick(fields) { closeWorkPick();WORK_PICK={...fields,pending:false,error:'',conflict:false,opener:document.activeElement};renderWorkPick(true); }
function openWorkEditor(item=null,root=null) {
  if(!workEditable())return;
  startWorkPick({kind:item?'edit':'create',id:item&&item.id,key:root&&root.key,
    expected:item?item.rev:root?workMembership(root.key).rev:0,
    title:item?item.title:root?root.title:'',nextStep:item?item.nextStep:'',stateId:item?item.stateId:(WORK.states[0]||{}).id});
}
function openWorkAction(item,fields) { if(workEditable())startWorkPick({kind:'action',id:item.id,expected:item.rev,fields,title:item.title}); }
function openWorkDetach(key) { if(workEditable())startWorkPick({kind:'detach',key,expected:workMembership(key).rev,title:'Detach this exact linked root?'}); }
function openWorkMembership(root=null,id=null) {
  if(!workEditable())return;
  const selected=root||WORK.roots[0],key=selected&&selected.key;
  if(!key)return;
  const membership=workMembership(key);
  startWorkPick({kind:'membership',key,expected:membership.rev,from:membership.itemId,id:id||(WORK.items.find(i=>i.id!==membership.itemId)||{}).id,fixedRoot:!!root});
}
function openWorkHandoff(root) { if(workOn()&&META.serve&&root.resume)startWorkPick({kind:'handoff',command:root.resume,title:root.title}); }
function renderWorkPick(focus=false) {
  const tp=WORK_PICK,host=document.getElementById('workpick');if(!tp)return;
  host.hidden=false;host.textContent='';const fields=[];
  function text(field,label,multiline=false) {
    const input=h(multiline?'textarea':'input',{class:'tp-search',value:tp[field]||'','aria-label':label,maxlength:field==='title'?200:2000,disabled:tp.pending?'':null});
    if(multiline)input.value=tp[field]||'';
    input.addEventListener('input',()=>{tp[field]=input.value;});return h('label',null,label,input);
  }
  if(tp.kind==='create'||tp.kind==='edit') {
    fields.push(text('title','Title'),text('nextStep','Next step',true),workSelect('State',
      WORK.states.map(s=>[s.id,s.label]).concat(workState(tp.stateId)?[]:[[tp.stateId,'Unknown · '+tp.stateId]]),tp.stateId,value=>{tp.stateId=value;}));
  } else if(tp.kind==='membership') {
    fields.push(tp.fixedRoot?h('div',null,(WORK.roots.find(r=>r.key===tp.key)||{}).title):workSelect('Root',WORK.roots.map(r=>[r.key,r.title+' · '+r.source+' · '+r.machine]),tp.key,key=>{
      tp.key=key;tp.expected=workMembership(key).rev;tp.from=workMembership(key).itemId;renderWorkPick();
    }),workSelect('Target item',WORK.items.filter(i=>i.id!==tp.from).map(i=>[i.id,i.title]),tp.id,id=>{tp.id=id;}));
    fields.push(h('div',{class:'hint'},tp.from?'Explicit move from '+(workItem(tp.from)||{title:'unknown item'}).title+'. The root will have one primary owner.':'Attach this exact root to the selected item.'));
    fields.push(h('button',{class:'hbtn',onclick:()=>openWorkDetach(tp.key)},'detach from current item'));
  } else if(tp.kind==='handoff') {
    const command=h('textarea',{'aria-label':'Resume command',readonly:''});command.value=tp.command;
    fields.push(h('div',{class:'hint'},'Paste this exact-session command in your terminal. OpenTab does not execute it.'),command,
      h('button',{class:'hbtn',onclick:()=>{if(typeof navigator!=='undefined'&&navigator.clipboard)navigator.clipboard.writeText(tp.command).catch(()=>{command.focus();command.select();});else{command.focus();command.select();}}},'copy command'));
  } else fields.push(h('div',null,tp.title),tp.fields?h('div',{class:'hint'},
    'stateId' in tp.fields?'Reopen as '+((workState(tp.fields.stateId)||{}).label||tp.fields.stateId)+'.':
    tp.fields.archived?'Archive: hidden from open work; state, next step and links are kept.':'Unarchive: back to its state\'s section.'):null);
  const panel=h('div',{class:'tr-panel tp-panel'},h('h3',{id:'wp-title'},tp.kind==='handoff'?'Resume handoff':tp.kind==='membership'?(tp.from?'Confirm explicit move':'Attach session'):'Work item · '+tp.kind),fields,
    tp.error?h('div',{role:'alert',class:'tp-msg'},tp.error):null,
    h('div',{class:'tp-foot'},tp.kind!=='handoff'?h('button',{class:'hbtn primary',disabled:tp.pending||tp.conflict?'':null,onclick:saveWorkPick},tp.pending?'saving…':tp.kind==='membership'&&tp.from?'confirm move':'confirm save'):null,
      tp.conflict?h('button',{class:'hbtn',onclick:reloadWorkConflict},'reload and review'):null,h('button',{class:'hbtn',onclick:closeWorkPick},'cancel')));
  panel.addEventListener('click',e=>e.stopPropagation());host.onclick=closeWorkPick;host.appendChild(panel);
  if(focus){const first=panel.querySelector('input:not([disabled]), textarea:not([disabled]), select:not([disabled]), button:not([disabled])');if(first)first.focus();}
}
function workGone() { WORK=null;WORK_DETAIL=null;WORK_SCOPE={project:'',source:'',machine:''};closeWorkPick();if(BROWSE==='work')BROWSE='time';render(false); }
function saveWorkPick() {
  const tp=WORK_PICK;if(!tp||tp.pending||tp.conflict||!workEditable()||tp.kind==='handoff')return;
  let body;
  if(tp.kind==='create')body={op:'create',title:tp.title,nextStep:tp.nextStep,stateId:tp.stateId,...(tp.key?{key:tp.key,expected:tp.expected}:{})};
  else if(tp.kind==='edit')body={op:'edit',id:tp.id,expected:tp.expected,title:tp.title,nextStep:tp.nextStep,stateId:tp.stateId};
  else if(tp.kind==='action')body={op:'edit',id:tp.id,expected:tp.expected,...tp.fields};
  else if(tp.kind==='detach')body={op:'detach',key:tp.key,expected:tp.expected};
  else body={op:tp.from?'move':'attach',key:tp.key,id:tp.id,expected:tp.expected,...(tp.from?{confirm:true}:{})};
  const req=++WORK_REQ;tp.pending=true;tp.error='';renderWorkPick();
  fetch('/api/work',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()).then(x=>{
    if(req!==WORK_REQ||WORK_PICK!==tp)return;
    if(x.code==='disabled'){workGone();return;}
    if(x.ok){WORK=x.work;if(tp.kind==='create'){WORK_DETAIL=x.id;BROWSE='work';}closeWorkPick();if(curScope().kind==='s'&&tp.kind==='create')go('','');else render(false);return;}
    tp.pending=false;tp.conflict=x.code==='stale'||x.code==='move_required';tp.error='Not saved: '+(x.message||'error')+(tp.conflict?'. Draft retained; reload and review before retrying.':'');renderWorkPick();
  }).catch(()=>{if(req===WORK_REQ&&WORK_PICK===tp){tp.pending=false;tp.error='Not saved: server unreachable.';renderWorkPick();}});
}
function reloadWorkConflict() {
  const tp=WORK_PICK,req=++WORK_REQ;
  fetch('/api/work').then(r=>r.json()).then(x=>{
    if(req!==WORK_REQ||WORK_PICK!==tp)return;
    if(!x.work){workGone();return;}WORK=x.work;
    if(tp.key){const membership=workMembership(tp.key);tp.expected=membership.rev;tp.from=membership.itemId;}
    else {const item=workItem(tp.id);if(!item){tp.error='Item unavailable; cancel this draft.';renderWorkPick();return;}tp.expected=item.rev;}
    tp.conflict=false;tp.error='Authoritative revisions reloaded. Review your retained draft and the current item before confirming.';
    render(false);renderWorkPick();
  }).catch(()=>{if(req===WORK_REQ&&WORK_PICK===tp){tp.error='Could not reload work items.';renderWorkPick();}});
}
function topSessionsTable(id, ws, n) {
  return table(id, sessionCols(), ws, { defaultSort: { key: 'cost', desc: true }, collapse: n,
    onRow: r => { openSession(r.id); } });
}
function sourcesTable(id, ws, onRow) {
  const rows = sourceRows(ws);
  const peak = Math.max(...rows.map(r => r.cost), 0);
  return table(id, [
    { key: 'source', label: 'Harness', asc: true },
    { key: 'sessions', label: 'Sessions', align: 'r' },
    { key: 'cost', label: 'Cost', align: 'r', fmt: r => barCell(r.cost, peak) },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
    ...tokenColumns(rows),
  ], rows, { defaultSort: { key: 'cost', desc: true }, onRow: onRow || null,
    totals: { source: 'TOTAL', sessions: String(sum(rows, r => r.sessions)),
      cost: moneyCell(sum(rows, r => r.cost)), tokens: hTok(sum(rows, r => r.tokens)), ...tokenTotals(rows) } });
}
function machinesTable(id, ws, onRow) {
  const rows = machineRows(ws);
  const peak = Math.max(...rows.map(r => r.cost), 0);
  return table(id, [
    { key: 'machine', label: 'Machine', asc: true, fmt: r => [(MMETA[r.machine] || {}).live ? '● ' : '○ ', r.machine] },
    { key: 'sessions', label: 'Sessions', align: 'r' },
    { key: 'cost', label: 'Cost', align: 'r', fmt: r => barCell(r.cost, peak) },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
  ], rows, { defaultSort: { key: 'cost', desc: true },
    onRow: onRow === undefined ? (r => { go('M', r.machine); }) : onRow });
}

// Shared by Turns and Context; thresholds mirror util.CONTEXT_COMPACT_*.
const isCompaction = (before, after) => before > 50000 && after < before * 0.6;
function turnCompactions(turns) {
  const out = new Map();
  let prev = 0;
  turns.forEach((t, i) => {
    const v = t.ctx || 0;
    if (v <= 0) return;
    if (isCompaction(prev, v)) out.set(i, [prev, v]);
    prev = v;
  });
  return out;
}

function toolNames(value) {
  // Every tool reader shares the same shape gate as util.tool_names.
  if (!Array.isArray(value)) return [];
  return value.filter(t => typeof t === 'string' && t);
}

function shortToolName(tool) {
  if (tool.indexOf('mcp__') === 0) {
    const parts = tool.split('__');
    if (parts.length > 2 && parts[1]) return parts[1] + '/' + parts.slice(2).join('__');
  }
  return tool;
}

function toolLabel(tools, byCount) {
  const counts = new Map();
  toolNames(tools).forEach(t => {
    const n = shortToolName(t);
    counts.set(n, (counts.get(n) || 0) + 1);
  });
  let entries = [...counts.entries()];
  if (byCount) entries.sort((a, b) => b[1] - a[1]);
  return entries.map(([n, c]) => c === 1 ? n : n + ' ×' + c).join(', ');
}

function agentLabel(turns) {
  // Count only delegated turns; main-thread agent labels would mark every prompt.
  const counts = new Map();
  let unnamed = 0;
  (turns || []).forEach(t => {
    if (!t.depth) return;
    const name = String(t.agent || '').trim();
    if (DULL_AGENTS.has(name.toLowerCase())) { unnamed += 1; return; }
    counts.set(name, (counts.get(name) || 0) + 1);
  });
  const parts = [...counts.entries()].sort((a, b) => b[1] - a[1])
    .map(([n, c]) => c === 1 ? n : n + ' ×' + c);
  if (unnamed) parts.push(unnamed === 1 ? 'subagent' : 'subagent ×' + unnamed);
  return parts.join(', ');
}

function turnGroupRows(turns) {
  // Group consecutive runs and address them by ordinal because prompt ids may repeat.
  const groups = [];
  let last = null;
  turns.forEach((t, i) => {
    const key = t.promptId || '';
    if (!groups.length || key !== last) {
      last = key;
      groups.push({ id: key, title: t.promptTitle || '', full: t.promptFull || t.promptTitle || '',
                    tok: [0,0,0,0,0,0], tokAvailable: true,
                    time: t.time || '', turns: 0, tokens: 0, cost: 0, indices: [], calls: 0,
                    tools: [], rows: [], subturns: 0, first: null });
    }
    const g = groups[groups.length - 1];
    g.turns += 1; g.tokens += t.tokens || 0; g.cost += mCost(t); g.indices.push(i);
    if (!Array.isArray(t.tok) || t.tok.length < 5) g.tokAvailable = false;
    else t.tok.forEach((v, j) => { if (j < 6) g.tok[j] += Number(v) || 0; });
    const names = toolNames(t.tools);
    g.calls += names.length;
    if (names.length) g.tools.push(...names);
    g.rows.push(t);
    if (t.depth) g.subturns += 1;
    // Cache share belongs to the first main-thread turn, before later turns are warm.
    if (!t.depth && g.first === null) g.first = t;
  });
  groups.forEach(g => { g.cached = g.first ? g.first.cached : null; g.agents = agentLabel(g.rows); });
  return groups;
}

function turnCostContextStrip(turns, { prompts = false, indices = null } = {}) {
  if (!turns.length) return null;
  const costs = turns.map(t => prompts ? t.cost : mCost(t));
  const contexts = turns.map(t => prompts ? 0 : (t.ctx || 0));
  const unit = prompts ? 'prompt' : 'turn';
  const label = i => unit + ' ' + ((indices ? indices[i] : i) + 1);
  const costPeak = Math.max(...costs, 0);
  const ctxPeak = Math.max(...contexts, 0);
  const hasContext = ctxPeak > 0;
  const VW = 1000, left = 72, right = 8, plotW = VW - left - right;
  const rowH = 35, gap = 18, top = 9, rows = hasContext ? 2 : 1;
  const VH = top + rows * rowH + (rows - 1) * gap + 22;
  const pointLabel = (t, i) => {
    const context = contexts[i] ? hTok(contexts[i]) + ' context'
      : (t.depth ? 'subagent context' : 'no context recorded');
    return label(i) + '\n' + money(costs[i])
      + (hasContext ? ' · ' + context : '');
  };
  const svg = s('svg', { viewBox: '0 0 ' + VW + ' ' + VH, role: 'img' });
  svg.appendChild(s('title', { text: (hasContext ? 'Cost and context' : 'Cost') + ' by ' + unit }));
  svg.appendChild(s('desc', { text: turns.length + ' ' + unit + 's; peak ' + unit + ' cost ' + money(costPeak)
    + (hasContext ? '; peak context ' + hTok(ctxPeak) + ' tokens' : '') + '. '
    + turns.map(pointLabel).join('; ') }));
  const step = plotW / turns.length, bw = Math.max(.7, step * .76);
  const baseline = i => top + i * (rowH + gap) + rowH;
  const points = turns.map((t, i) => s('g', { class: 'turn-point', tip: pointLabel(t, i) },
    s('title', { text: pointLabel(t, i) })));
  [['cost', costPeak, 0, thc('accent'), money],
   ...(hasContext ? [['context', ctxPeak, 1, thc('good'), hTok]] : [])]
    .forEach(([label, peak, row, color, fmt]) => {
      const y = baseline(row);
      svg.appendChild(s('text', { x: left - 9, y: y - rowH / 2 + 4, 'text-anchor': 'end',
        'font-size': 11, fill: thc('mut'), text: label }));
      svg.appendChild(s('line', { x1: left, y1: y, x2: VW - right, y2: y,
        stroke: thc('line'), 'stroke-width': 1 }));
      svg.appendChild(s('text', { x: VW - right, y: y - rowH + 9, 'text-anchor': 'end',
        'font-size': 9.5, fill: thc('mut'), text: 'peak ' + (row ? 'context' : unit) + ' ' + fmt(peak) }));
      turns.forEach((t, i) => {
        const value = row ? contexts[i] : costs[i];
        const height = peak > 0 && value > 0 ? Math.max(1, rowH * value / peak) : 0;
        if (height) points[i].appendChild(s('rect', { x: left + i * step + (step - bw) / 2,
          y: y - height, width: bw, height, rx: Math.min(1.5, bw / 3), fill: color }));
      });
    });
  points.forEach((g, i) => {
    g.appendChild(s('rect', { class: 'hit', x: left + i * step, y: top, width: Math.max(1, step),
      height: VH - top - 16, fill: 'transparent' }));
    svg.appendChild(g);
  });
  const axisY = VH - 3;
  svg.appendChild(s('text', { x: left, y: axisY, 'font-size': 9.5, fill: thc('mut'), text: label(0) }));
  svg.appendChild(s('text', { x: VW - right, y: axisY, 'text-anchor': 'end', 'font-size': 9.5,
    fill: thc('mut'), text: label(turns.length - 1) }));
  return h('div', { class: 'turn-strip' }, svg);
}

// Raw event strings are passed only to h()'s text-node path, never parsed as markup.
// Keep these display caps aligned with tui/trace.py. Full reader events stay intact.
const TRACE_LIMITS = { output: 6, params: 6, value: 10, prose: 40 };
let TRACE = null;
function clearTrace() {
  if (TRACE) TRACE.controller.abort();
  TRACE = null;
}
function openTrace(turn, node = null, restoring = false, replacing = false) {
  clearTrace();
  if (!EXTRAS.traces || !turn.contentKey) return;
  const sc = curScope();
  const request = { session: sc.id, key: turn.contentKey, node, loading: true, events: [],
    error: '', expanded: false, inputs: new Set(), outputs: new Set(), selected: null, controller: new AbortController() };
  TRACE = request;
  if (!restoring) {
    const parent = { ...(history.state || {}), session: sc.id, traceTab: TAB,
      traceGroup: TURN_DRILL, execution: NODE_DRILL, traceNav: TOOL_NAV };
    delete parent.trace;
    if (!replacing) history.replaceState(parent, '', location.hash);
    const state = { ...parent, trace: { key: turn.contentKey, node } };
    if (replacing) history.replaceState(state, '', location.hash);
    else history.pushState(state, '', location.hash);
  }
  const scope = node == null ? EXTRAS : Object.values(EXTRAS.executions || {}).find(x => x.id === node);
  const embedded = scope && scope.sessionTraces;
  if (!META.serve) {
    request.events = embedded && Object.prototype.hasOwnProperty.call(embedded, request.key) ? embedded[request.key]
      : Object.prototype.hasOwnProperty.call(EXTRAS.sessionTraces || {}, request.key) ? EXTRAS.sessionTraces[request.key] : [];
    request.loading = false;
    render(false); return;
  }
  render(false);
  const query = { session: sc.id, key: request.key };
  if (node != null) query.node = node;
  fetch('/api/trace?' + new URLSearchParams(query), { signal: request.controller.signal, cache: 'no-store' })
    .then(r => { if (!r.ok) throw new Error('Trace unavailable'); return r.json(); })
    .then(x => {
      if (TRACE !== request || EXTRAS.id !== request.session || curScope().id !== request.session) return;
      request.events = Array.isArray(x.events) ? x.events : [];
      request.loading = false; render(false);
    }).catch(() => {
      if (TRACE !== request) return;
      request.loading = false; request.error = 'Trace unavailable. Refresh the page and try again.'; render(false);
    });
}
function closeTrace() {
  clearTrace();
  if (history.state && history.state.trace && history.state.traceNav === TOOL_NAV) history.back();
  else render(false);
}
function traceTurns() {
  const scope = TRACE && TRACE.node != null
    ? Object.values(EXTRAS.executions || {}).find(x => x.id === TRACE.node) : EXTRAS;
  return (scope && scope.turns) || [];
}
function stepTraceTurn(delta) {
  if (!TRACE) return;
  const turns = traceTurns(), index = turns.findIndex(t => t.contentKey === TRACE.key);
  if (index < 0) return;
  let next = index + delta;
  while (next >= 0 && next < turns.length && !turns[next].contentKey) next += delta;
  if (next < 0 || next >= turns.length) return;
  if (TRACE.node == null) TURN_DRILL = turnGroupRows(turns).findIndex(g => g.indices.includes(next));
  openTrace(turns[next], TRACE.node, false, true);
  document.querySelector('.trace-controls')?.scrollIntoView({ block: 'start' });
}
function refreshTrace(control) {
  // Replacing the whole detail view briefly empties it and clamps page scroll to
  // the top. Replace only the trace, preserving the clicked control's position.
  const top = control.getBoundingClientRect().top;
  const selector = '[data-trace-focus="' + control.getAttribute('data-trace-focus') + '"]';
  control.closest('.trace-body').replaceWith(tracePane());
  const target = document.querySelector(selector);
  if (target) {
    target.focus({ preventScroll: true });
    window.scrollBy(0, target.getBoundingClientRect().top - top);
  }
}
function stepTraceCall(delta) {
  if (!TRACE) return;
  const calls = TRACE.events.map((e, i) => e.kind === 'tool' ? i : null).filter(i => i != null);
  if (!calls.length) return;
  const pos = TRACE.selected == null ? (delta > 0 ? -1 : calls.length) : calls.indexOf(TRACE.selected);
  TRACE.selected = calls[Math.max(0, Math.min(calls.length - 1, pos + delta))];
  render(false);
  const target = document.querySelector('[data-trace-call="' + TRACE.selected + '"]');
  if (target) { target.focus({ preventScroll: true }); target.scrollIntoView({ block: 'nearest' }); }
}
function traceBlock(value, limit = Infinity, compact = false) {
  // Like the TUI, prose/arguments cap source lines; output previews cap wrapped lines.
  let lines = String(value == null ? '' : value).replace(/\t/g, '    ').split(/\r\n|\r|\n/);
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  if (compact) {
    lines = lines.filter((line, i, all) => line.trim() || (i > 0 && all[i - 1].trim()));
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    const host = document.getElementById('view');
    const width = Math.max(16, Math.floor(((host && host.clientWidth) || 900) / 8) - 10);
    lines = lines.flatMap(line => {
      const chars = Array.from(line), parts = [];
      for (let i = 0; i < chars.length; i += width) parts.push(chars.slice(i, i + width).join(''));
      return parts.length ? parts : [''];
    });
  }
  const hidden = Math.max(0, lines.length - limit);
  return h('div', null, h('pre', { class: 'trace-text' }, lines.slice(0, limit).join('\n')),
    hidden ? h('div', { class: 'hint' }, '… ' + hidden + ' more lines') : null);
}

function tracePane() {
  const t = TRACE;
  if (!t) return null;
  const turns = traceTurns(), index = turns.findIndex(turn => turn.contentKey === t.key);
  const header = h('div', { class: 'trace-controls' },
    h('nav', { class: 'trace-nav', 'aria-label': 'Turn navigation' },
      h('button', { class: 'hbtn', onclick: closeTrace }, 'Back to turns (Esc)'),
      h('div', { class: 'trace-stepper' },
        h('button', { class: 'hbtn', 'aria-label': 'Previous turn', disabled: index <= 0 || !turns.slice(0, index).some(x => x.contentKey) ? '' : null,
          onclick: () => stepTraceTurn(-1) }, '← Previous'),
        h('span', { class: 'trace-position' }, 'Turn ', h('b', null, String(index + 1)), ' of ' + turns.length),
        h('button', { class: 'hbtn', 'aria-label': 'Next turn', disabled: index < 0 || !turns.slice(index + 1).some(x => x.contentKey) ? '' : null,
          onclick: () => stepTraceTurn(1) }, 'Next →'))),
    h('div', { class: 'trace-actions' },
      h('div', { class: 'trace-call-nav', role: 'group', 'aria-label': 'Tool call navigation' },
        h('button', { class: 'hbtn', title: 'Previous tool call ([)', onclick: () => stepTraceCall(-1) }, 'Previous call', h('kbd', null, '[')),
        h('button', { class: 'hbtn', title: 'Next tool call (])', onclick: () => stepTraceCall(1) }, 'Next call', h('kbd', null, ']'))),
      h('button', { class: 'hbtn', 'data-trace-focus': 'expand-all', onclick: e => {
        t.expanded = !t.expanded;
        if (!t.expanded) { t.inputs.clear(); t.outputs.clear(); }
        refreshTrace(e.currentTarget);
      } }, t.expanded ? 'Collapse all' : 'Expand all')));
  const body = h('div', { class: 'trace-body', 'aria-live': 'polite' }, header);
  if (!EXTRAS.records_reasoning) body.appendChild(h('div', { class: 'hint' }, "This harness doesn't record reasoning text."));
  if (t.loading || t.error || !t.events.length) {
    body.appendChild(h('div', { class: 'hint' }, t.loading ? 'Loading trace…' : t.error || 'No recorded trace for this turn.'));
    return body;
  }
  t.events.forEach((event, i) => {
    if (event.kind === 'tool') {
      const expanded = t.expanded || t.outputs.has(i);
      const inputExpanded = t.expanded || t.inputs.has(i);
      const params = Array.isArray(event.params) ? event.params : [];
      const call = h('section', { class: 'trace-call' + (t.selected === i ? ' selected' : ''),
        tabindex: '0', 'data-trace-call': i, 'aria-label': 'Tool call ' + (event.name || '(unknown)'),
        onclick: () => { t.selected = i; } },
        h('h3', null, '▸ ' + (event.name || '(unknown)') + (event.status ? ' · ' + event.status : '')));
      if (event.args || params.length) {
        call.appendChild(h('button', { class: 'hbtn', 'aria-expanded': String(inputExpanded), 'data-trace-focus': 'input-' + i,
          onclick: e => { e.stopPropagation(); if (t.inputs.has(i)) t.inputs.delete(i); else t.inputs.add(i); t.selected = i; refreshTrace(e.currentTarget); },
          disabled: t.expanded ? '' : null }, t.expanded ? 'Arguments · full' : inputExpanded ? 'Arguments · full · collapse' : 'Arguments · preview · expand'));
      }
      if (event.args) call.appendChild(traceBlock(event.args, inputExpanded ? Infinity : TRACE_LIMITS.value));
      params.slice(0, inputExpanded ? params.length : TRACE_LIMITS.params).forEach(([key, value]) => {
        call.appendChild(h('div', { class: 'trace-param' }, h('b', null, String(key) + ':'), traceBlock(value, inputExpanded ? Infinity : TRACE_LIMITS.value)));
      });
      if (!inputExpanded && params.length > TRACE_LIMITS.params) call.appendChild(h('div', { class: 'hint' }, '… ' + (params.length - TRACE_LIMITS.params) + ' more arguments'));
      if (event.output || event.output_dropped) {
        call.appendChild(h('button', { class: 'hbtn', 'aria-expanded': String(expanded), 'data-trace-focus': 'output-' + i,
          onclick: e => { e.stopPropagation(); if (t.outputs.has(i)) t.outputs.delete(i); else t.outputs.add(i); t.selected = i; refreshTrace(e.currentTarget); },
          disabled: t.expanded ? '' : null }, t.expanded ? 'Output · full' : expanded ? 'Output · full · collapse' : 'Output · preview · expand'));
        call.appendChild(traceBlock(event.output || '', expanded ? Infinity : TRACE_LIMITS.output, !expanded));
        if (event.output_dropped) call.appendChild(h('div', { class: 'hint' }, '… ' + event.output_dropped + ' more characters not retained by the reader'));
      }
      body.appendChild(call);
    } else if (event.kind === 'text' || event.kind === 'reasoning') {
      body.appendChild(h('section', { class: 'trace-prose' }, h('h3', null, event.kind === 'reasoning' ? 'Reasoning' : 'Narration'),
        traceBlock(event.text || '', t.expanded ? Infinity : TRACE_LIMITS.prose),
        event.dropped ? h('div', { class: 'hint' }, '… ' + event.dropped + ' more characters not retained by the reader') : null));
    }
  });
  return body;
}
function executionTurnsPane(index) {
  if (!EXTRAS.traces) return h('div', { class: 'hint' }, 'For raw turn traces, enable --allow-raw-content.');
  if (EXTRAS.traceUnavailable) return h('div', { class: 'hint' }, EXTRAS.traceUnavailable);
  if (META.serve && (!META.nodeSnapshot || EXTRAS.nodeSnapshot !== META.nodeSnapshot))
    return h('div', { class: 'hint' }, 'Page snapshot expired. Refresh the page for execution turns.');
  const execution = (EXTRAS.executions || {})[String(index)];
  if (!execution) return h('div', { class: 'hint' }, 'Execution turns not available for this harness.');
  if (TRACE && TRACE.node === execution.id) return tracePane();
  return h('div', null, h('h3', null, 'Execution turns'),
    execution.turns.length ? table('t-execution-turns', [
      { key: 'index', label: 'Turn', asc: true, fmt: r => String(r.index + 1) },
      { key: 'time', label: 'Time', fmt: r => dt(r.time) || '-' },
      { key: 'model', label: 'Model', cls: 'grow' },
      { key: 'tools', label: 'Tools', fmt: r => toolLabel(r.tools, false) || '-' },
      { key: 'cost', label: 'Cost', sortVal: mCost, fmt: r => moneyCell(mCost(r)) },
    ], execution.turns.map((r, index) => ({ ...r, index })), { defaultSort: { key: 'index', desc: false },
      rowLabel: r => 'Open execution turn ' + (r.index + 1), onRow: r => openTrace(r, execution.id) })
    : h('div', { class: 'hint' }, 'No recorded turns in this execution.'));
}

function turnsTable(turns, expiries) {
  const groups = turnGroupRows(turns);
  const comps = turnCompactions(turns);
  const freed = [...comps.values()].reduce((a, [b, af]) => a + b - af, 0);
  const exp = new Map((expiries || []).filter(e => e.cause !== 'reasoning').map(e => [e.i, e]));
  const effSw = new Map((expiries || []).filter(e => e.cause === 'reasoning').map(e => [e.i, e]));
  const burnt = [...exp.values()].reduce((a, e) => a + e.cost, 0);
  const effBurnt = [...effSw.values()].reduce((a, e) => a + e.cost, 0);

  if (TURN_DRILL != null && TURN_DRILL >= 0 && TURN_DRILL < groups.length)
    return turnDrillPane(turns, groups, TURN_DRILL);

  const pct = (v) => v == null ? '·' : Math.round(v * 100) + '%';
  // Optional columns and marker colspan derive from the same rows.
  const hasCalls = groups.some(g => g.calls);
  const hasAgents = groups.some(g => g.subturns);
  const span = 8 + (hasCalls ? 1 : 0) + (hasAgents ? 1 : 0);
  const rows = [];
  let cum = 0;
  // An event on a prompt's first turn happened as the prompt was sent and stays above
  // its row; later ones happened during the prompt's run and nest under it.
  const markers = (i, nested) => {
    const out = [], cls = (base) => base + (nested ? ' nested' : '');
    const c = comps.get(i);
    if (c) out.push(h('tr', { class: cls('compact-row') }, h('td', { colspan: span },
      '▼ context compacted before turn ' + (i + 1) + ' · ' + turns[i].time.slice(5, 16).replace('T', ' ')
      + ' — ' + hTok(c[0]) + ' → ' + hTok(c[1]) + ' (~' + hTok(c[0] - c[1]) + ' freed)')));
    const x = exp.get(i);
    if (x) out.push(h('tr', { class: cls('expiry-row') }, h('td', { colspan: span },
      '❄ cache expired — ' + hDur(x.idle) + ' idle, ' + hTok(x.repaid)
      + ' bought again for ' + money(x.cost) + (x.ttlMin ? ' (guaranteed ' : ' (it lived ') + hDur(x.ttl) + ')')));
    const e = effSw.get(i);
    if (e) out.push(h('tr', { class: cls('expiry-row') }, h('td', { colspan: span },
      '⚙ reasoning effort ' + e.detail + ' — the cache went with it, ' + hTok(e.repaid)
      + ' bought again for ' + money(e.cost))));
    return out;
  };
  groups.forEach((g, n) => {
    cum += g.cost;
    const [opening, ...during] = g.indices;
    if (opening != null) rows.push(...markers(opening, false));
    rows.push(h('tr', { class: 'prompt-row rowlink', title: g.full || null,
        onclick: () => { TURN_DRILL = n; render(false); } },
      h('td', { class: 'r dim' }, String(n + 1)),
      h('td', { class: 'dim' }, (g.time || '').slice(5, 16).replace('T', ' ')),
      h('td', { class: 'grow' }, g.title || '(no preceding prompt)'),
      h('td', { class: 'r dim' }, String(g.turns)),
      ...(hasCalls ? [h('td', { class: 'r dim', title: toolLabel(g.tools, true) || null },
        g.calls ? String(g.calls) : '-')] : []),
      ...(hasAgents ? [h('td', { class: 'dim', title: g.agents || null },
        g.agents ? '↳ ' + g.agents : '-')] : []),
      h('td', { class: 'r dim' }, pct(g.cached)),
      h('td', { class: 'r' }, hTok(g.tokens)),
      h('td', { class: 'r' }, moneyCell(g.cost)),
      h('td', { class: 'r dim' }, money(cum))));
    during.forEach(i => rows.push(...markers(i, true)));
  });
  return h('div', null,
    turnCostContextStrip(groups, { prompts: true }),
    h('div', { class: 'hint' }, groups.length + ' prompts · Cached is context reused at prompt start; low means it paid again'
      + (comps.size ? ' · ▼ ' + comps.size + ' compaction' + (comps.size > 1 ? 's' : '') + ', ~' + hTok(freed) + ' of context freed' : '')
      + (exp.size ? ' · ❄ ' + exp.size + ' cache expir' + (exp.size > 1 ? 'ies' : 'y') + ', ' + money(burnt) + ' spent re-buying context' : '')
      + (effSw.size ? ' · ⚙ ' + effSw.size + ' reasoning-effort switch' + (effSw.size > 1 ? 'es' : '')
        + ', ' + money(effBurnt) + ' spent buying the invalidated cache back' : '')),
    h('div', { class: 'scroll' }, h('table', null,
      h('thead', null, h('tr', null, h('th', { class: 'r' }, '#'), h('th', null, 'Time'),
        h('th', null, 'Prompt'), h('th', { class: 'r' }, 'Turns'),
        ...(hasCalls ? [h('th', { class: 'r' }, 'Calls')] : []),
        ...(hasAgents ? [h('th', null, 'Agents')] : []),
        h('th', { class: 'r' }, 'Cached'),
        h('th', { class: 'r' }, 'Tokens'), h('th', { class: 'r' }, 'Cost'),
        h('th', { class: 'r' }, 'Cumulative'))),
      h('tbody', null, rows))));
}

function turnDrillPane(turns, groups, n) {
  const g = groups[n];
  const pct = (v) => v == null ? '·' : Math.round(v * 100) + '%';
  const hasTools = g.indices.some(i => toolNames(turns[i].tools).length);
  const hasEffort = g.indices.some(i => turns[i].effort);
  let cum = 0;
  const rows = g.indices.map(i => {
    const t = turns[i];
    const owner = TOOL_TURN && TOOL_TURN.turnIndex === i;
    cum += mCost(t);
    const attrs = owner ? { class: 'tool-owner', tabindex: '-1', 'data-tool-focus': 'owner-turn',
      'aria-label': 'Owning turn ' + (i + 1) + ' for selected tool call' } : {};
    if (EXTRAS.traces && t.contentKey) {
      attrs.class = (attrs.class || '') + ' rowlink'; attrs.tabindex = '0';
      if (!owner) attrs['aria-label'] = 'Open trace for turn ' + (i + 1);
      attrs.onclick = e => { if (!e?.target?.closest('details')) openTrace(t); };
      attrs.onkeydown = e => {
        if (e.metaKey || e.ctrlKey || e.altKey || STARTUP_WARNINGS.length || WHATS_NEW_OPEN || THEMEPICK
            || WHATIF.open || PRICES.open || TRENDS.open || RANGE.pick || e.target?.closest('details')) return;
        if (e.key === 'Tab') { e.stopPropagation(); return; }
        if (e.key === 'Enter' || e.key === ' ') openTrace(t);
        else if (e.key === 'j' || e.key === 'ArrowDown') e.currentTarget.nextElementSibling?.focus();
        else if (e.key === 'k' || e.key === 'ArrowUp') e.currentTarget.previousElementSibling?.focus();
        else return;
        e.preventDefault(); e.stopPropagation();
      };
    }
    return h('tr', attrs,
      h('td', { class: 'r dim' }, String(i + 1)),
      h('td', { class: 'dim' }, t.time.slice(5, 19).replace('T', ' ')),
      h('td', { class: 'grow' }, modelCell(t.model)),
      ...(hasEffort ? [h('td', { class: 'dim' }, t.effort || '-')] : []),
      h('td', { class: 'indent' }, t.depth ? '↳ ' + t.agent : t.agent),
      ...(hasTools ? [h('td', null, toolLabel(t.tools, false) || '-')] : []),
      h('td', { class: 'r dim' }, pct(t.cached)),
      h('td', { class: 'r token-cell' }, turnTokenDetails(t, i)),
      h('td', { class: 'r' }, moneyCell(mCost(t))),
      h('td', { class: 'r dim' }, money(cum)));
  });
  const back = TRACE
    ? h('button', { class: 'hbtn', onclick: closeTrace }, '← back to turns')
    : TOOL_TURN
    ? h('button', { class: 'hbtn', 'data-tool-focus': 'turn-back', onclick: closeToolTurn },
        '← back to ' + (TOOL_DRILL.kind === 'tool' ? 'tool ' : 'namespace ') + TOOL_DRILL.value)
    : h('button', { class: 'hbtn', 'data-tool-focus': 'prompt-back',
      onclick: () => { TURN_DRILL = null; render(false); } }, '← back to the prompts');
  return h('div', null,
    h('div', { class: 'hint' },
      back,
      '  ·  prompt ' + (n + 1) + ' of ' + groups.length + ' — ' + g.turns + ' turn'
      + (g.turns === 1 ? '' : 's') + ' · ' + hTok(g.tokens) + ' · ' + money(g.cost)
      + ' · cached ' + pct(g.cached)
      + (TOOL_TURN ? ' · selected call ' + (TOOL_TURN.callIndex + 1)
        + ' owns highlighted turn ' + (TOOL_TURN.turnIndex + 1) : '')),
    h('div', { class: 'prompt-full' }, g.full || '(no preceding prompt)'),
    h('div', { class: 'prompt-token-breakdown' },
      h('h3', null, 'Prompt token breakdown'),
      h('div', { class: 'hint' }, 'Answering-turn usage for this prompt run, not the typed prompt size.'),
      tokenBreakdown(g.tokAvailable ? g.tok : null, g.tokens),
      h('div', { class: 'hint' }, 'Zero separate reasoning may mean it is included in model output. Expand a turn\'s token count below for its breakdown.')),
    turnCostContextStrip(g.rows, { indices: g.indices }),
    h('div', { class: 'hint' }, EXTRAS.traces ? (EXTRAS.traceUnavailable || 'Select a turn to open its raw trace.') : 'For raw turn traces, enable --allow-raw-content.'),
    TRACE && TRACE.node == null ? tracePane() : h('div', { class: 'scroll' }, h('table', null,
      h('thead', null, h('tr', null, h('th', { class: 'r' }, '#'), h('th', null, 'Time'),
        h('th', null, 'Model'),
        ...(hasEffort ? [h('th', null, 'Eff')] : []),
        h('th', null, 'Agent'),
        ...(hasTools ? [h('th', null, 'Tools')] : []),
        h('th', { class: 'r' }, 'Cached'),
        h('th', { class: 'r' }, 'Tokens'), h('th', { class: 'r' }, 'Cost'),
        h('th', { class: 'r' }, 'Cumulative'))),
      h('tbody', null, rows))));
}

// Tool shares can be fractional (a request's usage split among its calls); show whole tokens.
const exactTok = v => Math.round(Number(v || 0)).toLocaleString('en-US');
function toolAgg(toolRows, keyFn, nameKey) {
  const agg = new Map();
  for (const r of toolRows) {
    const key = keyFn(r);
    let a = agg.get(key);
    if (!a) { a = { tool: '', ns: '', calls: 0, real: 0, api: 0, tokens: 0, tok: [0,0,0,0,0,0] }; a[nameKey] = key; agg.set(key, a); }
    a.calls += r.calls || 0; a.real += r.real || 0; a.api += r.api || 0; a.tokens += r.tokens || 0;
    (r.tok || []).forEach((v, i) => { a.tok[i] += v || 0; });
  }
  return [...agg.values()];
}
function openToolDrill(kind, value) {
  if (history.state && history.state.session === curScope().id) history.replaceState(null, '', location.hash);
  TOOL_DRILL = { kind, value };
  TOOL_TURN = null;
  TOOL_RETURN_FOCUS = 'rank:' + kind + ':' + value;
  history.pushState({ toolDrill: { kind, value }, rankFocus: TOOL_RETURN_FOCUS,
    session: curScope().id, toolNav: TOOL_NAV }, '', location.hash);
  render(false);
  focusToolTarget('back');
}
function closeToolDrill() {
  const state = history.state;
  if (state && state.session === curScope().id && state.toolDrill && state.toolNav === TOOL_NAV) history.back();
  else {
    const target = TOOL_RETURN_FOCUS;
    TOOL_DRILL = null; TOOL_TURN = null; render(false); focusToolTarget(target);
  }
}
function toolFocusKey() {
  const active = document.activeElement;
  return active && active.getAttribute ? active.getAttribute('data-tool-focus') : null;
}
function focusToolTarget(key, scroll = false) {
  if (!key) return;
  const target = Array.from(document.querySelectorAll('[data-tool-focus]'))
    .find(el => el.getAttribute('data-tool-focus') === key);
  if (target) {
    target.focus();
    if (scroll && target.scrollIntoView) target.scrollIntoView({ block: 'center', inline: 'nearest' });
    if (scroll && key === 'owner-turn') {
      const breakdown = target.querySelector('.token-details[open]');
      if (breakdown && breakdown.scrollIntoView) breakdown.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }
}
function abandonToolNavigation() {
  if (!TOOL_DRILL && !TOOL_TURN) return;
  TOOL_NAV += '.'; TOOL_DRILL = null; TOOL_TURN = null; TOOL_RETURN_FOCUS = null;
  if (history.state && (history.state.toolDrill || history.state.toolTurn))
    history.replaceState(null, '', location.hash);
}
function jumpToToolCall(call) {
  const groups = turnGroupRows(EXTRAS.turns);
  const group = groups.findIndex(g => g.indices.includes(call.turnIndex));
  if (group < 0) return;
  const sourceFocus = 'call:' + call.index;
  if (history.state && history.state.toolDrill)
    history.replaceState({ ...history.state, toolFocus: sourceFocus }, '', location.hash);
  TOOL_TURN = { callIndex: call.index, turnIndex: call.turnIndex, group };
  EXPANDED.add(turnTokenKey(call.turnIndex));
  TAB = 'Turns'; TURN_DRILL = group;
  history.pushState({ toolTurn: { ...TOOL_TURN }, toolDrill: { ...TOOL_DRILL },
    rankFocus: TOOL_RETURN_FOCUS, session: curScope().id, toolNav: TOOL_NAV }, '', location.hash);
  render(false);
  focusToolTarget('owner-turn', true);
}
function closeToolTurn() {
  const state = history.state;
  if (state && state.toolTurn && state.toolNav === TOOL_NAV) history.back();
  else {
    TOOL_TURN = null; TAB = 'Tools'; TURN_DRILL = null; render(false); focusToolTarget('back');
  }
}
function toolsTable(toolRows, calls) {
  if (TOOL_DRILL) return toolDetail(toolRows, calls, TOOL_DRILL);
  const agg = new Map();
  for (const r of toolRows) {
    let a = agg.get(r.tool);
    if (!a) { a = { tool: r.tool, ns: r.ns, calls: 0, real: 0, api: 0, tokens: 0, tok: [0,0,0,0,0,0] }; agg.set(r.tool, a); }
    a.calls += r.calls || 0; a.real += r.real; a.api += r.api; a.tokens += r.tokens;
    (r.tok || []).forEach((v, i) => { a.tok[i] += v || 0; });
  }
  const rows = [...agg.values()];
  const namespaces = toolAgg(toolRows, r => r.ns || 'local', 'ns');
  const peak = Math.max(...rows.map(mCost), 0);
  const grid = table('t-s-tools', [
    { key: 'tool', label: 'Tool', asc: true, cls: 'grow' },
    { key: 'ns', label: 'Server', asc: true, fmt: r => h('span', { class: 'dim' }, r.ns) },
    { key: 'calls', label: 'Calls', align: 'r' },
    { key: 'cost', label: 'Cost', align: 'r', sortVal: mCost, fmt: r => barCell(mCost(r), peak) },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
  ], rows, { defaultSort: { key: 'cost', desc: true },
    rowLabel: r => 'Open tool ' + r.tool,
    rowKey: r => 'rank:tool:' + r.tool,
    onRow: r => openToolDrill('tool', r.tool),
    totals: { tool: 'TOTAL', calls: sum(rows, r => r.calls),
      cost: moneyCell(sum(rows, mCost)), tokens: hTok(sum(rows, r => r.tokens)) } });
  const nsPeak = Math.max(...namespaces.map(mCost), 0);
  const nsGrid = table('t-s-tool-ns', [
    { key: 'ns', label: 'Namespace', asc: true, cls: 'grow' },
    { key: 'calls', label: 'Calls', align: 'r' },
    { key: 'cost', label: 'Cost', align: 'r', sortVal: mCost, fmt: r => barCell(mCost(r), nsPeak) },
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
  ], namespaces, { defaultSort: { key: 'cost', desc: true },
    rowLabel: r => 'Open namespace ' + r.ns,
    rowKey: r => 'rank:ns:' + r.ns,
    onRow: r => openToolDrill('ns', r.ns),
    totals: { ns: 'TOTAL', calls: sum(namespaces, r => r.calls),
      cost: moneyCell(sum(namespaces, mCost)), tokens: hTok(sum(namespaces, r => r.tokens)) } });
  const totalCalls = sum(rows, r => r.calls), totalCost = sum(rows, mCost);
  const ledgerCalls = (calls || []).length, ledgerCost = sum(calls || [], mCost);
  const totalTokens = sum(rows, r => r.tokens || 0), ledgerTokens = sum(calls || [], r => r.tokens || 0);
  const costTolerance = Math.max(0.000001, ledgerCalls * 0.0000006);
  const coverage = ledgerCalls === totalCalls && Math.abs(ledgerCost - totalCost) <= costTolerance
      && Math.abs(ledgerTokens - totalTokens) < 0.01
    ? (ledgerCalls ? 'call ledger covers all aggregate calls and attributed cost' : 'aggregate attribution available; no individual call ledger retained')
    : 'aggregate coverage differs from the call ledger: ' + totalCalls + ' aggregate calls / ' + ledgerCalls
      + ' retained calls, ' + money(totalCost) + ' / ' + money(ledgerCost) + ' attributed cost, '
      + exactTok(totalTokens) + ' / ' + exactTok(ledgerTokens) + ' attributed tokens';
  return h('div', null,
    tiles([
      ['calls', exactTok(totalCalls), rows.length + ' tools'],
      ['tools', String(rows.length), namespaces.length + ' namespaces'],
      ['namespaces', String(namespaces.length), 'tool/server groups'],
      ['cost / call', totalCalls ? money(totalCost / totalCalls) : '-', MODE === 'api' ? 'API-equivalent' : 'recorded', true],
    ]),
    toolTreemap(rows),
    h('div', { class: 'tool-ranks' },
      pane('Tools ranking', h('div', { class: 'tool-table' }, grid)),
      pane('Namespaces ranking', h('div', { class: 'tool-table' }, nsGrid))),
    h('div', { class: 'hint tool-detail-note' }, coverage),
    h('div', { class: 'hint' }, 'cost and tokens belong to the LLM turns that invoked each tool; '
      + 'a multi-tool turn is split evenly'));
}

function toolDetail(toolRows, calls, drill) {
  const match = r => drill.kind === 'tool' ? r.tool === drill.value : r.ns === drill.value;
  const aggregate = toolRows.filter(match), ledger = (calls || []).filter(match);
  const total = toolAgg(aggregate, () => drill.value, drill.kind === 'tool' ? 'tool' : 'ns')[0]
    || { calls: 0, real: 0, api: 0, tokens: 0, tok: [0,0,0,0,0,0] };
  const allCost = sum(toolRows, mCost), allTokens = sum(toolRows, r => r.tokens || 0);
  const models = toolAgg(aggregate, r => r.model || 'unknown', 'tool').map(r => ({ ...r, model: r.tool }));
  const modelPeak = Math.max(...models.map(mCost), 0);
  const modelGrid = table('t-s-tool-models', [
    { key: 'model', label: 'Exact model', asc: true, cls: 'grow', fmt: r => modelCell(r.model) },
    { key: 'calls', label: 'Calls', align: 'r', fmt: r => exactTok(r.calls) },
    { key: 'cost', label: 'Cost', align: 'r', sortVal: mCost, fmt: r => barCell(mCost(r), modelPeak) },
    { key: 'tokens', label: 'Attributed tokens', align: 'r', fmt: r => exactTok(r.tokens) },
  ], models, { defaultSort: { key: 'cost', desc: true } });
  const ledgerCost = sum(ledger, mCost), ledgerTokens = sum(ledger, r => r.tokens || 0);
  const selectedTolerance = Math.max(0.000001, ledger.length * 0.0000006);
  const selectedCovered = ledger.length === total.calls
    && Math.abs(ledgerCost - mCost(total)) <= selectedTolerance
    && Math.abs(ledgerTokens - total.tokens) < 0.01;
  let selectedCoverage;
  if (selectedCovered) selectedCoverage = 'Selected call ledger matches aggregate attribution: '
    + exactTok(total.calls) + ' calls · ' + exactTok(total.tokens) + ' tokens · ' + money(mCost(total)) + '.';
  else if (!ledger.length && (calls || []).length)
    selectedCoverage = 'No retained individual calls match this selection; the session ledger contains '
      + (calls || []).length + ' calls for other tools. Aggregate: ' + exactTok(total.calls) + ' calls · '
      + exactTok(total.tokens) + ' tokens · ' + money(mCost(total)) + '.';
  else if (!ledger.length)
    selectedCoverage = 'This source retained aggregate attribution only for this selection: '
      + exactTok(total.calls) + ' calls · ' + exactTok(total.tokens) + ' tokens · ' + money(mCost(total)) + '.';
  else selectedCoverage = 'Selected aggregate / retained ledger differ: ' + exactTok(total.calls) + ' / '
    + ledger.length + ' calls · ' + exactTok(total.tokens) + ' / ' + exactTok(ledgerTokens)
    + ' tokens · ' + money(mCost(total)) + ' / ' + money(ledgerCost) + '.';
  const callGrid = ledger.length ? table('t-s-tool-calls', [
    { key: 'index', label: 'Call', asc: true, align: 'r', fmt: r => [String(r.index + 1),
      h('div', { class: 'mut' }, 'turn ' + (r.turnIndex + 1) + ' · #' + (r.callIndex + 1))] },
    { key: 'time', label: 'Owning-turn time', asc: true, fmt: r => dt(r.time) || '-' },
    ...(drill.kind === 'ns' ? [{ key: 'tool', label: 'Tool', cls: 'grow' }] : []),
    { key: 'promptTitle', label: 'Owning prompt', cls: 'grow', fmt: r => r.promptTitle || '(no preceding prompt)' },
    { key: 'agent', label: 'Owner', cls: 'grow', fmt: r => [
      h('div', null, r.depth ? '↳ ' + r.agent : r.agent), h('div', { class: 'mut' }, modelCell(r.model || '-'))] },
    { key: 'tokens', label: 'Attributed tokens', align: 'r', fmt: r => exactTok(r.tokens) },
    { key: 'cost', label: 'Attributed cost', align: 'r', sortVal: mCost, fmt: r => moneyCell(mCost(r)) },
  ], ledger, { defaultSort: { key: 'index', desc: false },
    rowLabel: r => 'Open owning turn ' + (r.turnIndex + 1) + ' for call ' + (r.index + 1),
    rowKey: r => 'call:' + r.index,
    onRow: r => jumpToToolCall(r) }) : h('div', { class: 'hint' },
      'No matching individual calls are retained; aggregate tool and model attribution remains available.');
  return h('div', null,
    h('div', { class: 'tool-detail-head' },
      h('span', { class: 'hint' }, (drill.kind === 'tool' ? 'tool' : 'namespace') + ' detail'),
      h('h2', { class: 'title' }, drill.value),
      h('button', { class: 'hbtn', 'data-tool-focus': 'back', onclick: closeToolDrill }, 'esc  back to rankings')),
    tiles([
      ['calls', exactTok(total.calls), ledger.length ? ledger.length + ' retained individually' : 'aggregate only'],
      ['cost', money(mCost(total)), pct(mCost(total), allCost) + ' of tool-attributed cost', true],
      ['tokens', exactTok(total.tokens), pct(total.tokens, allTokens) + ' of tool-attributed tokens'],
      ['cost / call', total.calls ? money(mCost(total) / total.calls) : '-', MODE === 'api' ? 'API-equivalent' : 'recorded', true],
      ['tokens / call', total.calls ? exactTok(total.tokens / total.calls) : '-', 'attributed average'],
    ]),
    pane('Attributed token categories', tokenBreakdown(total.tok, total.tokens,
      { outputLabel: 'Model output', shares: true })),
    pane('Exact model attribution', modelGrid),
    h('div', { class: 'hint tool-detail-note' }, selectedCoverage),
    pane('Chronological individual calls', h('div', { class: 'tool-call-table' }, callGrid)),
    h('div', { class: 'hint' }, 'Times are owning-turn timestamps. Output is model output, not a tool result size. Click a call to open its owning prompt in Turns.'));
}

function binaryTreemap(items, x, y, w, h, out) {
  if (!items.length || w <= 0 || h <= 0) return out;
  if (items.length === 1) { out.push({ ...items[0], x, y, w, h }); return out; }
  const total = sum(items, r => r.value), half = total / 2;
  let acc = 0, split = 1, best = Infinity;
  for (let i = 1; i < items.length; i++) {
    acc += items[i - 1].value;
    const d = Math.abs(acc - half);
    if (d < best) { best = d; split = i; }
  }
  const left = items.slice(0, split), right = items.slice(split);
  const share = sum(left, r => r.value) / total;
  if (w >= h) {
    const cut = w * share;
    binaryTreemap(left, x, y, cut, h, out);
    binaryTreemap(right, x + cut, y, w - cut, h, out);
  } else {
    const cut = h * share;
    binaryTreemap(left, x, y, w, cut, out);
    binaryTreemap(right, x, y + cut, w, h - cut, out);
  }
  return out;
}
function toolTreemap(rows) {
  const dollars = sum(rows, mCost) > 0;
  const sortItems = (a, b) => b.value - a.value || (a.tool < b.tool ? -1 : a.tool > b.tool ? 1 : 0);
  const all = rows.map(r => ({ tool: r.tool, calls: r.calls || 0, value: dollars ? mCost(r) : r.tokens }))
    .filter(r => r.value > 0)
    .sort(sortItems);
  if (!all.length) return null;
  const total = sum(all, r => r.value), peak = all[0].value;
  // Fold only the tail that cannot meet the pixel label floor in the live container.
  const TILE_MIN = 70;
  const fold = keep => {
    const head = all.slice(0, keep), rest = all.slice(keep);
    if (!rest.length) return head;
    const out = head.concat([{ tool: 'Other', calls: sum(rest, r => r.calls),
      value: sum(rest, r => r.value) }]);
    out.sort(sortItems);
    return out;
  };
  // Area is total; shade is per-call rate. Scale against all rows so resize folding does
  // not change a surviving tool's colour.
  const byRate = all.every(r => r.calls > 0)
    && new Set(all.map(r => r.value / r.calls)).size > 1;
  const rates = all.map(r => r.value / r.calls);
  const rLo = byRate ? Math.min(...rates) : 0, rHi = byRate ? Math.max(...rates) : 0;
  const level = r => {
    const n = TH.heat.length - 1;
    if (!byRate) return Math.max(0, Math.min(n, Math.round(Math.sqrt(r.value / peak) * n)));
    const v = r.value / r.calls;
    if (!(rHi > rLo && rLo > 0) || v <= rLo) return 0;
    return Math.max(0, Math.min(n, Math.round((Math.log(v) - Math.log(rLo)) / (Math.log(rHi) - Math.log(rLo)) * n)));
  };
  const rateText = r => !r.calls ? '' : !dollars ? hTok(Math.round(r.value / r.calls)) + '/call'
    : (r.value / r.calls) >= 0.01 ? money(r.value / r.calls) + '/call'
    : (r.value / r.calls) < 0.0001 ? '<$0.0001/call'
    : '$' + (r.value / r.calls).toFixed(4).replace(/0+$/, '') + '/call';
  const map = h('div', { class: 'tool-map', 'aria-label': 'Tool-attributed spend treemap' });
  // Reflow only this chart; a global resize render would discard transient UI state.
  let frame = 0;
  const draw = () => {
    if (!map.isConnected) return;
    const box = map.getBoundingClientRect();
    let keep = 0;
    while (keep < Math.min(8, all.length)
      && all[keep].value / total * box.width >= TILE_MIN) keep++;
    const items = fold(Math.max(1, keep));
    const rects = binaryTreemap(items, 0, 0, box.width, box.height, []);
    const tiles_ = rects.map(r => {
      const fill = TH.heat[level(r)], roomy = r.w >= 66 && r.h >= 30;
      const amount = (dollars ? money(r.value) : hTok(r.value)) + ' · ' + fPct(r.value / total);
      const details = (r.w >= 110 && r.h >= 46) ? h('span', { class: 'tv' }, amount) : null;
      const rate = rateText(r);
      const rateEl = (rate && r.w >= 110 && r.h >= 64)
        ? h('span', { class: 'tr' }, rate + ' · ' + r.calls + ' call' + (r.calls === 1 ? '' : 's'))
        : null;
      const clickable = r.tool !== 'Other';
      return h(clickable ? 'button' : 'div', {
        class: 'tool-tile' + (roomy ? '' : ' tiny') + (clickable ? ' click' : ''),
        style: 'left:' + r.x + 'px;top:' + r.y + 'px;width:' + r.w + 'px;height:' + r.h
          + 'px;background:' + fill + ';color:' + inkOn(fill),
        title: r.tool + ' · ' + amount + (rate ? ' · ' + rate : ''),
        'data-tool-focus': clickable ? 'rank:tool:' + r.tool : null,
        onclick: clickable ? () => openToolDrill('tool', r.tool) : null,
      }, roomy ? h('span', { class: 'tn' }, r.tool) : null, details, rateEl);
    });
    map.replaceChildren(...tiles_);
  };
  if ('ResizeObserver' in window) {
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(draw);
    });
    map._resizeObserver = observer;
    requestAnimationFrame(() => { if (map.isConnected) observer.observe(map); });
  } else {
    requestAnimationFrame(draw);
  }
  const amount = dollars ? money(total) : hTok(total) + ' tokens';
  const area = dollars ? 'visible cost' : 'tokens · no recorded cost';
  const unit = byRate ? 'area = ' + area + ' · shade = ' + (dollars ? '$' : 'tokens') + '/call'
    : 'area + shade = ' + area;
  const top = all[0], ofWhat = dollars ? 'the spend' : 'the tokens';
  const line = [top.tool + ' is ' + fPct(top.value / total) + ' of ' + ofWhat
    + (top.calls ? ', over ' + top.calls + ' calls' : '')];
  if (byRate) {
    const hot = all.reduce((a, b) => (b.value / b.calls) > (a.value / a.calls) ? b : a);
    if (hot !== top) line.push('priciest per call is ' + hot.tool + ' at ' + rateText(hot)
      + ' — ' + Math.round((hot.value / hot.calls) / (top.value / top.calls)) + '× ' + top.tool + "'s");
    else line.push('and the priciest per call, at ' + rateText(hot));
  }
  return h('div', { class: 'tool-map-wrap' },
    h('div', { class: 'tool-map-head' }, h('b', null, 'Tool-attributed spend · ' + amount), h('span', null, unit)),
    h('div', { class: 'flame-head' }, line.join(' · ')),
    map);
}

function ctxHeatColor(v, window) {
  const lvl = Math.max(0, Math.min(4, Math.floor((window > 0 ? v / window : 0) * 5)));
  return TH.priceHeat[lvl];
}
function ctxChart(ctx, vs, comps) {
  const VW = 920, VH = 210, padL = 52, padR = 12, padT = 18, padB = 22;
  const ymax = Math.max(...vs) || 1, n = vs.length;
  const iw = VW - padL - padR, ih = VH - padT - padB;
  const x = i => padL + (n > 1 ? i * iw / (n - 1) : iw / 2);
  const y = v => padT + (1 - v / ymax) * ih;
  const svg = s('svg', { viewBox: '0 0 ' + VW + ' ' + VH, class: 'chart', preserveAspectRatio: 'none', style: 'width:100%;height:210px' });
  // Use hard fifth-window stops to match the TUI heat levels.
  const defs = s('defs', null);
  const grad = s('linearGradient', { id: 'ctxheat', x1: 0, y1: 1, x2: 0, y2: 0 });
  let prev = 0;
  for (let i = 1; i <= 5; i++) {
    const off = Math.min(1, (ctx.window * i / 5) / ymax);
    grad.appendChild(s('stop', { offset: prev, 'stop-color': TH.priceHeat[i - 1] }));
    grad.appendChild(s('stop', { offset: off, 'stop-color': TH.priceHeat[i - 1] }));
    prev = off;
    if (off >= 1) break;
  }
  if (prev < 1) { grad.appendChild(s('stop', { offset: prev, 'stop-color': TH.priceHeat[4] })); grad.appendChild(s('stop', { offset: 1, 'stop-color': TH.priceHeat[4] })); }
  defs.appendChild(grad);
  svg.appendChild(defs);
  [1, 0.5].forEach(f => {
    const gy = y(ymax * f);
    svg.appendChild(s('line', { x1: padL, y1: gy, x2: VW - padR, y2: gy, stroke: thc('line'), 'stroke-width': 1 }));
    svg.appendChild(s('text', { x: padL - 6, y: gy + 3, 'text-anchor': 'end', 'font-size': 10, fill: thc('mut'), text: hTok(Math.round(ymax * f)) }));
  });
  svg.appendChild(s('line', { x1: padL, y1: VH - padB, x2: VW - padR, y2: VH - padB, stroke: thc('axis'), 'stroke-width': 1 }));
  const pts = vs.map((v, i) => x(i) + ',' + y(v)).join(' ');
  svg.appendChild(s('polygon', { points: padL + ',' + (VH - padB) + ' ' + pts + ' ' + x(n - 1) + ',' + (VH - padB), fill: 'url(#ctxheat)', 'fill-opacity': 0.55 }));
  svg.appendChild(s('polyline', { points: pts, fill: 'none', stroke: 'url(#ctxheat)', 'stroke-width': 2 }));
  comps.forEach(i => svg.appendChild(s('text', { x: x(i), y: padT - 6, 'text-anchor': 'middle', 'font-size': 11, fill: thc('accent'), text: '▼' })));
  svg.appendChild(s('text', { x: padL, y: VH - 8, 'font-size': 10, fill: thc('mut'), text: 'turn 1' }));
  svg.appendChild(s('text', { x: VW - padR, y: VH - 8, 'text-anchor': 'end', 'font-size': 10, fill: thc('mut'), text: String(n) }));
  return svg;
}
function contextPane(ctx) {
  if (!ctx || !ctx.points || !ctx.points.length)
    return h('div', { class: 'hint' }, 'no per-turn context usage recorded for this session');
  const vs = ctx.points.map(p => p.v);
  const fin = vs[vs.length - 1], peak = Math.max(...vs), start = vs[0];
  const peakAt = vs.indexOf(peak) + 1;
  const comps = [];
  for (let i = 1; i < vs.length; i++) if (isCompaction(vs[i - 1], vs[i])) comps.push(i);
  const freed = comps.reduce((a, i) => a + vs[i - 1] - vs[i], 0);
  // End uses the last model's window; peak uses that point's own model window.
  const pctOf = (v, w) => Math.round(100 * v / (w || ctx.window)) + '%';
  const peakWindow = (ctx.points[vs.indexOf(peak)] || {}).w;
  const wrap = h('div', null);
  wrap.appendChild(tiles([
    ['window', hTok(ctx.window), ctx.model],
    ['end', hTok(fin) + ' · ' + pctOf(fin, ctx.window), 'of the window'],
    ['peak', hTok(peak) + ' · ' + pctOf(peak, peakWindow), 'at turn ' + peakAt + ' of ' + vs.length],
    ['session start', hTok(start), 'system prompt + tools + first prompt'],
    comps.length ? ['compactions', String(comps.length), '~' + hTok(freed) + ' freed'] : null,
  ].filter(Boolean)));
  wrap.appendChild(ctxChart(ctx, vs, comps));
  if (ctx.mixedWindows)
    wrap.appendChild(h('div', { class: 'hint' }, 'this session switched between models with different windows — the chart scales to the last one'));
  if (comps.length)
    wrap.appendChild(h('div', { class: 'hint' }, comps.map(i => '▼ turn ' + (i + 1) + ' · ' + (ctx.points[i].t || '') + ' — ' + hTok(vs[i - 1]) + ' → ' + hTok(vs[i])).join('    ')));
  wrap.appendChild(h('div', { class: 'hint' }, 'measured per-turn prompt tokens; green → red = window fullness; subagents excluded'));
  return wrap;
}
function contextCompTable(comp) {
  const snapshot = comp.every(r => r.snapshot);
  const approx = snapshot ? '' : '~';
  const byCat = new Map();
  for (const r of comp) {
    let c = byCat.get(r.cat);
    if (!c) { c = { cat: r.cat, count: 0, est: 0, kinds: [] }; byCat.set(r.cat, c); }
    c.count += r.count; c.est += r.est;
    if (r.kind) c.kinds.push(r);
  }
  const cats = [...byCat.values()].sort((a, b) => b.est - a.est);
  const total = cats.reduce((a, c) => a + c.est, 0) || 1;
  const rows = [];
  const cells = (label, count, est, dim) => h('tr', null,
    h('td', { class: 'grow' + (dim ? ' dim' : '') }, label),
    h('td', { class: 'r' + (dim ? ' dim' : '') }, count.toLocaleString('en-US') + '×'),
    h('td', { class: 'r' + (dim ? ' dim' : '') }, approx + hTok(est)),
    h('td', { class: 'r' + (dim ? ' dim' : '') }, Math.round(100 * est / total) + '%'));
  for (const c of cats) {
    rows.push(cells(c.cat, c.count, c.est, false));
    c.kinds.sort((a, b) => b.est - a.est).forEach(k => rows.push(cells('· ' + k.kind, k.count, k.est, true)));
  }
  const wrap = h('div', null, h('table', null,
    h('thead', null, h('tr', null,
      h('th', null, 'Category'), h('th', { class: 'r' }, 'Count'),
      h('th', { class: 'r' }, approx + 'Tokens'), h('th', { class: 'r' }, 'Share'))),
    h('tbody', null, rows)));
  wrap.appendChild(h('div', { class: 'hint' }, snapshot
    ? 'Snapshot sizes reported by the harness at shutdown; separate from per-call usage.'
    : 'a ~chars/4 estimate of everything sent, compacted or not — the system prompt and tool schemas live only in the measured session-start baseline'));
  return wrap;
  return wrap;
}

// An undefined percentage has no sign.
const signedPct = (part, whole, sign) => { const s = pct(Math.abs(part), whole); return s === '-' ? s : sign + s; };
// Per-node target cost is exact, but a dominant-model node cannot provide an exact
// baseline. Keep the comparison and delta at session level over per-model rows.
function executionTable(nodes, t) {
  const total = sum(nodes, mCost);
  const rows = nodes.map((n, index) => ({ ...n, index,
    wi: t ? whatifRowCost(n, t.target) : 0 }));
  return table('t-s-nodes', [
    { key: 'index', label: '#', asc: true, align: 'r', fmt: r => r.index + 1 },
    { key: 'title', label: 'Execution', asc: true, cls: 'grow',
      fmt: r => h('span', { class: 'execution-title', title: r.title || null }, r.title || '(untitled)') },
    { key: 'depth', label: 'Depth', asc: true, align: 'r', fmt: r => r.depth || '0 (root)' },
    { key: 'date', label: 'Started', fmt: r => h('span', { class: 'dim' }, dt(r.date) || '-') },
    { key: 'agent', label: 'Agent', asc: true, fmt: r => h('span', { class: 'dim' }, r.agent || '-') },
    { key: 'model', label: 'Model', asc: true, fmt: r => modelCell(r.model || '-') },
    { key: 'cost', label: 'Cost', align: 'r', sortVal: mCost, fmt: r => moneyCell(mCost(r)) },
    { key: 'share', label: 'Share', align: 'r', sortVal: mCost, fmt: r => pct(mCost(r), total) },
    ...(t ? [{ key: 'wi', label: 'Compared', align: 'r', fmt: r => moneyCell(r.wi) }] : []),
    { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
    { key: 'context', label: 'Context', align: 'r', sortVal: r => r.context || 0,
      fmt: r => r.context ? hTok(r.context) : h('span', { class: 'dim' }, '-') },
  ], rows, { defaultSort: { key: 'index', desc: false },
    rowLabel: r => 'Open execution ' + (r.index + 1) + ': ' + (r.title || '(untitled)'),
    onRow: r => openExecution(r.index) });
}
function openExecution(index) {
  // Reload/range reset can show the list while the current history entry still holds a drill.
  if (history.state && history.state.session === curScope().id)
    history.replaceState(null, '', location.hash);
  NODE_DRILL = index;
  history.pushState({ execution: index, session: curScope().id }, '', location.hash);
  requestNodePrompt();
  render(false);
}
function closeExecution() {
  if (TRACE) { closeTrace(); return; }
  clearNodePrompt();
  if (history.state && history.state.session === curScope().id && history.state.execution === NODE_DRILL)
    history.back();
  else { NODE_DRILL = null; render(false); }
}
function clearNodePrompt() {
  if (NODE_PROMPT) NODE_PROMPT.controller.abort();
  NODE_PROMPT = null;
}
function requestNodePrompt() {
  clearNodePrompt();
  const sc = curScope(), index = NODE_DRILL, snapshot = META.nodeSnapshot;
  if (!META.serve || META.demo || !snapshot || sc.kind !== 's' || TAB !== 'Subagents'
      || !Number.isInteger(index) || !(DATA.nodes[sc.id] || [])[index]) return;
  const request = { session: sc.id, index, snapshot, loading: true, text: null, error: null,
    controller: new AbortController() };
  NODE_PROMPT = request;
  const current = () => NODE_PROMPT === request && !META.demo && META.serve
    && META.nodeSnapshot === snapshot && curScope().kind === 's' && curScope().id === sc.id
    && NODE_DRILL === index && TAB === 'Subagents';
  fetch('/api/node-prompt?' + new URLSearchParams({ session: sc.id, node: index, snapshot }),
    { signal: request.controller.signal, cache: 'no-store' }).then(r => {
      if (!r.ok) throw new Error('Prompt unavailable');
      return r.json();
    }).then(x => {
      if (!current()) return;
      request.loading = false;
      request.text = x && typeof x.text === 'string' ? x.text : null;
      request.error = x && x.error === 'Page snapshot expired. Refresh the page.' ? x.error : null;
      render(false);
    }).catch(() => {
      if (!current()) return;
      request.loading = false;
      render(false);
    });
}
function delegationPane(nodes) {
  const kids = nodes.filter(n => n.depth > 0);
  const total = sum(nodes, mCost), tokens = sum(nodes, n => n.tokens);
  const grouped = [...groupBy(kids, n => (n.agent || '').trim() || '-')].map(([agent, rows]) => ({
    agent, count: rows.length, nested: rows.filter(n => n.depth > 1).length,
    cost: sum(rows, mCost), tokens: sum(rows, n => n.tokens) }));
  return pane('Delegation overview', tiles([
    ['delegated executions', kids.length, nodes.length + ' executions including root'],
    ['direct / nested', kids.filter(n => n.depth === 1).length + ' / ' + kids.filter(n => n.depth > 1).length],
    ['max depth', nodes.reduce((max, n) => Math.max(max, n.depth), 0)],
    ['delegated cost', money(sum(kids, mCost)), pct(sum(kids, mCost), total) + ' of node cost', true],
    ['delegated tokens', hTok(sum(kids, n => n.tokens)), pct(sum(kids, n => n.tokens), tokens) + ' of node tokens'],
  ]), h('div', { class: 'hint' }, 'Shares use the sum of all node metrics, including root, not session rollups. '
    + 'Cost mode: ' + (MODE === 'api' ? 'API-equivalent' : 'recorded') + '. Direct = depth 1; nested = depth > 1.'),
    table('t-s-agents', [
      { key: 'agent', label: 'Delegated agent', asc: true, cls: 'grow' },
      { key: 'count', label: 'Executions', align: 'r' },
      { key: 'nested', label: 'Nested', align: 'r' },
      { key: 'cost', label: 'Cost', align: 'r', fmt: r => moneyCell(r.cost) },
      { key: 'share', label: 'Share', align: 'r', sortVal: r => r.cost, fmt: r => pct(r.cost, total) },
      { key: 'tokens', label: 'Tokens', align: 'r', fmt: r => hTok(r.tokens) },
    ], grouped, { defaultSort: { key: 'cost', desc: true } }));
}
function executionDetail(nodes, index, t) {
  const n = nodes[index], tok = n.tok;
  const exact = v => v.toLocaleString('en-US');
  const fields = [
    ['agent', n.agent || '-'], ['representative model', n.model || '-'],
    ['started', n.date || '-'], ['depth', n.depth + (n.depth === 0 ? ' (root)' : '')],
    [MODE === 'api' ? 'API-equivalent cost' : 'recorded cost', money(mCost(n))],
    ['cost share', pct(mCost(n), sum(nodes, mCost)) + ' of all nodes'],
    ['token share', pct(n.tokens, sum(nodes, r => r.tokens)) + ' of all nodes'],
    ...TOK_TYPES.map((label, i) => [label, exact(tok[i])]),
    ['recorded total tokens', exact(n.tokens)],
    ['cache hit', pct(tok[3], tok[0] + tok[3] + tok[4]) + ' (read / (input + read + write))'],
  ];
  if (tok[5]) fields.push(['1h cache write', exact(tok[5]) + ' (subset of cache write)']);
  if (t) fields.push(['compared at ' + t.target, money(whatifRowCost(n, t.target))]);
  return pane('Execution ' + (index + 1) + ' of ' + nodes.length,
    h('div', { class: 'execution-detail' },
      h('button', { class: 'hbtn', onclick: closeExecution }, 'Back to executions (Esc)'),
      h('h3', null, 'Title'),
      h('div', { class: 'prompt-full' }, n.title || '(untitled)'),
      h('h3', null, 'Received prompt'),
      h('div', { class: 'hint' }, 'First recorded user message in this execution (the child for a subagent), '
        + 'not the complete system/context payload.'),
      h('div', { class: 'prompt-full', 'aria-live': 'polite' },
        !META.serve ? 'Received prompt not available in static reports.'
        : META.demo ? 'Received prompt not available in demo mode.'
        : NODE_PROMPT && NODE_PROMPT.loading ? 'Loading received prompt...'
        : NODE_PROMPT && NODE_PROMPT.text !== null ? NODE_PROMPT.text
        : (NODE_PROMPT && NODE_PROMPT.error) || 'Received prompt not available for this execution.'),
      executionTurnsPane(index),
      h('dl', { class: 'meta' }, fields.map(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
      h('div', { class: 'hint' }, 'The model is representative: an execution may use multiple models. '
        + 'It cannot provide an exact list-rate baseline; model comparisons stay at session level. '
        + 'Recorded total tokens are preserved, not recomputed from categories.')));
}
function whatifTree(nodes, t) {
  const saved = t.actual - t.whatif;
  const tbl = executionTable(nodes, t);
  // Node rollups can disagree with message totals; the per-model TOTAL remains canonical.
  const wiColumn = sum(nodes, n => whatifRowCost(n, t.target));
  const drift = Math.abs(wiColumn - t.whatif) > 0.01 ? (wiColumn > t.whatif ? 'more' : 'less') : '';
  return h('div', null, tbl,
    h('div', { class: 'wi-total' }, 'TOTAL (list rates)  your models ', (t.est ? '~' : '') + money(t.actual), ' → all at ' + t.target + ' ',
      h('b', null, money(t.whatif)), '   ', (saved >= 0 ? 'saved ' : 'cost '),
      h('span', { class: saved >= 0 ? 'wi-down' : 'wi-up' }, money(Math.abs(saved))),
      ' (' + pct(Math.abs(saved), t.actual) + ')'),
    h('div', { class: 'hint' }, 'both sides priced at list rates — the only apples-to-apples basis. The Cost column follows $ (recorded or API-equivalent), independently of this comparison.'),
    h('div', { class: 'hint' }, 'no per-node Δ: a node can mix models, so its baseline isn’t computable — the exact comparison exists at session level, where the tokens are split per model.'),
    t.est ? h('div', { class: 'hint' }, '~ your models include one with no known list rate — its tokens are priced at a generic estimate, so the baseline is not a real list price.') : null,
    drift ? h('div', { class: 'hint' }, 'this session’s node totals disagree with its message totals, so the Compared column adds up to slightly ' + drift + ' than the TOTAL. The TOTAL is the exact one.') : null);
}
function donut(root, sub) {
  const R = 30, SW = 11, SZ = 84, c = SZ / 2, C = 2 * Math.PI * R;
  const t = root + sub, rf = t > 0 ? root / t : 1;
  const arc = (frac, off, col) => s('circle', { cx: c, cy: c, r: R, fill: 'none', stroke: col,
    'stroke-width': SW, 'stroke-dasharray': (frac * C).toFixed(2) + ' ' + C.toFixed(2),
    'stroke-dashoffset': (-off * C).toFixed(2) });
  return s('svg', { class: 'donut', width: SZ, height: SZ, viewBox: '0 0 ' + SZ + ' ' + SZ,
      role: 'img', 'aria-label': 'root vs subagents cost split' },
    s('g', { transform: 'rotate(-90 ' + c + ' ' + c + ')' },
      s('circle', { cx: c, cy: c, r: R, fill: 'none', stroke: 'var(--line)', 'stroke-width': SW }),
      arc(rf, 0, thc('accent')),
      sub > 0 ? arc(1 - rf, rf, thc('good')) : null),
    s('text', { x: c, y: c - 1, 'text-anchor': 'middle', 'font-size': 15, 'font-weight': 700,
      fill: 'var(--ink)', text: pct(root, t) }),
    s('text', { x: c, y: c + 13, 'text-anchor': 'middle', 'font-size': 9, fill: 'var(--mut)', text: 'root' }));
}

function moneyCard(w, wi) {
  const total = cost(w), root = rootCost(w), sub = Math.max(0, total - root);
  const rangeTotal = W.reduce((a, x) => a + cost(x), 0);
  const nModels = (DATA.models[w.id] || []).length;
  const stat = (k, v, mon) => [h('span', { class: 'ms-k' }, k),
    h('span', { class: 'ms-v' + (mon ? ' money' : '') }, v)];
  const stats = h('div', { class: 'money-stats' },
    stat('Root', money(root), true), stat('Subagents', money(sub), true), stat('Total', money(total), true),
    stat('Share of range', pct(total, rangeTotal)), stat('Tokens', hTok(w.tokens)),
    stat('Models · Subagents', (nModels || w.subagents ? nModels : '·') + ' · ' + w.subagents));
  const left = (sub > 0 && total > 0) ? h('div', null,
    h('div', { class: 'money-legend' }, h('span', null, h('i', { class: 'lg lg-root' }), 'Root'),
      h('span', null, h('i', { class: 'lg lg-sub' }), 'Subagents')),
    donut(root, sub)) : null;
  const kids = [h('div', { class: 'money' }, left, stats)];
  if (wi) {
    const sign = wi.delta >= 0 ? '+' : '-';
    kids.push(h('div', { class: 'wi-rows' },
      h('span', { class: 'wi-k' }, '★ Your models (list)'),
      h('span', { class: 'wi-v' }, (wi.est ? '~' : '') + money(wi.actual)),
      h('span', { class: 'wi-k' }, '★ All at ' + wi.target), h('span', { class: 'wi-v' }, money(wi.whatif)),
      h('span', { class: 'wi-k' }, '★ Change'),
      h('span', { class: 'wi-v ' + (wi.delta >= 0 ? 'wi-up' : 'wi-down') },
        sign + money(Math.abs(wi.delta)) + ' (' + signedPct(wi.delta, wi.actual, sign) + ')')));
    kids.push(h('div', { class: 'hint' }, 'both sides at list rates — recorded spend is unchanged, here and everywhere else.'));
    if (wi.est) kids.push(h('div', { class: 'hint' }, '~ a model in your mix has no known list rate — its tokens use a generic estimate.'));
  }
  return pane('Money card' + (wi ? ' · compare ' + wi.target : ''), ...kids);
}

function whatifRows() {
  return (WHATIF.cat ? whatifCatalog() : WI_MODELS).filter(m => {
    const i = m.model.lastIndexOf('/');
    const route = i < 0 ? '' : m.model.slice(0, i), bare = i < 0 ? m.model : m.model.slice(i + 1);
    return modelMatches(WHATIF.q, bare, route ? [route] : [], '');
  });
}
// Keyboard navigation and rendering must use the same capped catalog slice.
const WI_CAP = 400;
function whatifShown() { const r = whatifRows(); return r.length > WI_CAP ? r.slice(0, WI_CAP) : r; }
function whatifFlip() {
  if (WHATIF.cat ? !WI_MODELS.length : !whatifCatalog().length) return;
  WHATIF.cat = !WHATIF.cat; WHATIF.i = 0; renderWhatif();
}
function toggleWhatif() {
  if (WHATIF.model) { WHATIF.model = null; render(false); return; }
  openWhatif();
}
function armWhatif(model) { WHATIF.model = model; WHATIF.open = false; WHATIF.q = ''; render(false); }
function openWhatif() {
  if (!WI_MODELS.length && !whatifCatalog().length) return;
  WHATIF.open = true; WHATIF.q = '';
  // Reopen the tier containing the armed target; otherwise prefer used models.
  WHATIF.cat = !WI_MODELS.length ||
    (!!WHATIF.model && !WI_MODELS.some(m => m.model === WHATIF.model) &&
     whatifCatalog().some(m => m.model === WHATIF.model));
  const i = whatifShown().findIndex(m => m.model === WHATIF.model);
  WHATIF.i = i < 0 ? 0 : i;
  renderWhatif();
}
function closeWhatif() { WHATIF.open = false; renderWhatif(); }
function renderWhatif() {
  const host = document.getElementById('whatifpick');
  if (!WHATIF.open) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const rows = whatifShown(), all = whatifRows();
  if (rows.length) WHATIF.i = ((WHATIF.i % rows.length) + rows.length) % rows.length;
  const list = rows.map((m, i) => h('button', {
    class: 'wi-row' + (i === WHATIF.i ? ' cur' : '') + (m.model === WHATIF.model ? ' on' : ''),
    onclick: () => armWhatif(m.model),
  }, h('span', { class: 'wi-n' }, (m.model === WHATIF.model ? '● ' : '○ ') + m.model),
     h('span', { class: 'wi-t' }, WHATIF.cat ? (m.approx ? '~' : '') + '$' + m.eff.toFixed(2) + '/M'
       : hTok(m.tokens))));
  if (all.length > rows.length)
    list.push(h('div', { class: 'hint' }, '… ' + (all.length - rows.length) + ' more — filter to narrow'));
  const filter = h('input', { id: 'wi-filter', type: 'search', placeholder: 'f filter…', value: WHATIF.q,
    oninput: e => { WHATIF.q = e.target.value; WHATIF.i = 0; renderWhatif();
      const el = document.getElementById('wi-filter');
      if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } } });
  filter.addEventListener('keydown', e => {
    if (e.key === 'Escape') { WHATIF.q = ''; WHATIF.i = 0; renderWhatif(); e.preventDefault(); }
    else if (e.key === 'Enter') { const r = whatifShown(); if (r.length) armWhatif(r[WHATIF.i % r.length].model); e.preventDefault(); }
    else if (e.key === 'Tab') { whatifFlip(); const el = document.getElementById('wi-filter'); if (el) el.focus(); e.preventDefault(); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { stepWhatif(e.key === 'ArrowDown' ? 1 : -1); e.preventDefault(); }
    e.stopPropagation();
  });
  const tier = h('div', { class: 'wi-tier' },
    h('div', { class: 'pr-views' },
      h('button', { class: WHATIF.cat ? null : 'on', onclick: () => { if (WHATIF.cat) whatifFlip(); } }, 'your models'),
      h('button', { class: WHATIF.cat ? 'on' : null, onclick: () => { if (!WHATIF.cat) whatifFlip(); } }, 'models.dev')),
    h('span', { class: 'tr-note' }, WHATIF.cat ? 'eff $/M at your mix — cheapest first' : 'tokens you ran through each'));
  const panel = h('div', { class: 'tr-panel rp-panel wi-panel' },
    h('div', { class: 'tr-head' }, h('h3', null, 'Compare model rates'), filter,
      h('button', { class: 'tr-close', onclick: closeWhatif }, 'esc ✕')),
    h('div', { class: 'pr-intro' }, 'Compare a session’s tree against one model’s list rates — ',
      h('b', null, '“what would this session cost at this model’s rates?”'),
      ' The session’s Subagents tab and Overview reprice; every other view keeps its actual cost.'),
    tier,
    rows.length ? h('div', { class: 'wi-list' }, list)
      : h('div', { class: 'hint' }, 'no model matches — clear the filter to widen'),
    h('div', { class: 'tr-nav', style: 'margin-top:12px' },
      h('span', { class: 'tr-note' }, 'j/k move · h/l/Tab tier · f filter · Enter arms · w again clears it · esc cancels')));
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
}
function stepWhatif(dir) {
  const n = whatifShown().length;
  if (!n) return;
  WHATIF.i = ((WHATIF.i + dir) % n + n) % n;
  renderWhatif();
  const cur = document.querySelector('#whatifpick .wi-row.cur');
  if (cur) cur.scrollIntoView({ block: 'nearest' });
}

function scopeLabel(sc) {
  if (sc.kind === 'y') return sc.year;
  if (sc.kind === 'm') return monthLabel(sc.month);
  if (sc.kind === 'd') return sc.day;
  if (sc.kind === 'p') return projName(sc.project);
  if (sc.kind === 'h') return sc.source;
  if (sc.kind === 'H') return 'all harnesses';
  if (sc.kind === 'M') return sc.machine;
  if (sc.kind === 's') return sessionLabel(sc);
  return 'all time';
}
function sessionLabel(sc) {
  const t = ((sc.session && sc.session.title) || '').trim() || sc.id;
  return t.length > 60 ? t.slice(0, 59) + '…' : t;
}
function renderOverview(root, sc, ws) {
  if (sc.kind === 's') { renderSessionOverview(root, sc); return; }
  root.appendChild(statTiles(ws));
  if (sc.kind === 'all') {
    const months = monthRows(ws);
    if (months.length) root.appendChild(pane((byTokens() ? 'Tokens' : 'Spend') + ' by month', barChart(months)));
    const years = [...new Set(ws.map(w => w.date.slice(0, 4)))].filter(y => /^\d{4}$/.test(y)).sort().reverse();
    if (years.length) {
      const year = VIEW.calYear && years.includes(VIEW.calYear) ? VIEW.calYear : years[0];
      const byDate = new Map(dayRows(ws.filter(w => w.date.startsWith(year))).map(r => [r.day, r]));
      root.appendChild(pane('Calendar · daily ' + chartNoun(),
        years.length > 1 ? h('div', { class: 'ychips' }, years.map(y =>
          h('button', { class: y === year ? 'on' : null, onclick: () => { VIEW.calYear = y; render(false); } }, y))) : null,
        calendar(year, byDate)));
    }
  }
  if (sc.kind === 'y') {
    const months = monthRows(ws);
    if (months.length) root.appendChild(pane((byTokens() ? 'Tokens' : 'Spend') + ' by month', barChart(months)));
  }
  if (sc.kind === 'p') {
    const months = monthRows(ws);
    if (months.length > 1) root.appendChild(pane((byTokens() ? 'Tokens' : 'Spend') + ' by month', barChart(months)));
  }
  if (sc.kind === 'M') {
    const meta = MMETA[sc.machine] || {};
    const dl = h('dl', { class: 'meta' },
      h('dt', null, 'status'), h('dd', null, meta.live ? '● live — full drill-in' : '○ pulled summary'));
    if (!meta.live && meta.exportedAt) {
      const age = relAge(meta.exportedAt);
      dl.append(h('dt', null, 'pulled'), h('dd', null, dt(meta.exportedAt) + (age ? ' (' + age + ')' : '')));
    }
    if (!meta.live && meta.version) dl.append(h('dt', null, 'opentab'), h('dd', null, meta.version));
    const card = h('section', { class: 'pane' }, h('h3', null, 'Machine · ' + sc.machine), dl);
    // Demo mode must not expose network side effects.
    if (META.serve && meta.refreshable && !META.demo)
      card.appendChild(h('button', { class: 'hbtn', title: 're-pull this machine over ssh',
        onclick: () => refreshMachine(sc.machine) }, '↻ re-pull'));
    else if (!meta.live)
      card.appendChild(h('div', { class: 'hint' }, 'summary only — Turns/Tools/Context aren\'t exported (opentab --serve to re-pull)'));
    else if (!META.machines)
      card.appendChild(h('div', { class: 'hint' }, 'only this machine — `opentab machines pull HOST` fetches another box\'s spend over SSH and merges it here'));
    root.appendChild(card);
  }
  const econ = tokenEconomicsPane(ws, scopeLabel(sc));
  if (econ) root.appendChild(econ);
  if (sc.kind !== 'p') {
    const projectDrill = (sc.kind === 'h' || sc.kind === 'H') ? (r => setMsub('project', r.project))
      : sc.kind === 'M' ? null : undefined;
    root.appendChild(pane('Top projects', projectsTable('t-ov-projects', ws, 8, projectDrill)));
  }
  root.appendChild(pane('Top sessions', topSessionsTable('t-ov-sessions', ws, 8)));
  root.appendChild(pane(sc.kind === 'd' ? 'Model mix' : 'Top models', modelsTable('t-ov-models', modelAgg(ws), 8)));
}
function renderSessionOverview(root, sc) {
  const w = sc.session;
  if (!w) { root.appendChild(pane(null, h('div', { class: 'hint' }, 'session not found: ' + sc.id))); return; }
  root.appendChild(h('h2', { class: 'title' }, w.title));
  root.appendChild(h('dl', { class: 'meta' },
    h('dt', null, 'project'), h('dd', null, h('a', { href: '#/p/' + encodeURIComponent(w.project) }, shortPath(w.project))),
    h('dt', null, 'date'), h('dd', null, dt(w.date)),
    w.dur != null ? [h('dt', null, 'worked'), h('dd', null, hDur(w.dur))] : null,
    w.usageSeconds != null ? [h('dt', null, 'voice/API duration'), h('dd', null, w.usageSeconds + 's · ' + (w.usageStatus || 'reported'))] : null,
    META.combined && w.source ? [h('dt', null, 'harness'), h('dd', null, w.source)] : null,
    EXTRAS.id === sc.id && EXTRAS.client ? [h('dt', null, 'client'), h('dd', null, EXTRAS.client)] : null,
    META.machines && w.machine ? [h('dt', null, 'machine'), h('dd', null, w.machine)] : null,
    tagsOn() && w.key ? [h('dt', null, 'tags'), h('dd', null, tagChips(w, false))] : null,
    h('dt', null, 'id'), h('dd', null, w.id)));
  root.appendChild(moneyCard(w, whatifTotals(sc.id)));
  if (w.usageSeconds != null) root.appendChild(h('div', { class: 'hint' }, 'Duration charges are estimates at the logged rate ($ view); recorded dollars remain separate.'));
  const econ = tokenEconomicsPane([w], 'this session');
  if (econ) root.appendChild(econ);
  if (EXTRAS.id === sc.id && EXTRAS.loading)
    root.appendChild(h('div', { class: 'hint' }, 'loading turns & tools…'));
  if (EXTRAS.id === sc.id && EXTRAS.failed)
    root.appendChild(h('div', { class: 'hint' }, 'Turns, Tools and Context could not be loaded from ' + META.detailsDir + '. Opened from disk? Serve the report folder over HTTP, e.g. python3 -m http.server.'));
  else if (!META.serve && !Object.prototype.hasOwnProperty.call(DATA.sessionExtras || {}, sc.id)
      && !Object.prototype.hasOwnProperty.call(DATA.detailFiles || {}, sc.id))
    root.appendChild(h('div', { class: 'hint' }, 'For Turns, Tools and Context, export with opentab web --html report.html --include-details or run opentab web.'));
}
function renderDetail(sc, ws) {
  if (TRACE && (sc.kind !== 's' || sc.id !== TRACE.session
      || (TRACE.node == null ? TAB !== 'Turns' || TURN_DRILL == null
        : TAB !== 'Subagents' || (EXTRAS.executions || {})[String(NODE_DRILL)]?.id !== TRACE.node))) clearTrace();
  if (NODE_PROMPT && TAB !== 'Subagents') NODE_DRILL = null;
  if (NODE_PROMPT && (META.demo || !META.serve || sc.kind !== 's' || sc.id !== NODE_PROMPT.session
      || NODE_DRILL !== NODE_PROMPT.index || META.nodeSnapshot !== NODE_PROMPT.snapshot || TAB !== 'Subagents'))
    clearNodePrompt();
  const root = document.getElementById('view');
  root.querySelectorAll('.tool-map').forEach(el => el._resizeObserver?.disconnect());
  root.textContent = '';
  // Model drills stay in place everywhere; partition axes drill inside another box.
  const box = sc.kind === 'M' || sc.kind === 'h' || sc.kind === 'H';
  if (TAB === 'Economics') renderModelEconomics(root, ws);
  else if (TAB === 'Overview') renderOverview(root, sc, ws);
  else if (TAB === 'Models') {
    const rows = sc.kind === 's' ? (DATA.models[sc.id] || []).map(r => ({ ...r })) : modelAgg(ws);
    root.appendChild(pane('Models · ' + scopeLabel(sc),
      modelsTable('t-tab-models', rows, undefined, r => setMsub('model', r.model))));
  } else if (TAB === 'Projects') root.appendChild(pane('Projects · ' + scopeLabel(sc),
    projectsTable('t-tab-projects', ws, undefined, box ? (r => setMsub('project', r.project)) : undefined)));
  else if (TAB === 'Sessions') root.appendChild(pane('Sessions · ' + scopeLabel(sc),
    sessionsTable(MSUB && MSUB.dim === 'model' ? 't-model-sessions' : 't-tab-sessions',
      msubFilter(ws), MSUB && MSUB.dim === 'model' ? MSUB.value : null)));
  else if (TAB === 'Harnesses') root.appendChild(pane('Harnesses · ' + scopeLabel(sc),
    sourcesTable('t-tab-sources', ws, box ? (r => setMsub('source', r.source)) : null)));
  else if (TAB === 'Machines') root.appendChild(pane('Machines · ' + scopeLabel(sc),
    machinesTable('t-tab-machines', ws, (sc.kind === 'h' || sc.kind === 'H')
      ? (r => setMsub('machine', r.machine)) : undefined)));
  else if (TAB === 'Subagents') {
    // Solo sessions expose what-if only in Overview; missing model rows suppress partial comparisons.
    const nodes = DATA.nodes[sc.id];
    const tree = nodes && nodes.some(n => n.depth > 0);
    const wi = tree ? whatifTotals(sc.id) : null;
    if (tree && NODE_DRILL != null && nodes[NODE_DRILL]) {
      root.appendChild(executionDetail(nodes, NODE_DRILL, wi)); return;
    }
    if (tree) root.appendChild(delegationPane(nodes));
    if (tree) { const fl = flamePane(nodes); if (fl) root.appendChild(fl); }
    if (!tree) root.appendChild(pane('Session tree', h('div', { class: 'hint' }, 'no subagents in this session')));
    else if (wi) root.appendChild(pane('Session tree · compare ' + wi.target, whatifTree(nodes, wi)));
    else root.appendChild(pane('Session tree', executionTable(nodes, null)));
    if (tree) root.appendChild(h('div', { class: 'hint' }, 'Click an execution for detail; focus a row and use j/k or arrows, then Enter. Model labels are representative, not a full model mix.'));
  } else if (TAB === 'Turns') root.appendChild(pane('Turns · cost over time',
    EXTRAS.loading ? h('div', { class: 'hint' }, 'loading turns…') : turnsTable(EXTRAS.turns, EXTRAS.expiries)));
  else if (TAB === 'Tools') root.appendChild(pane('Tools explorer',
    EXTRAS.loading ? h('div', { class: 'hint' }, 'loading tools…') : toolsTable(EXTRAS.tools, EXTRAS.toolCalls)));
  else if (TAB === 'Context') {
    root.appendChild(pane('Context · window usage',
      EXTRAS.loading ? h('div', { class: 'hint' }, 'loading context…') : contextPane(EXTRAS.context)));
    const c = EXTRAS.context;
    if (!EXTRAS.loading && c && c.comp && c.comp.length) {
      const total = c.comp.reduce((a, r) => a + r.est, 0);
      const title = c.comp.every(r => r.snapshot)
        ? 'Reported context snapshot — ' + hTok(total) + ' tokens'
        : 'What filled it — ~' + hTok(total) + ' of content sent';
      root.appendChild(pane(title, contextCompTable(c.comp)));
    }
  }
}

function renderTabs(sc, tabs) {
  const bar = document.getElementById('tabbar');
  bar.textContent = '';
  const loading = sc.kind === 's' && EXTRAS.id === sc.id && EXTRAS.loading;
  tabs.forEach(t => {
    const ld = loading && (t === 'Turns' || t === 'Tools' || t === 'Context');
    const cls = (t === TAB ? 'on ' : '') + (ld ? 'ld' : '');
    bar.appendChild(h('button', { class: cls.trim() || null,
      onclick: () => { if (t !== TAB) abandonToolNavigation(); TAB = t; render(false); } }, t + (ld ? ' ⋯' : '')));
  });
}
function renderCrumbs(sc) {
  const el = document.getElementById('crumbs');
  el.textContent = '';
  const items = [['all time', sc.kind === 'all' ? null : '#/']];
  if (sc.kind === 'p') items.push([projName(sc.project), null]);
  if (sc.kind === 'H') items.push(['harnesses', null]);
  if (sc.kind === 'h') items.push(['harnesses', '#/h/'], [sc.source, null]);
  if (sc.kind === 'M') items.push(['machines', '#/'], [sc.machine, null]);
  if (sc.year && distinctYears(W).length > 1) items.push([sc.year, sc.kind === 'y' ? null : '#/y/' + sc.year]);
  if (sc.month && sc.kind !== 'm') items.push([monthLabel(sc.month), '#/m/' + sc.month]);
  else if (sc.kind === 'm') items.push([monthLabel(sc.month), null]);
  if (sc.day && sc.kind === 's') items.push([sc.day, '#/d/' + sc.day]);
  else if (sc.kind === 'd') items.push([sc.day, null]);
  if (sc.kind === 's') items.push([sessionLabel(sc), null]);
  items.forEach(([label, href], i) => {
    if (i) el.appendChild(h('span', { class: 'sep' }, '/'));
    el.appendChild(href ? h('a', { href }, label) : h('span', { class: 'here' }, label));
  });
  // The chip is the browser's explicit exit from an in-place drill; Esc pops it first.
  if (MSUB) {
    const lab = { source: 'harness', machine: 'machine', project: 'project', model: 'model' }[MSUB.dim];
    const val = MSUB.dim === 'project' ? projName(MSUB.value) : MSUB.value;
    el.appendChild(h('span', { class: 'sep' }, '·'));
    el.appendChild(h('a', { href: '#', title: 'clear this drill',
      onclick: e => { e.preventDefault(); clearMsub(); } }, lab + ': ' + val + ' ✕'));
  }
}
function chrome() {
  const chips = document.getElementById('hchips');
  chips.textContent = '';
  chips.appendChild(h('span', { class: 'chip' }, 'harness ', h('b', null, META.source)));
  chips.appendChild(h('span', { class: 'chip click', title: 'Set range (R)', onclick: openRange }, 'range ', h('b', null, rangeLabel())));
  chips.appendChild(h('span', { class: 'chip' }, META.serve ? 'live · ' + META.generated : META.generated));
  if (META.demo) chips.appendChild(h('span', { class: 'chip demo' }, 'demo data'));
  if (WHATIF.model) chips.appendChild(h('span', { class: 'chip wi click', title: 'compare-model target (w changes it, w again clears it)',
    onclick: openWhatif }, 'compare ', h('b', null, WHATIF.model)));
  const right = document.getElementById('hright');
  right.textContent = '';
  if (!META.demo) {
    right.appendChild(h('div', { class: 'seg' },
      h('button', { class: MODE === 'real' ? 'on' : null, onclick: () => setCostMode('real') }, 'recorded $'),
      h('button', { class: MODE === 'api' ? 'on' : null, onclick: () => setCostMode('api') }, 'estimates $')));
  }
  right.appendChild(h('div', { class: 'seg', title: 'Chart cost or tokens over time (#)' },
    h('button', { class: byTokens() ? null : 'on', onclick: () => setChartMetric('cost') }, 'charts $'),
    h('button', { class: byTokens() ? 'on' : null, onclick: () => setChartMetric('tokens') }, 'tokens')));
  if (META.demo) { }
  else if (MODE === 'api') right.appendChild(h('span', { class: 'badge est' }, 'estimated · list prices'));
  else if (W.some(w => w.unpriced > 0)) right.appendChild(h('span', { class: 'badge sub' }, '$0 = no recorded cost · press $ to estimate'));
  right.appendChild(h('button', { class: 'hbtn', title: 'Trends (T)', onclick: openTrends }, '▚ trends'));
  right.appendChild(h('button', { class: 'hbtn', title: 'Model prices (P)', onclick: openPrices }, '$/M prices'));
  right.appendChild(h('button', { class: 'hbtn', title: 'Theme (C)', onclick: openTheme }, '◑ theme'));
  right.appendChild(h('button', { class: 'hbtn', title: "What's New (W)",
    onclick: e => openWhatsNew(e.currentTarget) }, '✦ what\'s new'));
  if (META.serve) right.appendChild(h('button', { class: 'hbtn', title: 're-read the data sources',
    onclick: () => fetch('/api/reload', { method: 'POST', headers: { 'Content-Type': 'application/json' } }).then(() => location.reload()) }, '↻ refresh'));
  const hints = document.getElementById('hints');
  hints.textContent = '';
   [['j/k', 'move'], ['Tab', 'panel'], ['h/l', 'tabs'], ['Esc', 'back'], ['$', 'estimates'], ['w', 'compare model'],
    ['t/p/u/m', 'time/proj/harness/machines'], ['T', 'trends'], ['P', 'prices'], ['C', 'theme'], ['W', "what's new"], ['R', 'range']]
    .forEach(([k, lbl]) => hints.append(h('kbd', null, k), ' ' + lbl + '   '));
  document.getElementById('stamp').textContent =
    'generated by OpenTab v' + META.version + ' · ' + META.range + ' · ' + META.generated
    + (META.demo ? ' · demo data (anonymized, rescaled)' : '');
}

function ensureExtras(sc) {
  if (sc.kind !== 's' || EXTRAS.id === sc.id) return;
  const request = ++EXTRAS_REQUEST, session = sc.id;
  clearTrace();
  TURN_DRILL = null;
  abandonToolNavigation();
  // A static report either embeds a session's extras or, written with --details-dir,
  // names one small file per session next to it, fetched like the live endpoint.
  const file = !META.serve && Object.prototype.hasOwnProperty.call(DATA.detailFiles || {}, sc.id)
    ? META.detailsDir + DATA.detailFiles[sc.id] : null;
  if (!META.serve && !file) {
    let x = Object.prototype.hasOwnProperty.call(DATA.sessionExtras || {}, sc.id)
      ? DATA.sessionExtras[sc.id] : {};
    if (Object.prototype.hasOwnProperty.call(DATA.sessionTraces || {}, sc.id))
      x = { ...x, sessionTraces: DATA.sessionTraces[sc.id] };
    EXTRAS = { ...x, id: sc.id, loading: false, turns: x.turns || [], tools: x.tools || [], toolCalls: x.toolCalls || [], context: x.context || null, expiries: x.expiries || [], client: x.client || '' };
    return;
  }
  EXTRAS = { id: sc.id, loading: true, turns: [], tools: [], toolCalls: [], context: null, expiries: [] };
  fetch(file || '/api/session/' + encodeURIComponent(sc.id)).then(r => {
    if (file && !r.ok) throw new Error(r.status + ' ' + r.statusText);  // a missing file
    return r.json();
  }).then(x => {
    const current = curScope();
    if (request !== EXTRAS_REQUEST || current.kind !== 's' || current.id !== session || EXTRAS.id !== session) return;
    EXTRAS = { ...x, id: sc.id, loading: false, turns: x.turns || [], tools: x.tools || [], toolCalls: x.toolCalls || [], context: x.context || null, expiries: x.expiries || [], client: x.client || '' };
    render(false);
  }).catch(err => {
    const current = curScope();
    if (request !== EXTRAS_REQUEST || current.kind !== 's' || current.id !== session || EXTRAS.id !== session) return;
    console.error('session extras failed:', err);
    EXTRAS = { id: sc.id, loading: false, failed: !!file, turns: [], tools: [], toolCalls: [], context: null, expiries: [] };
    render(false);
  });
}

const trendMonths = () => [...new Set(W.map(w => w.date.slice(0, 7)))].filter(m => /^\d{4}-\d{2}$/.test(m)).sort().reverse();
const trendWeeks = () => [...new Set(W.map(w => weekMonday(w.date)).filter(Boolean))].sort().reverse();
const trendYears = () => distinctYears(W);
const trendCount = u => (u === 'month' ? trendMonths() : u === 'week' ? trendWeeks() : trendYears()).length;
function monthSpan(first, last) {
  const out = []; let y = +first.slice(0, 4), m = +first.slice(5, 7);
  const ly = +last.slice(0, 4), lm = +last.slice(5, 7);
  while (y < ly || (y === ly && m <= lm)) { out.push(y + '-' + String(m).padStart(2, '0')); if (++m > 12) { m = 1; y++; } }
  return out;
}
function providerAgg(ws) {
  const m = new Map();
  for (const r of modelAgg(ws)) {
    const prov = r.model.split('/')[0] || 'unknown';
    let a = m.get(prov);
    if (!a) { a = { name: prov, real: 0, api: 0, tokens: 0, runs: 0 }; m.set(prov, a); }
    a.real += r.real; a.api += r.api; a.tokens += r.tokens; a.runs += r.runs;
  }
  return [...m.values()];
}
function trendChart(pairs, opts = {}) {
  const VW = 1040, VH = 300, padT = 30, padB = 42, padX = 12;
  const vals = pairs.map(p => p.value);
  const peak = Math.max(...vals, 1e-9), total = vals.reduce((a, v) => a + v, 0), n = pairs.length;
  const gap = n > 40 ? 1.5 : 3;
  const bw = Math.max(2, Math.min(52, (VW - 2 * padX) / n - gap));
  const step = bw + gap, x0 = (VW - (n * step - gap)) / 2, plotH = VH - padT - padB;
  const valueEach = step >= 38;
  const svg = s('svg', { viewBox: '0 0 ' + VW + ' ' + VH, class: 'tr-chart', role: 'img', 'aria-label': opts.aria || 'trend chart' });
  for (const f of [0.5, 1]) {
    const y = padT + (1 - f) * plotH;
    svg.appendChild(s('line', { x1: x0, y1: y, x2: VW - x0, y2: y, stroke: thc('line'), 'stroke-width': 1 }));
    if (f !== 1 && !valueEach) svg.appendChild(s('text', { x: VW - x0, y: y - 4, 'text-anchor': 'end', 'font-size': 11, fill: thc('mut'), text: chartLabel(peak * f) }));
  }
  svg.appendChild(s('line', { x1: x0, y1: VH - padB, x2: VW - x0, y2: VH - padB, stroke: thc('axis'), 'stroke-width': 1 }));
  const peakVal = Math.max(...vals), peakIdx = vals.indexOf(peakVal), tickEvery = Math.max(1, Math.ceil(n / 18));
  pairs.forEach((p, i) => {
    const x = x0 + i * step;
    const hgt = Math.max(p.value > 0 ? 2 : 0, plotH * p.value / peak), y = VH - padB - hgt;
    const g = s('g', { class: 'bg', tip: () => (p.tip || (p.label + '\n' + chartExact(p.value))), onclick: p.nav || null });
    g.appendChild(s('rect', { class: 'hit', x, y: padT, width: step, height: VH - padT - padB }));
    if (hgt > 0) g.appendChild(s('path', { d: roundTop(x, y, bw, hgt, Math.min(3, bw / 2)), fill: thc('accent') }));
    if (p.value > 0 && (valueEach || i === peakIdx))
      g.appendChild(s('text', { x: x + bw / 2, y: y - 5, 'text-anchor': 'middle', 'font-size': 11, fill: thc('ink2'), text: chartLabel(p.value) }));
    if (i % tickEvery === 0 || i === n - 1)
      g.appendChild(s('text', { x: x + bw / 2, y: VH - 8, 'text-anchor': 'middle', 'font-size': 10, fill: thc('mut'), text: p.label }));
    svg.appendChild(g);
  });
  const summary = h('div', { class: 'tr-summary' });
  if (total > 0)
    summary.append(h('span', null, 'peak ', h('b', null, chartExact(peakVal)), ' on ' + pairs[peakIdx].label),
      h('span', null, 'total ', h('b', null, chartExact(total))), h('span', null, 'avg ', h('b', null, chartExact(total / n))));
  else summary.append(h('span', { class: 'mut' }, 'no ' + chartNoun() + ' in view'));
  return h('div', null, svg, summary);
}
function trendNav(label, idx, count, unit) {
  if (count <= 1) return h('div', { class: 'tr-nav' }, h('span', { class: 'lbl' }, label));
  return h('div', { class: 'tr-nav' },
    h('button', { onclick: () => stepTrend(unit, -1), disabled: idx <= 0 ? '' : null, title: 'newer' }, '◀'),
    h('span', { class: 'lbl' }, label),
    h('button', { onclick: () => stepTrend(unit, 1), disabled: idx >= count - 1 ? '' : null, title: 'older' }, '▶'),
    h('span', { class: 'pos' }, (idx + 1) + ' / ' + count + ' · j/k'));
}
function stepTrend(unit, dir) {
  const key = unit === 'month' ? 'monthIdx' : unit === 'week' ? 'weekIdx' : 'yearIdx';
  TRENDS[key] = Math.max(0, Math.min(trendCount(unit) - 1, TRENDS[key] + dir));
  renderTrends();
}
// `count` maps to messages or sessions according to the active ranking.
const TREND_SORT_VAL = {
  name: r => String(r.name).toLowerCase(), cost: r => r.cost, tokens: r => r.tokens,
  count: r => (r.runs != null ? r.runs : r.sessions),
};
const TREND_SORT_ASC = new Set(['name']);
// Stable sorting preserves caller cost order as the secondary ranking.
function trendSorted(rows) {
  const key = TREND_SORT_VAL[TRENDS.sort] ? TRENDS.sort : 'cost';
  const val = TREND_SORT_VAL[key], flip = TRENDS.desc ? -1 : 1;
  return rows.slice().sort((a, b) => { const x = val(a), y = val(b); return (x < y ? -1 : x > y ? 1 : 0) * flip; });
}
function rankedBars(rows, cfg) {
  const peak = Math.max(...rows.map(r => r.cost), 0), total = rows.reduce((a, r) => a + r.cost, 0);
  const key = TREND_SORT_VAL[TRENDS.sort] ? TRENDS.sort : 'cost';
  const th = (k, label, cls) => h('th', {
    class: (cls || '') + ' st' + (key === k ? ' sorted' : ''),
    onclick: () => { TRENDS.desc = key === k ? !TRENDS.desc : !TREND_SORT_ASC.has(k); TRENDS.sort = k; renderTrends(); },
  }, label, key === k ? (TRENDS.desc ? ' ▾' : ' ▴') : '');
  rows = trendSorted(rows);
  const head = h('tr', null, th('name', cfg.nameLabel, 'l'), h('th', { class: 'l' }, ''),
    th('cost', 'Cost'), h('th', null, 'Share'), cfg.extra.map(c => th(c.key, c.label)));
  const body = rows.map(r => h('tr', cfg.onRow ? { class: 'rowlink', onclick: () => cfg.onRow(r) } : null,
    h('td', { class: 'l' }, cfg.nameFmt ? cfg.nameFmt(r) : r.name),
    h('td', { class: 'bar' }, h('div', { class: 'hb' }, h('i', { style: '--w:' + (peak > 0 ? Math.max(2, Math.round(100 * r.cost / peak)) : 0) + '%' }))),
    h('td', null, moneyCell(r.cost)), h('td', { class: 'mut' }, pct(r.cost, total)),
    cfg.extra.map(c => h('td', { class: c.cls || null }, c.get(r)))));
  return h('table', { class: 'rank' }, h('thead', null, head), h('tbody', null, body));
}
function trendDrillRows() {
  const { kind, key } = TRENDS.drill, out = [];
  for (const w of W) {
    let c = 0, tok = 0;
    if (kind === 'source' || kind === 'machine' || kind === 'project') {
      const v = kind === 'machine' ? (w.machine || 'unknown')
        : kind === 'project' ? (w.project || 'unknown') : (w.source || META.source);
      if (v !== key) continue;
      c = cost(w); tok = w.tokens;
    } else {
      for (const r of (DATA.models[w.id] || [])) {
        if (kind === 'model' ? r.model === key : (r.model.split('/')[0] || 'unknown') === key) { c += mCost(r); tok += r.tokens; }
      }
      if (!c && !tok) continue;
    }
    out.push({ id: w.id, date: w.date, title: w.title, cost: c, tokens: tok });
  }
  return out.sort((a, b) => b.cost - a.cost || b.tokens - a.tokens);
}
function trendDrill() {
  const { kind, key } = TRENDS.drill;
  const label = kind === 'project' ? shortPath(key) : key;
  const model = kind === 'model';
  const tab = model ? (TRENDS.drillTab || 'Economics') : 'Sessions';
  const tabs = model ? h('div', { class: 'tr-tabs' }, ['Economics', 'Sessions'].map(t =>
    h('button', { class: t === tab ? 'on' : null,
      onclick: () => { TRENDS.drillTab = t; renderTrends(); } }, t))) : null;
  const nav = back => h('div', { class: 'tr-nav' }, back, tabs,
    h('span', { class: 'lbl' }, tab + ' · ' + label));
  const back = h('button', { class: 'hbtn', onclick: () => { TRENDS.drill = null; TRENDS.drillTab = null; renderTrends(); } }, '← back');
  if (model && tab === 'Economics') {
    const body = h('div');
    renderModelEconomics(body, W, key);
    return h('div', null, nav(back), body);
  }
  const rows = trendDrillRows();
  if (!rows.length) return h('div', null, nav(back), h('div', { class: 'hint' }, 'No sessions used ' + label + ' in the active range.'));
  const total = rows.reduce((a, r) => a + r.cost, 0);
  const head = h('tr', null, h('th', { class: 'l' }, 'Started'), h('th', null, 'Cost'), h('th', null, 'Tokens'), h('th', { class: 'l' }, 'Title'));
  const body = rows.map(r => h('tr', { class: 'rowlink', onclick: () => {
    if (model) openTrendSession(r.id); else { closeTrends(); go('s', r.id); }
  } },
    h('td', { class: 'l mut' }, r.date.slice(0, 10)), h('td', null, moneyCell(r.cost)),
    h('td', { class: 'mut' }, hTok(r.tokens)), h('td', { class: 'l' }, r.title)));
  return h('div', null,
    nav(back),
    h('div', { class: 'tr-nav' },
      h('span', { class: 'mut' }, rows.length + ' session(s) · ' + money(total) + ' · most spend first')),
    h('table', { class: 'rank' }, h('thead', null, head), h('tbody', null, body)));
}
function openTrendSession(id) {
  const to = '#/s/' + encodeURIComponent(id);
  if (location.hash === to) { closeTrends(); return; }
  RETURN = { from: location.hash, to, msub: MSUB, tab: TAB,
    trends: { ...TRENDS, open: true, drillTab: 'Sessions' } };
  TRENDS.open = false;
  location.hash = to;
}
// Bars follow the chart metric; tooltips always carry both figures.
const periodTip = (label, r) => label + '\n' + (r ? money(r.cost) + ' · ' + hTok(r.tokens) + ' tokens' : 'no usage');
const trendEmpty = () => h('div', { class: 'hint' }, 'No ' + chartNoun() + ' in the active range.');
function trendDaily() {
  const months = trendMonths();
  if (!months.length) return trendEmpty();
  const idx = Math.max(0, Math.min(TRENDS.monthIdx, months.length - 1)), month = months[idx];
  const byDay = new Map(dayRows(W.filter(w => w.date.startsWith(month))).map(r => [+r.day.slice(8, 10), r]));
  const dayVal = d => byDay.has(d) ? chartVal(byDay.get(d)) : 0;
  // Omit future empty days so an in-progress month does not compress its bars.
  let last = 0;
  for (let d = 1; d <= daysInMonth(month); d++) if (dayVal(d) > 0) last = d;
  const pairs = [];
  for (let d = 1; d <= last; d++) {
    const date = month + '-' + String(d).padStart(2, '0'), v = dayVal(d);
    pairs.push({ label: String(d), value: v, tip: periodTip(date, byDay.get(d)), nav: v > 0 ? (() => { closeTrends(); go('d', date); }) : null });
  }
  return h('div', null, trendNav('Daily ' + chartNoun() + ' · ' + month, idx, months.length, 'month'), trendChart(pairs, { aria: 'daily ' + chartNoun() + ' ' + month }));
}
function trendWeekly() {
  const weeks = trendWeeks();
  if (!weeks.length) return trendEmpty();
  const idx = Math.max(0, Math.min(TRENDS.weekIdx, weeks.length - 1)), monday = weeks[idx];
  const byDate = new Map(dayRows(W.filter(w => weekMonday(w.date) === monday)).map(r => [r.day, r]));
  const pairs = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((nm, i) => {
    const date = addDays(monday, i), r = byDate.get(date), v = r ? chartVal(r) : 0;
    return { label: nm, value: v, tip: periodTip(date, r), nav: v > 0 ? (() => { closeTrends(); go('d', date); }) : null };
  });
  return h('div', null, trendNav('Weekly ' + chartNoun() + ' · ' + monday + ' – ' + addDays(monday, 6), idx, weeks.length, 'week'), trendChart(pairs, {}));
}
function trendMonthly() {
  const rows = monthRows(W);
  if (!rows.length) return trendEmpty();
  const byM = new Map(rows.map(r => [r.month, r]));
  const pairs = monthSpan(rows[0].month, rows[rows.length - 1].month).map(m => {
    const r = byM.get(m), v = r ? chartVal(r) : 0;
    return { label: monthLabel(m), value: v, tip: periodTip(monthLabel(m), r), nav: v > 0 ? (() => { closeTrends(); go('m', m); }) : null };
  });
  return h('div', null, h('div', { class: 'tr-nav' }, h('span', { class: 'lbl' }, 'Monthly ' + chartNoun())), trendChart(pairs, {}));
}
function trendCalendar() {
  const years = trendYears();
  if (!years.length) return trendEmpty();
  const idx = Math.max(0, Math.min(TRENDS.yearIdx, years.length - 1)), year = years[idx];
  const byDate = new Map(dayRows(W.filter(w => w.date.startsWith(year))).map(r => [r.day, r]));
  const total = [...byDate.values()].reduce((a, r) => a + chartVal(r), 0);
  return h('div', null,
    trendNav((byTokens() ? 'Token' : 'Spend') + ' calendar · ' + year, idx, years.length, 'year'),
    calendar(year, byDate, date => { closeTrends(); go('d', date); }),
    h('div', { class: 'tr-summary' }, h('span', null, 'total ', h('b', null, chartExact(total))), h('span', { class: 'mut' }, byDate.size + ' active days')));
}
// Mirrors accounting/averages.py: nearest-rank p90, median of the middle pair.
function spreadOf(values) {
  const v = values.slice().sort((a, b) => a - b), n = v.length;
  if (!n) return null;
  const mid = n >> 1, median = n % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
  const p90 = v[Math.min(n, Math.max(1, Math.ceil(0.9 * n))) - 1];
  return { median, mean: v.reduce((a, b) => a + b, 0) / n, p90, max: v[n - 1], count: n };
}
function rangeBounds() {
  const r = RANGE;
  if (r.kind === 'days') return [isoDaysAgo(r.n), null];
  if (r.kind === 'months') return [isoMonthsAgo(r.n), null];
  if (r.kind === 'ytd') return [isoToday().slice(0, 4) + '-01-01', null];
  if (r.kind === 'since') return [r.since || null, r.until || null];
  return [null, null];
}
// Days run from the later of the range start and the first recorded session, so a
// window that predates your history doesn't dilute the per-day rates.
function rangeAverages(ws) {
  const dated = ws.filter(w => /^\d{4}-\d{2}-\d{2}/.test(w.date || ''));
  if (!dated.length) return null;
  const days = [...new Set(dated.map(w => w.date.slice(0, 10)))].sort();
  const history = ALL_W.map(w => (w.date || '').slice(0, 10)).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort()[0] || null;
  const [since, until] = rangeBounds(), today = isoToday();
  const floor = [since, history].filter(Boolean).sort().pop() || days[0];
  const start = floor < days[0] ? floor : days[0];
  const capped = until && until < today ? until : today;
  const end = capped > days[days.length - 1] ? capped : days[days.length - 1];
  const span = Math.round((Date.parse(end + 'T00:00:00Z') - Date.parse(start + 'T00:00:00Z')) / 864e5) + 1;
  const worked = dated.filter(w => w.dur != null).map(w => w.dur);
  return { start, end, calendarDays: Math.max(span, days.length), activeDays: days.length,
    sessions: dated.length, cost: sum(dated, cost), tokens: sum(dated, w => w.tokens),
    costSpread: spreadOf(dated.map(cost)), tokenSpread: spreadOf(dated.map(w => w.tokens)),
    workedSpread: spreadOf(worked) };
}
function trendSummary() {
  const a = rangeAverages(W);
  if (!a) return h('div', { class: 'hint' }, 'No sessions in the active range.');
  const perDay = v => v / a.calendarDays, perActive = v => v / a.activeDays;
  const num = v => v === Math.round(v) || v >= 100 ? Math.round(v).toLocaleString('en-US') : v < 10 ? v.toFixed(2) : v.toFixed(1);
  const tok = v => hTok(Math.round(v)), dur = v => v >= 1 ? hDur(v) : '0s';
  const label = MODE === 'api' ? 'Est. cost' : 'Cost';
  const isMoney = f => f === money;
  // Same shape as the TUI: one metric per row, read across total → per day → per active day.
  const grid = (head, rows) => h('div', { class: 'scroll' }, h('table', { class: 'sum-table' },
    h('thead', null, h('tr', null, ['', ...head].map((c, i) => h('th', { class: i ? 'r' : null }, c)))),
    h('tbody', null, rows.map(([k, f, vals]) => h('tr', null, h('td', null, k),
      ...vals.map((v, i) => h('td', { class: 'r' + (isMoney(f) ? ' m' : '') + (i === 0 && head[0] === 'Total' ? ' sum-total' : '') }, f(v))))))));
  const rates = [['Sessions', num, a.sessions], [label, money, a.cost], ['Tokens', tok, a.tokens]]
    .map(([k, f, t]) => [k, f, [t, perDay(t), perActive(t)]]);
  const totals = pane('Summary',
    h('div', { class: 'hint' }, a.start + ' → ' + a.end + ' · ' + a.calendarDays.toLocaleString('en-US')
      + ' days, ' + a.activeDays.toLocaleString('en-US') + ' active'),
    grid(['Total', '/ day', '/ active day'], rates),
    h('div', { class: 'hint sum-note' }, 'Sessions count on the day they started.'));
  const spreads = [[label, a.costSpread, money], ['Tokens', a.tokenSpread, tok]];
  if (a.workedSpread) spreads.push(['Worked', a.workedSpread, dur]);
  const rows = spreads.map(([k, sp, f]) => [k, f, [sp.median, sp.mean, sp.p90, sp.max]]);
  const notes = [];
  if (a.costSpread.median > 0 && a.costSpread.mean >= 2 * a.costSpread.median)
    notes.push(h('div', { class: 'hint' }, 'The mean is ' + (a.costSpread.mean / a.costSpread.median).toFixed(1)
      + '× the median: a few large sessions carry the average.'));
  if (a.workedSpread && a.workedSpread.count < a.sessions)
    notes.push(h('div', { class: 'hint' }, 'Worked covers ' + a.workedSpread.count.toLocaleString('en-US') + ' of '
      + a.sessions.toLocaleString('en-US') + ' sessions: the other ' + (a.sessions - a.workedSpread.count).toLocaleString('en-US')
      + ' have no recorded working time.'));
  if (MODE !== 'api' && W.some(w => w.unpriced > 0))
    notes.push(h('div', { class: 'hint' }, 'Unpriced subscription usage counts as $0: press $ to estimate it.'));
  const spread = pane('Per session',
    h('div', { class: 'hint' }, a.sessions.toLocaleString('en-US') + ' sessions'),
    grid(['Median', 'Mean', 'p90', 'Max'], rows),
    notes.length ? h('div', { class: 'sum-note' }, ...notes) : null);
  return h('div', null, h('div', { class: 'sum-grid' }, totals, spread), tokenEconomicsPane(W, rangeLabel()));
}
function trendModels() {
  const rows = modelAgg(W).map(r => ({ name: r.model, cost: mCost(r), runs: r.runs, tokens: r.tokens }))
    .filter(r => r.cost > 0).sort((a, b) => b.cost - a.cost);
  if (!rows.length) return h('div', { class: 'hint' }, 'No priced model spend in the active range.');
  return rankedBars(rows, { nameLabel: 'Model', nameFmt: r => modelCell(r.name),
    onRow: r => { TRENDS.drill = { kind: 'model', key: r.name }; TRENDS.drillTab = 'Economics'; renderTrends(); },
    extra: [{ key: 'tokens', label: 'Tokens', get: r => hTok(r.tokens), cls: 'mut' }, { key: 'count', label: 'Msgs', get: r => String(r.runs), cls: 'mut' }] });
}
function trendProviders() {
  const rows = providerAgg(W).map(r => ({ name: r.name, cost: MODE === 'api' ? r.api : r.real, runs: r.runs, tokens: r.tokens }))
    .filter(r => r.cost > 0 || r.tokens > 0).sort((a, b) => b.cost - a.cost || b.tokens - a.tokens);
  if (!rows.length) return h('div', { class: 'hint' }, 'No model usage in the active range.');
  return rankedBars(rows, { nameLabel: 'Provider',
    onRow: r => { TRENDS.drill = { kind: 'provider', key: r.name }; renderTrends(); },
    extra: [{ key: 'tokens', label: 'Tokens', get: r => hTok(r.tokens), cls: 'mut' }, { key: 'count', label: 'Msgs', get: r => String(r.runs), cls: 'mut' }] });
}
function trendProjects() {
  // Ranking and drill must share the same normalized project key.
  const rows = [...groupBy(W, w => w.project || 'unknown')].map(([name, g]) =>
    ({ name, cost: sum(g, cost), sessions: g.length, tokens: sum(g, w => w.tokens) }))
    .sort((a, b) => b.cost - a.cost || b.tokens - a.tokens);
  if (!rows.length) return h('div', { class: 'hint' }, 'No sessions in the active range.');
  return rankedBars(rows, { nameLabel: 'Project',
    nameFmt: r => [projName(r.name), ' ', h('span', { class: 'mut' }, shortPath(r.name))],
    onRow: r => { TRENDS.drill = { kind: 'project', key: r.name }; renderTrends(); },
    extra: [{ key: 'tokens', label: 'Tokens', get: r => hTok(r.tokens), cls: 'mut' }, { key: 'count', label: 'Sess', get: r => String(r.sessions), cls: 'mut' }] });
}
function trendSources() {
  const rows = sourceRows(W).map(r => ({ name: r.source, cost: r.cost, sessions: r.sessions, tokens: r.tokens }))
    .sort((a, b) => b.cost - a.cost || b.tokens - a.tokens);
  if (!rows.length) return h('div', { class: 'hint' }, 'No sessions in the active range.');
  return rankedBars(rows, { nameLabel: 'Harness',
    onRow: r => { TRENDS.drill = { kind: 'source', key: r.name }; renderTrends(); },
    extra: [{ key: 'tokens', label: 'Tokens', get: r => hTok(r.tokens), cls: 'mut' }, { key: 'count', label: 'Sess', get: r => String(r.sessions), cls: 'mut' }] });
}
function trendMachines() {
  const rows = machineRows(W).map(r => ({ name: r.machine, cost: r.cost, sessions: r.sessions, tokens: r.tokens }))
    .sort((a, b) => b.cost - a.cost || b.tokens - a.tokens);
  if (!rows.length) return h('div', { class: 'hint' }, 'No sessions in the active range.');
  return rankedBars(rows, { nameLabel: 'Machine',
    onRow: r => { TRENDS.drill = { kind: 'machine', key: r.name }; renderTrends(); },
    extra: [{ key: 'tokens', label: 'Tokens', get: r => hTok(r.tokens), cls: 'mut' }, { key: 'count', label: 'Sess', get: r => String(r.sessions), cls: 'mut' }] });
}
function openTrends() { TRENDS.open = true; TRENDS.drill = null; if (!TREND_TABS.includes(TRENDS.tab)) TRENDS.tab = 'Summary'; renderTrends(); }
function closeTrends() { TRENDS.open = false; TRENDS.drill = null; renderTrends(); }
function renderTrends() {
  const host = document.getElementById('trends');
  if (!TRENDS.open) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const tab = TRENDS.tab;
  const body = TRENDS.drill ? trendDrill()
    : ({ Summary: trendSummary, Daily: trendDaily, Weekly: trendWeekly, Monthly: trendMonthly, Calendar: trendCalendar,
        Models: trendModels, Providers: trendProviders, Projects: trendProjects,
        Harnesses: trendSources, Machines: trendMachines }[tab])();
  const footer = h('div', { class: 'tr-nav', style: 'margin-top:14px' });
  if (META.demo) footer.append(h('span', { class: 'tr-note' }, 'h/l tabs · j/k page · esc close'));
  else if (MODE === 'api') footer.append(h('span', { class: 'badge est' }, 'estimated · list prices'));
  else if (W.some(w => w.unpriced > 0)) footer.append(h('span', { class: 'tr-note' }, 'press $ to estimate unpriced usage at API list prices'));
  else footer.append(h('span', { class: 'tr-note' }, 'h/l tabs · j/k page · $ estimates · esc close'));
  const panel = h('div', { class: 'tr-panel' },
    h('div', { class: 'tr-head' },
      h('h3', null, 'Trends · ' + rangeLabel()),
      h('div', { class: 'tr-tabs' }, TREND_TABS.map(t => h('button', { class: t === tab ? 'on' : null,
        onclick: () => { TRENDS.tab = t; TRENDS.drill = null; renderTrends(); } }, t))),
      h('button', { class: 'tr-close', onclick: closeTrends }, 'esc ✕')),
    body, footer);
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
}

// --- Home: the cockpit over dashboard tiles (mirrors tui/views/home.py) ---------
// Cost-mode figures are computed here from the payload, so `$` re-prices them in
// place; live context, plan meters and retention come precomputed in DATA.home.
const HOME_DATA = Object.assign({ live: {}, plans: [], retention: [], lanes: [], widgets: null, machines: [] }, DATA.home || {});
// focus: 'chart' once Enter stepped into the chart; only then do h/l walk its days.
const HOME = { open: false, index: 0, day: 29, retHash: null, zoom: null, shown: [], focus: '', pick: null };
const H_WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
// Home's widgets at their default sizes (views.home.WIDGETS); the payload carries the
// shown ones as [widget, size] in the order and sizes chosen with e in the terminal app.
const H_DEFAULT = [['now', '2/3'], ['plans', '1/3'], ['days', '2/3'], ['models', '1/3'], ['projects', '1/3'], ['look', '2/3'], ['month', '1/3'], ['tokens', '1/3'], ['averages', '1/3']];
const H_SIZES = { full: 12, '2/3': 8, '1/2': 6, '1/3': 4, '1/4': 3 };  // twelfths of a row (views.home.SIZES)
const H_EXTRA = ['today', 'machines', 'calendar', 'harnesses', 'rhythm'];  // off by default
const H_FIXED = { calendarWeeks: 53, averageDays: 30, rhythmDays: 84, heatLevels: 4 };
const H_LIMITS = { laneLimit: 6, laneGap: 1800, laneDormant: 7200, laneMinSpan: 3600, liveMinutes: 20, liveLimit: 5, sessionRatio: 3, sessionMinCost: 1, baselineMin: 0.25, minHistory: 5,
  ratioCap: 20, dayRatio: 2.5, shareJump: 0.25, modelMinCost: 1, paceRatio: 1.3 };
const isoDay = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
const homeWeekday = iso => H_WEEKDAYS[(new Date(iso + 'T12:00:00').getDay() + 6) % 7];
function homeMedian(vals) {
  if (!vals.length) return null;
  const v = vals.slice().sort((a, b) => a - b), m = v.length >> 1;
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}
function homeRatio(value, usual) {
  const r = value / usual;
  return r >= H_LIMITS.ratioCap ? '>' + H_LIMITS.ratioCap + '×' : (r >= 10 ? r.toFixed(0) : r.toFixed(1)) + '×';
}
function homeDaily(ws, costOf) {
  const out = new Map();
  for (const w of ws) { const d = (w.date || '').slice(0, 10); if (d.length === 10) out.set(d, (out.get(d) || 0) + costOf(w)); }
  return out;
}
function homeWindows(daily, today) {
  const win = (end, n) => { let t = 0; for (let i = 0; i < n; i++) t += daily.get(addDays(end, -i)) || 0; return t; };
  const usual = vals => vals.some(v => v > 0) ? homeMedian(vals) : null;
  const prior = [];
  for (let i = 1; i < 29; i++) { const v = daily.get(addDays(today, -i)) || 0; if (v > 0) prior.push(v); }
  const spark = [];
  for (let i = 29; i >= 0; i--) spark.push(daily.get(addDays(today, -i)) || 0);
  return {
    today: daily.get(today) || 0, usualDay: homeMedian(prior),
    week: win(today, 7), usualWeek: usual([1, 2, 3, 4].map(k => win(addDays(today, -7 * k), 7))),
    month: win(today, 30), usualMonth: usual([1, 2, 3].map(k => win(addDays(today, -30 * k), 30))),
    spark,
  };
}
function homePace(daily, today) {
  const month = today.slice(0, 7), dom = +today.slice(8, 10);
  const lastMonth = addDays(month + '-01', -1).slice(0, 7);
  let soFar = 0, previous = 0;
  for (const [d, v] of daily) { if (d.startsWith(month)) soFar += v; else if (d.startsWith(lastMonth)) previous += v; }
  if (soFar <= 0 || dom < 3) return { pace: null, lastMonth: previous };
  return { pace: soFar / dom * daysInMonth(month), lastMonth: previous };
}
function homeOutliers(ws, costOf, daily, today, recentModels, earlierModels, cash = money) {
  const out = [];
  const weekStart = addDays(today, -6), historyStart = addDays(today, -36);
  const thisWeek = ws.filter(w => (w.date || '').slice(0, 10) >= weekStart);
  const history = ws.filter(w => { const d = (w.date || '').slice(0, 10); return d >= historyStart && d < weekStart; })
    .map(costOf).filter(c => c >= H_LIMITS.baselineMin);
  if (thisWeek.length && history.length >= H_LIMITS.minHistory) {
    const top = thisWeek.reduce((a, w) => costOf(w) > costOf(a) ? w : a);
    const typical = homeMedian(history), c = costOf(top);
    if (c >= H_LIMITS.sessionMinCost && typical > 0 && c >= H_LIMITS.sessionRatio * typical)
      out.push({ kind: 'session', key: top.id, text: cash(c) + ' session, ' + homeRatio(c, typical) + ' typical · ' + top.title });
  }
  const usualDays = [];
  for (let i = 7; i < 35; i++) { const v = daily.get(addDays(today, -i)) || 0; if (v > 0) usualDays.push(v); }
  if (usualDays.length >= H_LIMITS.minHistory) {
    const usual = homeMedian(usualDays);
    let peak = today;
    for (let i = 0; i < 7; i++) { const d = addDays(today, -i); if ((daily.get(d) || 0) > (daily.get(peak) || 0)) peak = d; }
    const c = daily.get(peak) || 0;
    if (usual > 0 && c >= H_LIMITS.dayRatio * usual)
      out.push({ kind: 'day', key: peak, text: homeWeekday(peak) + ' ' + peak.slice(5) + ': ' + cash(c) + ', ' + homeRatio(c, usual) + ' a usual day' });
  }
  const rt = recentModels.reduce((a, r) => a + r[1], 0), et = earlierModels.reduce((a, r) => a + r[1], 0);
  if (rt > 0 && et > 0) {
    const earlier = new Map(earlierModels);
    for (const [name, c] of recentModels.slice().sort((a, b) => b[1] - a[1])) {
      const share = c / rt, before = (earlier.get(name) || 0) / et;
      if (c >= H_LIMITS.modelMinCost && share - before >= H_LIMITS.shareJump) {
        out.push({ kind: 'model', key: name, text: name.split('/').pop() + ': ' + Math.round(share * 100) + '% of this week (was ' + Math.round(before * 100) + '%)' });
        break;
      }
    }
  }
  return out;
}
function homeModelSplit(ws, est = false) {
  const by = new Map();
  for (const w of ws) for (const r of (DATA.models[w.id] || [])) by.set(r.model, (by.get(r.model) || 0) + (est ? r.api : mCost(r)));
  return [...by].filter(r => r[1] > 0).sort((a, b) => b[1] - a[1]);
}
function homeCacheHit(ws, days) {
  let prompt = 0, read = 0;
  for (const w of ws) {
    if (!days.has((w.date || '').slice(0, 10))) continue;
    for (const r of (DATA.models[w.id] || [])) { prompt += r.input + r.cacheRead + r.cacheWrite; read += r.cacheRead; }
  }
  return { hit: prompt > 0 ? read / prompt : null, prompt };
}
// Subscription usage records $0: with `$` off, Home shows list-price estimates, marked ~.
function homeEstimated(ws) {
  if (META.demo || MODE === 'api') return false;
  const api = ws.reduce((a, w) => a + (w.api || 0), 0), real = ws.reduce((a, w) => a + (w.real || 0), 0);
  return api > 0 && real <= api * 0.01;
}
// ws: every session, for the fixed windows; ranged: the explorer's range, for the
// panels titled with it (MODELS, PROJECTS), like the TUI's home_workflows.
function homeDigest(ws, now, ranged = ws) {
  const est = homeEstimated(ws), today = isoDay(now);
  const costOf = est ? (w => w.api) : cost, cash = est ? (v => '~' + money(v)) : money;
  const daily = homeDaily(ws, costOf);
  const win = homeWindows(daily, today);
  const { pace, lastMonth } = homePace(daily, today);
  const newest = ws.slice().sort((a, b) => (b.last || b.date || '').localeCompare(a.last || a.date || ''));
  const liveCut = new Date(now.getTime() - H_LIMITS.liveMinutes * 60000);
  const liveCutStr = isoDay(liveCut) + ' ' + liveCut.toTimeString().slice(0, 8);
  const live = newest.slice(0, H_LIMITS.liveLimit).filter(w => (w.last || w.date || '') >= liveCutStr);
  const weekStart = addDays(today, -6), monthStart = addDays(today, -36);
  const recent = ws.filter(w => (w.date || '').slice(0, 10) >= weekStart);
  const earlier = ws.filter(w => { const d = (w.date || '').slice(0, 10); return d >= monthStart && d < weekStart; });
  const cacheToday = homeCacheHit(ws, new Set([today]));
  const cachePrior = homeCacheHit(ws, new Set([1, 2, 3, 4, 5, 6, 7].map(i => addDays(today, -i))));
  const alerts = [];
  for (const w of live) {
    const lv = HOME_DATA.live[w.id];
    if (lv && lv.context != null && lv.context >= 0.8)
      alerts.push({ kind: 'session', key: w.id, text: 'context ' + Math.round(lv.context * 100) + '%' + (lv.turnsLeft === 0 ? ', full now' : lv.turnsLeft != null ? ', full in ~' + lv.turnsLeft + ' turns' : '') + ' · ' + w.title });
  }
  for (const p of HOME_DATA.plans) {
    const label = (p.vendor ? p.vendor + ' ' : '') + p.name;
    if (p.runs_out) alerts.push({ kind: 'note', key: 'plan:' + p.vendor, text: label + ' week runs out ' + p.runs_out });
    else if (p.short != null && p.short >= 80) alerts.push({ kind: 'note', key: 'plan:' + p.vendor, text: label + ' 5h window at ' + Math.round(p.short) + '%, resets in ' + p.short_reset });
    else if (p.month != null && p.month >= 80) alerts.push({ kind: 'note', key: 'plan:' + p.vendor, text: label + ' month at ' + Math.round(p.month) + '%, resets in ' + p.month_reset });
  }
  for (const [harness, days, expiring] of HOME_DATA.retention)
    if (expiring > 0) alerts.push({ kind: 'note', key: 'retention:' + harness, text: harness + ' deletes history after ' + days + ' days: ' + expiring + ' session' + (expiring === 1 ? '' : 's') + ' go this week' });
  if (cacheToday.hit != null && cachePrior.hit != null && cacheToday.prompt >= 200000 && cachePrior.hit - cacheToday.hit >= 0.15)
    alerts.push({ kind: 'day', key: today, text: 'cache hit ' + Math.round(cacheToday.hit * 100) + '% today, usually ' + Math.round(cachePrior.hit * 100) + '%' });
  if (pace != null && lastMonth > 0 && pace >= H_LIMITS.paceRatio * lastMonth)
    alerts.push({ kind: 'trends', key: 'Monthly', text: 'on pace for ' + cash(pace) + ' this month, ' + homeRatio(pace, lastMonth) + ' last month' });
  const todays = ws.filter(w => (w.date || '').slice(0, 10) === today);
  const worked = todays.reduce((a, w) => a + (w.dur || 0), 0);
  return Object.assign(win, {
    today_: today, live, last: newest[0] || null, pace, lastMonth, daily, costOf,
    burn: worked >= 60 ? todays.reduce((a, w) => a + costOf(w), 0) / (worked / 3600) : null,
    cacheHit: cacheToday.hit,
    est, cash,
    models: homeModelSplit(ranged, est),
    projects: [...groupBy(ranged, w => w.project)].map(([p, g]) => [p, g.reduce((a, w) => a + costOf(w), 0)])
      .filter(r => r[1] > 0).sort((a, b) => b[1] - a[1]),
    outliers: alerts.concat(homeOutliers(ws, costOf, daily, today, homeModelSplit(recent, est), homeModelSplit(earlier, est), cash)),
  });
}
function homeVersus(value, usual) {
  if (usual == null || usual <= 0) return value > 0 ? 'building your baseline…' : '';
  const r = value / usual;
  if (r >= 0.85 && r <= 1.15) return '≈ usual';
  return (r > 1 ? '▲' : '▼') + homeRatio(value, usual) + ' usual';
}
// "working" while the agent logged something in the last 90 seconds, else "idle 7m".
function homeActivity(w, now) {
  const t = Date.parse((w.last || w.date || '').replace(' ', 'T'));
  if (isNaN(t)) return h('span');
  const secs = (now.getTime() - t) / 1000;
  if (secs <= 90) return h('span', { class: 'hm-sel' }, 'working');
  return h('span', { class: 'hm-dim' }, 'idle ' + relAge((w.last || w.date || '').replace(' ', 'T'), now).replace(' ago', ''));
}
// Context fill per recent turn as a sparkline from its own low to high (fill_spark).
// A chart label, as views.home.compact_money: whole dollars, then 1.2k / 12k, no $.
function homeCompact(v) {
  if (v <= 0) return '0';
  if (v < 1) return v.toFixed(1).replace(/^0/, '');
  if (v < 999.5) return String(Math.round(v));
  if (v < 9950) return (v / 1000).toFixed(1) + 'k';
  if (v < 999500) return Math.round(v / 1000) + 'k';
  return Math.round(v / 1e6) + 'M';
}
function homeSpark(values, cells) {
  const recent = values.slice(-cells);
  if (!recent.length) return '';
  const low = Math.min(...recent), span = Math.max(Math.max(...recent) - low, 0.05);
  return recent.map(v => '▁▂▃▄▅▆▇█'[Math.max(0, Math.min(7, Math.floor((v - low) / span * 8 - 1e-9)))]).join('');
}
// One TODAY lane as seconds: work bursts, waits and your messages (lane_cells' rules).
function homeLaneSegs(t, p, live, end) {
  const prompts = new Set(p), work = [], idle = [];
  for (let k = 1; k < t.length; k++) {
    const a = t[k - 1], b = t[k];
    if (!prompts.has(b) && b - a <= H_LIMITS.laneGap) work.push([a, b]);
    else if (b - a <= H_LIMITS.laneDormant) idle.push([a, b]);
  }
  for (const x of t) work.push([x, x]);
  if (live && t.length) idle.push([t[t.length - 1], end]);
  return { work, idle, prompts: p.slice() };
}
function homeMeter(frac, cls) {
  return h('span', { class: 'hm-meter' + (cls ? ' ' + cls : '') }, h('i', { style: 'width:' + Math.max(0, Math.min(100, frac * 100)) + '%' }));
}
// Four log-scaled shades against the peak, as views.home.heat_level (TUI: heat1..heat4).
function homeHeatFill(v, peak) {
  const n = H_FIXED.heatLevels;
  const level = v <= 0 || peak <= 0 ? 0 : v >= peak ? n : Math.max(1, Math.min(n, Math.ceil(Math.log1p(v) / Math.log1p(peak) * n)));
  return TH.heat[Math.round(level * (TH.heat.length - 1) / n)];
}
// The opt-in panels look at fixed windows ending today, like the 30-day chart.
function homeTokens(ws, today) {
  return [['today', 1], ['7 days', 7], ['30 days', 30]].map(([label, n]) => {
    const first = addDays(today, 1 - n), t = { label, uncached: 0, cacheRead: 0, cacheWrite: 0, output: 0 };
    for (const w of ws) {
      const day = (w.date || '').slice(0, 10);
      if (day < first || day > today) continue;
      for (const r of (DATA.models[w.id] || [])) {
        t.uncached += r.input; t.cacheRead += r.cacheRead; t.cacheWrite += r.cacheWrite;
        t.output += r.output + (r.reasoning || 0);  // reasoning is billed as output
      }
    }
    t.total = t.uncached + t.cacheRead + t.cacheWrite;
    return t;
  });
}
function homeAverages(ws, costOf, today) {
  const n = H_FIXED.averageDays, first = addDays(today, 1 - n);
  const inside = ws.filter(w => { const d = (w.date || '').slice(0, 10); return d >= first && d <= today; });
  const costs = inside.map(costOf), worked = inside.map(w => w.dur).filter(v => v != null);
  return { days: n, active: new Set(inside.map(w => w.date.slice(0, 10))).size, sessions: inside.length,
    spend: costs.reduce((a, v) => a + v, 0), median: homeMedian(costs),
    worked: worked.length ? worked.reduce((a, v) => a + v, 0) : null };
}
function homeRhythm(ws, costOf, today) {
  const grid = H_WEEKDAYS.map(() => new Array(24).fill(0)), first = addDays(today, 1 - H_FIXED.rhythmDays);
  for (const w of ws) {
    const m = /^(\d{4}-\d{2}-\d{2})[ T](\d{2})/.exec(w.date || '');
    if (!m || m[1] < first || m[1] > today) continue;
    grid[(new Date(m[1] + 'T12:00:00').getDay() + 6) % 7][+m[2]] += costOf(w);
  }
  return grid;
}
function homeShare(part, whole) {
  if (whole <= 0) return '—';
  const f = part / whole;
  return f > 0 && f < 0.005 ? '<1%' : Math.round(f * 100) + '%';
}
function homeMachineStatus(machine, now) {
  return machine.pulled_at == null ? machine.status
    : 'pulled ' + relAge(new Date(machine.pulled_at * 1000).toISOString(), now);
}
function openHome() { HOME.open = true; HOME.retHash = null; renderHome(); }
function closeHome() { HOME.open = false; renderHome(); }
// Home's fixed windows show every session (ALL_W), the explorer only the range (W): a
// day Home opens outside the range widens it to all time first (TUI: _home_reach).
function homeReach(wanted) {
  if (W.some(wanted) || !ALL_W.some(wanted)) return false;
  RANGE = { kind: 'all', label: 'all time' };
  W = ALL_W;
  RETURN = null;
  resetScopeState();
  return true;
}
function homeGo(cell) {
  if (cell.kind === 'explorer') { closeHome(); HOME.retHash = null; go('', ''); }
  else if (cell.kind === 'session') { closeHome(); go('s', cell.key); HOME.retHash = '#/s/' + encodeURIComponent(cell.key); }
  else if (cell.kind === 'day' || cell.kind === 'chartday') {
    const widened = homeReach(w => (w.date || '').slice(0, 10) === cell.key);
    const hash = '#/d/' + encodeURIComponent(cell.key);
    closeHome();
    // The same day already open emits no hashchange: draw the widened range here.
    if (widened && location.hash === hash) render(false);
    else go('d', cell.key);
    HOME.retHash = hash;
  }
  else if (cell.kind === 'machine') {
    closeHome(); BROWSE = 'machines'; FOCUS = 'machines';
    HOME.retHash = '#/M/' + encodeURIComponent(cell.key);
    if (location.hash === HOME.retHash) { resetScopeState(); render(false); }
    else go('M', cell.key);
  } else if (cell.kind === 'machine-info') return;
  else if (cell.kind === 'trends') { openTrends(); TRENDS.tab = cell.key; renderTrends(); }
  else if (cell.kind === 'model' || cell.kind === 'project') {
    openTrends(); TRENDS.tab = cell.kind === 'model' ? 'Models' : 'Projects';
    TRENDS.drill = { kind: cell.kind, key: cell.key }; renderTrends();
  } else if (cell.kind === 'harness') {
    openTrends(); TRENDS.tab = 'Harnesses'; TRENDS.drill = { kind: 'source', key: cell.key }; renderTrends();
  } else if (cell.kind === 'info') return; else if (cell.kind === 'note') {
    const host = document.getElementById('home-hint');
    if (host) host.textContent = cell.key.startsWith('retention:')
      ? 'Keep Claude Code history: set "cleanupPeriodDays" in ~/.claude/settings.json'
      : cell.key === 'plan:ChatGPT' ? "ChatGPT's own 5-hour and weekly meters, as Codex last logged them"
      : cell.key === 'plan:Claude' ? "Claude's own meters, from OpenTab's last stored reading (usage endpoint or tap)"
      : cell.key === 'plan:Copilot' ? "Copilot's monthly premium quota, from GitHub's usage endpoint"
      : cell.key === 'plan:Grok' ? "Grok's weekly credit meter, from Grok's own log or its billing endpoint"
      : "The plan's own 5-hour and weekly meters";
  }
}
// Flow the shown widgets as views.home.pack_rows does: shares fill a row in order and
// split all of the row's width by size. Narrow screens stack (CSS); minimum widths are
// left to the browser's flex layout.
function homeRows(shown, tiles) {
  const rows = [];
  let used = 0;
  for (const [k, size] of shown) {
    const row = rows[rows.length - 1];
    const units = H_SIZES[size] || 12;
    if (row && used + units <= 12 && row.every(([, s]) => s in H_SIZES)) { row.push([k, size]); used += units; }
    else { rows.push([[k, size]]); used = units; }
  }
  return rows.map(row => {
    return h('div', { class: 'hm-flow' }, ...row.map(([k, s]) => {
      const el = tiles[k]();
      el.style.flex = (H_SIZES[s] || 12) + ' 1 0';
      return el;
    }));
  });
}
function renderHome() {
  const host = document.getElementById('home');
  document.body.classList.toggle('on-home', HOME.open);
  if (!HOME.open) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const now = homeNow(), d = homeDigest(ALL_W, now, W), cash = d.cash, costOf = d.est ? (w => w.api) : cost;
  // Panels show in the saved order, numbered as they show; PLANS only with plan data.
  const known = new Set([...H_DEFAULT.map(([k]) => k), ...H_EXTRA]);
  // With the e picker open, Home previews its draft (TUI: home_widget_draft).
  const chosen = HOME.pick ? HOME.pick.draft.filter(([, on]) => on).map(([k, , size]) => [k, size]) : (HOME_DATA.widgets || H_DEFAULT);
  const shown = chosen.filter(([k]) => known.has(k) && (k !== 'plans' || HOME_DATA.plans.length));
  const P = {};
  shown.forEach(([k], i) => { P[k] = i + 1; });
  // + maximises one panel: it alone fills Home with every row (TUI: home_zoom).
  HOME.shown = shown.map(([k]) => k);
  const Z = HOME.shown.includes(HOME.zoom) ? HOME.zoom : null;
  const all = n => (Z ? Infinity : n);
  const cells = [];
  const cell = (panel, kind, key, hint, ...kids) => {
    const entry = { panel, kind, key, hint };
    const el = h('div', { class: 'hm-cell', role: 'button', tabindex: '-1',
      onclick: e => { e.stopPropagation(); HOME.index = (HOME.cells || []).indexOf(entry); homeGo(entry); } }, ...kids);
    // HOME.cells is the drawn set in screen order (sorted below), not this build order.
    el.addEventListener('mouseenter', () => {
      const i = (HOME.cells || []).indexOf(entry);
      if (i < 0) return;
      HOME.index = i;
      // Leaving the chart for another tile steps out of it, or h/l would walk its days.
      if (HOME.focus === 'chart' && entry.kind !== 'chartday') { HOME.focus = ''; renderHome(); }
      else paintHomeCursor();
    });
    entry.el = el;
    if (panel) cells.push(entry);  // a hidden panel's cells never take the cursor
    return el;
  };
  const tile = (n, title, ...kids) => h('section', { class: 'hm-tile', 'data-panel': n },
    h('h4', null, h('b', null, '[' + n + ']'), ' ' + title + (Z ? ' · maximised · + restores' : '')), ...kids);
  // [1] NOW
  const nowRows = [];
  // Today leads NOW and is the cell Home opens on: Enter goes to the explorer.
  const frac = d.usualDay ? d.today / d.usualDay : 0;
  nowRows.push(cell(P.now, 'explorer', d.today_, 'Enter opens the full explorer',
    h('span', null, 'today'), h('span', { class: 'hm-num' }, cash(d.today)), homeMeter(Math.min(frac, 1), frac > 1.5 ? 'hot' : ''),
    h('span', { class: 'hm-dim' }, d.usualDay ? Math.round(frac * 100) + '% of a usual day' : 'building your baseline…'),
    h('span', { class: 'hm-dim' }, d.burn != null ? 'burn ' + cash(d.burn) + '/worked h' : 'burn —'),
    h('span', { class: 'hm-dim' }, d.cacheHit != null ? 'cache hit ' + Math.round(d.cacheHit * 100) + '%' : 'cache hit —')));
  if (d.live.length) {
    // One grid for every running row (each a subgrid), so their columns line up as
    // the TUI's fixed-width columns do.
    const liveList = h('div', { class: 'hm-live-list' });
    nowRows.push(liveList);
    for (const w of d.live) {
      const lv = HOME_DATA.live[w.id] || {};
      const ctx = lv.context;
      liveList.appendChild(cell(P.now, 'session', w.id, 'Enter opens the session · ' + w.title,
        h('span', { class: 'hm-dot' }, '●'), h('span', { class: 'hm-title' }, w.title),
        h('span', { class: 'hm-dim hm-live-opt' }, (lv.model || '').split('/').pop()),
        h('span', { class: 'hm-dim' }, lv.turns ? lv.turns + ' turns' : ''),
        h('span', { class: 'hm-num' }, cash(costOf(w))),
        h('span', { class: 'hm-ctx' }, 'ctx ', ctx == null ? '—' : [
          (lv.history || []).length ? h('span', { class: 'hm-spark' + (ctx >= 0.8 ? ' hot' : '') }, homeSpark(lv.history, 14))
            : homeMeter(ctx, ctx >= 0.8 ? 'hot' : ''),
          ' ' + Math.round(ctx * 100) + '% ' + (lv.trend || '')]),
        h('span', { class: 'hm-dim hm-live-opt' }, lv.turnsLeft === 0 ? 'full now' : lv.turnsLeft != null ? 'full ~' + lv.turnsLeft + 't' : ''),
        homeActivity(w, now)));
    }
  } else if (d.last) {
    nowRows.push(cell(P.now, 'session', d.last.id, 'Enter opens the session · ' + d.last.title,
      h('span', { class: 'hm-dim' }, 'Nothing running · last:'), h('span', { class: 'hm-title' }, d.last.title),
      h('span', { class: 'hm-num' }, cash(costOf(d.last))), h('span', { class: 'hm-dim' }, relAge((d.last.last || d.last.date || '').replace(' ', 'T'), now))));
  }
  // [3] TODAY: one lane per session on a time axis, earliest start on top.
  const byId = new Map(ALL_W.map(w => [w.id, w]));
  const parseLocal = s => { const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(s || ''); return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]).getTime() / 1000 : NaN; };
  const endSec = now.getTime() / 1000, midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
  const lanesAll = HOME_DATA.lanes.map(l => {
    const base = parseLocal(l.base), w = byId.get(l.id);
    return w && !isNaN(base) ? { w, t: l.t.map(x => base + x), p: l.p.map(x => base + x) } : null;
  }).filter(l => l && l.t.length && l.t[l.t.length - 1] >= midnight);
  const shownLanes = lanesAll.slice().sort((a, b) => b.t[b.t.length - 1] - a.t[a.t.length - 1]).slice(0, all(H_LIMITS.laneLimit))
    .sort((a, b) => a.t[0] - b.t[0]);
  const todayRows = [];
  if (!shownLanes.length) todayRows.push(h('div', { class: 'hm-dim' }, 'No sessions today.'));
  else {
    let first = Math.min(...shownLanes.flatMap(l => l.t.filter(x => x >= midnight)));
    const start = Math.max(midnight, Math.min(first, endSec - H_LIMITS.laneMinSpan)), spanSec = Math.max(1, endSec - start);
    const pct = x => Math.max(0, Math.min(100, (x - start) / spanSec * 100));
    const every = [1, 2, 3, 4, 6, 12].find(n => spanSec / 3600 / n <= 12) || 24;
    const ticks = [];
    const tick0 = new Date(start * 1000); tick0.setMinutes(0, 0, 0);
    for (let t = tick0; t.getTime() / 1000 < endSec; t = new Date(t.getTime() + 3600000)) {
      // Whole hours where they fall, clear of the start label and of "now" at the right.
      if (t.getTime() / 1000 >= start && pct(t.getTime() / 1000) <= 92 && t.getHours() % every === 0)
        ticks.push(h('span', { style: 'left:' + pct(t.getTime() / 1000) + '%' }, String(t.getHours()).padStart(2, '0')));
    }
    if (!ticks.some(t => parseFloat(t.style.left) < 8)) {
      const s0 = new Date(start * 1000);
      ticks.unshift(h('span', { style: 'left:0;transform:none' }, String(s0.getHours()).padStart(2, '0') + ':' + String(s0.getMinutes()).padStart(2, '0')));
    }
    todayRows.push(h('div', { class: 'hm-lane-axis' }, h('span', { class: 'hm-name', style: 'width:220px;flex:none' }),
      h('span', { class: 'hm-track' }, ...ticks, h('span', { class: 'now' }, 'now')), h('span', { class: 'hm-num' })));
    const cut = new Date(now.getTime() - H_LIMITS.liveMinutes * 60000), cutStr = isoDay(cut) + ' ' + cut.toTimeString().slice(0, 8);
    for (const l of shownLanes) {
      const w = l.w, live = (w.last || w.date || '') >= cutStr;
      const segs = homeLaneSegs(l.t, l.p, live, endSec);
      const bar = (cls, a, b) => h('i', { class: cls, style: 'left:' + pct(a) + '%;width:' + Math.max(0, pct(b) - pct(a)) + '%' });
      const track = h('span', { class: 'hm-track' },
        ...segs.idle.filter(([, b]) => b >= start).map(([a, b]) => bar('i', a, b)),
        ...segs.work.filter(([, b]) => b >= start).map(([a, b]) => bar('w', a, b)),
        ...segs.prompts.filter(x => x >= start).map(x => h('b', { class: 'p', style: 'left:' + pct(x) + '%' }, '▲')),
        live ? h('i', { class: 'l' }) : null);
      todayRows.push(cell(P.today, 'session', w.id, 'Enter opens the session · ' + w.title,
        h('span', { class: 'hm-name' }, w.title), track, h('span', { class: 'hm-num' }, cash(costOf(w)))));
      todayRows[todayRows.length - 1].classList.add('hm-lane');
    }
    if (lanesAll.length > shownLanes.length)
      todayRows.push(h('div', { class: 'hm-dim' }, '+' + (lanesAll.length - shownLanes.length) + ' more today'));
  }
  // [4] LAST 30 DAYS
  const peak = Math.max(0, ...d.spark);
  HOME.day = Math.max(0, Math.min(29, HOME.day));
  const bars = h('div', { class: 'hm-bars' }, d.spark.map((v, i) => {
    const day = addDays(d.today_, i - 29);
    // Maximised, every bar carries its rounded value; otherwise only the cursor's.
    const label = v > 0 && (Z === 'days' || i === HOME.day) ? h('b', null, homeCompact(v)) : null;
    const b = h('i', { class: i === HOME.day ? 'on' : null, style: 'height:' + (peak > 0 ? Math.max(v > 0 ? 2 : 0, v / peak * 100) : 0) + '%',
      onclick: e => { e.stopPropagation(); HOME.day = i; renderHome(); } }, label);
    bindTip(b, homeWeekday(day) + ' ' + day + '\n' + cash(v));
    return b;
  }));
  // The scale: the peak at the top right, the usual day at its dashed line.
  const tilde = d.est ? '~' : '', inner = 'calc(2px + (100% - 16px) * ';
  if (peak > 0) bars.appendChild(h('span', { class: 'hm-scale', style: 'top:14px' }, tilde + '$' + homeCompact(peak)));
  if (d.usualDay && peak > 0 && d.usualDay < peak) {
    const at = d.usualDay / peak;
    bars.appendChild(h('u', { style: 'bottom:' + inner + at + ')' }));
    if (at < 0.9) bars.appendChild(h('span', { class: 'hm-scale', style: 'top:auto;bottom:' + inner + at + ');transform:translateY(50%)' }, tilde + '$' + homeCompact(d.usualDay)));
  }
  const dayIso = addDays(d.today_, HOME.day - 29), dayVal = d.spark[HOME.day];
  const chartRows = [bars, h('div', { class: 'hm-axis' }, h('span', null, addDays(d.today_, -29).slice(5)), h('span', null, 'today')),
    cell(P.days, 'chartday', dayIso, HOME.focus === 'chart' ? 'h/l walk the days · Enter opens ' + dayIso + ' · Esc leaves the chart'
      : 'Enter steps into the chart to pick a day',
      h('span', { class: 'hm-sel' }, homeWeekday(dayIso) + ' ' + dayIso.slice(5)), h('span', { class: 'hm-num' }, cash(dayVal)),
      h('span', { class: 'hm-dim' }, d.usualDay ? homeVersus(dayVal, d.usualDay) : '')),
    cell(P.days, 'trends', 'Weekly', 'Enter opens Trends · Weekly', h('span', null, 'week'), h('span', { class: 'hm-num' }, cash(d.week)), h('span', { class: 'hm-dim' }, homeVersus(d.week, d.usualWeek))),
    cell(P.days, 'trends', 'Daily', 'Enter opens Trends · Daily', h('span', null, 'month'), h('span', { class: 'hm-num' }, cash(d.month)), h('span', { class: 'hm-dim' }, homeVersus(d.month, d.usualMonth)))];
  if (d.pace != null) chartRows.push(cell(P.days, 'trends', 'Monthly', 'Enter opens Trends · Monthly', h('span', null, 'pace'), h('span', { class: 'hm-num' }, cash(d.pace)), h('span', { class: 'hm-dim' }, 'this month at today\'s rate')));
  // [5] MODELS
  const split = (panel, kind, rows, label, hint) => {
    const total = rows.reduce((a, r) => a + r[1], 0), top = rows.length ? rows[0][1] : 0;
    if (!rows.length) return [h('div', { class: 'hm-dim' }, 'Nothing priced yet.')];
    return rows.slice(0, all(8)).map(([key, c]) => cell(panel, kind, key, hint + ' · ' + label(key),
      h('span', { class: 'hm-name' }, label(key)), homeMeter(c / top), h('span', { class: 'hm-dim' }, Math.round(c / total * 100) + '%'),
      h('span', { class: 'hm-num' }, cash(c))));
  };
  // [6] WORTH A LOOK
  const look = d.outliers.length ? d.outliers.slice(0, all(6)).map(o => cell(P.look, o.kind, o.key,
    { session: 'Enter opens the session', day: 'Enter opens that day in the explorer', model: 'Enter opens Trends · Models',
      trends: 'Enter opens Trends · ' + o.key, note: 'Enter explains how to fix it' }[o.kind] || '',
    h('span', { class: 'hm-alert' }, '!'), h('span', { class: 'hm-wrap' }, o.text))) : [h('div', { class: 'hm-dim' }, 'Nothing unusual this week.')];
  // Opt-in panels: a year of days, harnesses, the token mix, averages, weekly rhythm.
  const heatGrid = (cols, label, row, wide) => {
    // cols: [[header, [value or null] x7, [date or null] x7]], one per column.
    const peak = Math.max(0, ...cols.flatMap(c => c[1].filter(v => v != null)));
    const grid = h('div', { class: 'hm-heat' + (wide ? ' wide' : '') }, h('span'), ...H_WEEKDAYS.map(row));
    cols.forEach(([head, vals, keys], col) => {
      grid.appendChild(h('span', null, head));
      vals.forEach((v, i) => {
        if (v == null) { grid.appendChild(h('i')); return; }
        const el = h('i', { style: 'background:' + homeHeatFill(v, peak) });
        bindTip(el, label(i, keys ? keys[i] : null, v, col));
        if (keys && keys[i]) {
          el.dataset.day = keys[i];
          el.onclick = e => { e.stopPropagation(); homeGo({ kind: 'day', key: keys[i] }); };
        }
        grid.appendChild(el);
      });
    });
    return grid;
  };
  const calRows = () => {
    const today = new Date(d.today_ + 'T12:00:00'), weeks = H_FIXED.calendarWeeks;
    const start = addDays(d.today_, -(((today.getDay() + 6) % 7) + 7 * (weeks - 1)));
    const cols = [];
    let total = 0, active = 0, best = null, lastMonth = null;
    for (let wk = 0; wk < weeks; wk++) {
      const vals = [], keys = [];
      for (let i = 0; i < 7; i++) {
        const day = addDays(start, wk * 7 + i);
        if (day > d.today_) { vals.push(null); keys.push(null); continue; }
        const v = d.daily.get(day) || 0;
        vals.push(v); keys.push(day); total += v;
        if (v > 0) active++;
        if (v > 0 && (!best || v > best[1])) best = [day, v];
      }
      const month = addDays(start, wk * 7).slice(5, 7);
      cols.push([month !== lastMonth ? MN[+month - 1] : '', vals, keys]);
      lastMonth = month;
    }
    const rows = [heatGrid(cols, (i, day, v) => homeWeekday(day) + ' ' + day + '\n' + cash(v), w => h('span', null, w), false)];
    if (total <= 0) rows.push(cell(P.calendar, 'trends', 'Calendar', 'Enter opens Trends · Calendar', h('span', { class: 'hm-dim' }, 'No spend in this window.')));
    else {
      rows.push(cell(P.calendar, 'trends', 'Calendar', 'Enter opens Trends · Calendar',
        h('span', { class: 'hm-num' }, cash(total)), h('span', { class: 'hm-dim' }, active + ' active days · ' + cash(total / Math.max(1, active)) + ' a day')));
      rows.push(cell(P.calendar, 'day', best[0], 'Enter opens that day in the explorer',
        h('span', { class: 'hm-dim' }, 'busiest'), h('span', null, homeWeekday(best[0]) + ' ' + best[0]), h('span', { class: 'hm-num' }, cash(best[1]))));
    }
    return [total, rows];
  };
  const [calTotal, calendarRows] = P.calendar ? calRows() : [0, []];
  const harnessRows = () => {
    const names = [...new Set(W.map(w => w.source || META.source))];
    if (names.length <= 1) return [h('div', { class: 'hm-dim' }, 'Only ' + (names[0] || META.source) + ' in scope.')];
    const totals = [...groupBy(W, w => w.source || META.source)].map(([n, g]) => [n, g.reduce((a, w) => a + costOf(w), 0)])
      .filter(r => r[1] > 0).sort((a, b) => b[1] - a[1]);
    return split(P.harnesses, 'harness', totals, k => k, 'Enter opens Trends · Harnesses');
  };
  const tokenRows = () => {
    const ts = homeTokens(ALL_W, d.today_), hint = 'Enter opens Trends · Summary, with the token economics';
    const line = (name, f) => {
      const row = cell(P.tokens, 'trends', 'Summary', hint, h('span', { class: 'hm-label hm-dim' }, name),
        ...ts.map(t => h('span', { class: 'hm-num' }, f(t))));
      row.classList.add('hm-cols');
      return row;
    };
    return [h('div', { class: 'hm-plan hm-cols' }, h('span', { class: 'hm-label' }), ...ts.map(t => h('span', { class: 'hm-num hm-dim' }, t.label))),
      line('cache hit', t => homeShare(t.cacheRead, t.total)), line('cache write', t => homeShare(t.cacheWrite, t.total)),
      line('uncached', t => homeShare(t.uncached, t.total)), line('total input', t => hTok(t.total) || '0'), line('output', t => hTok(t.output) || '0')];
  };
  // A stat card (TUI: _averages_tile): the headline over a 30-day spend sparkline,
  // then the figures as label-over-value pairs.
  const averageRows = () => {
    const a = homeAverages(ALL_W, costOf, d.today_), hint = 'Enter opens Trends · Summary';
    if (!a.sessions) return [h('div', { class: 'hm-dim' }, 'No sessions in the last ' + a.days + ' days.')];
    const days = d.spark.slice(-a.days), peak = Math.max(0, ...days);
    const spark = h('div', { class: 'hm-avg-spark' }, days.map((v, i) => {
      const bar = h('i', { class: v > 0 ? null : 'idle', style: v > 0 ? 'height:' + Math.max(8, v / peak * 100) + '%' : null });
      bindTip(bar, homeWeekday(addDays(d.today_, i - days.length + 1)) + ' ' + addDays(d.today_, i - days.length + 1) + '\n' + cash(v));
      return bar;
    }));
    const mean = a.spend / a.sessions, typical = a.median || 0;
    const figures = [['sessions/day', (a.sessions / a.active).toFixed(1)],
      a.worked != null ? ['worked/day', hDur(a.worked / a.active)] : ['per day', cash(a.spend / a.days)],
      ['typical session', cash(typical)], ['mean session', cash(mean)]];
    const head = cell(P.averages, 'trends', 'Summary', hint,
      h('span', { class: 'hm-avg-big' }, cash(a.spend / a.active)),
      h('span', { class: 'hm-dim' }, 'per active day' + (a.active < a.days ? ' · ' + cash(a.spend / a.days) + ' per day' : '')));
    head.classList.add('hm-avg-head');
    // Two by two in a narrow tile, one row of four in a wide one (TUI: cols).
    const size = (shown.find(([k]) => k === 'averages') || [])[1];
    const wide = Z === 'averages' || size === 'full' || size === '2/3';
    const grid = cell(P.averages, 'trends', 'Summary', hint, h('div', { class: 'hm-avg-grid' + (wide ? ' wide' : '') },
      figures.map(([label, value]) => h('div', null, h('span', { class: 'hm-dim' }, label), h('b', null, value)))));
    return [head,
      h('div', { class: 'hm-avg-days' }, spark, h('span', { class: 'hm-dim' }, a.active + '/' + a.days + ' days')),
      grid,
      typical > 0 && mean >= 2 * typical ? h('div', { class: 'hm-dim hm-avg-note' }, 'mean is ' + Math.round(mean / typical) + '× typical: a few big sessions') : null];
  };
  // MONTH (TUI: _month_tile): this month Monday first, each past day a heat cell that
  // opens it, then the month's pace against last month.
  const monthRows = () => {
    const today = d.today_, month = today.slice(0, 7), n = daysInMonth(month);
    const lead = (new Date(month + '-01T12:00:00').getDay() + 6) % 7;
    const vals = Array.from({ length: n }, (_, i) => {
      const iso = month + '-' + String(i + 1).padStart(2, '0');
      return iso > today ? null : d.daily.get(iso) || 0;
    });
    const peak = Math.max(0, ...vals.filter(v => v != null));
    const wide = ['full', '2/3', '1/2'].includes((shown.find(([k]) => k === 'month') || [])[1]) || Z === 'month';
    const grid = h('div', { class: 'hm-month' + (wide ? ' wide' : '') },
      H_WEEKDAYS.map(w => h('span', { class: 'hd' }, w.slice(0, 2))),
      Array.from({ length: lead }, () => h('i', { class: 'pad' })),
      vals.map((v, i) => {
        const iso = month + '-' + String(i + 1).padStart(2, '0');
        if (v == null) return h('i', { class: 'future' }, h('b', null, String(i + 1)));
        const fill = v > 0 ? homeHeatFill(v, peak) : null;
        const el = h('i', { class: (v > 0 ? '' : 'idle') + (iso === today ? ' today' : ''),
          style: fill ? 'background:' + fill + ';color:' + inkOn(fill) : null },
          h('b', null, String(i + 1)), wide && v > 0 ? h('small', null, (d.est ? '~$' : '$') + homeCompact(v)) : null);
        bindTip(el, homeWeekday(iso) + ' ' + iso + '\n' + cash(v));
        el.onclick = e => { e.stopPropagation(); homeGo({ kind: 'day', key: iso }); };
        return el;
      }));
    const prev = MN[(+month.slice(5) + 10) % 12], last = d.lastMonth || 0, total = vals.reduce((a, v) => a + (v || 0), 0);
    const pace = d.pace != null
      ? 'pace ' + cash(d.pace) + ' · ' + prev + ' ' + cash(last) + (last > 0 ? ' ' + homeVersus(d.pace, last).replace(' usual', '') : '')
      : 'so far ' + cash(total) + ' · ' + prev + ' ' + cash(last);
    return [total, [grid, cell(P.month, 'trends', 'Monthly', 'Enter opens Trends · Monthly', h('span', null, pace))]];
  };
  const [monthTotal, monthBody] = P.month ? monthRows() : [0, []];
  const rhythmRows = () => {
    const grid = homeRhythm(ALL_W, costOf, d.today_);
    const cols = Array.from({ length: 24 }, (_, hr) => [hr % 6 ? '' : String(hr).padStart(2, '0'), grid.map(row => row[hr]), null]);
    const rows = [heatGrid(cols, (i, _k, v, hr) => H_WEEKDAYS[i] + ' ' + String(hr).padStart(2, '0') + 'h\n' + cash(v), w => h('span', null, w), true)];
    let best = [0, 0], total = 0;
    grid.forEach((row, dd) => row.forEach((v, hr) => { total += v; if (v > grid[best[0]][best[1]]) best = [dd, hr]; }));
    const hint = 'A session counts at the hour it started, its whole cost in that cell';
    rows.push(cell(P.rhythm, 'info', 'rhythm', hint, total > 0
      ? [h('span', { class: 'hm-dim' }, 'busiest'), h('span', null, H_WEEKDAYS[best[0]] + ' ' + String(best[1]).padStart(2, '0') + 'h'),
        h('span', { class: 'hm-num' }, cash(grid[best[0]][best[1]])), h('span', { class: 'hm-title hm-dim' }, 'of ' + cash(total))]
      : h('span', { class: 'hm-dim' }, 'No spend in these weeks.')));
    return rows;
  };
  const tiles = {
    now: () => tile(P.now, d.est ? 'NOW · ~ API-equivalent estimates' : 'NOW', ...nowRows),
    plans: () => tile(P.plans, 'PLANS', ...HOME_DATA.plans.flatMap(p => [
        cell(P.plans, 'note', 'plan:' + p.vendor, 'Enter explains where these meters come from',
          h('b', null, ((p.vendor && p.vendor !== p.name ? p.vendor + ' ' : '') + p.name)),
          h('span', { class: 'hm-dim' }, (p.observed ? 'read ' + p.observed : '') + (p.stale ? ' · may be out of date' : ''))),
        // A monthly quota (Copilot) has no 5-hour or weekly window: only its row.
        ...(p.month != null || p.month_reset ? [['month', p.month, false, p.month_reset]]
          : [['5h', p.short, false, p.short_reset], ['week', p.week, p.week_approx, p.week_reset]]).map(([label, pct, approx, reset]) =>
          h('div', { class: 'hm-plan' }, h('span', { class: 'hm-dim' }, label),
            pct == null ? h('span', { class: 'hm-dim' }, reset === 'reset' ? 'reset' : '—')
              : [homeMeter(pct / 100, p.stale ? 'stale' : pct >= 100 ? 'hot' : pct >= 80 ? 'warn' : ''),
                 h('span', { class: 'hm-num' }, (approx ? '~' : '') + Math.round(pct) + '%'),
                 h('span', { class: 'hm-dim' }, reset)])),
        p.month_detail ? h('div', { class: 'hm-plan' }, h('span', { class: 'hm-dim' }, p.month_detail)) : null,
        p.runs_out ? h('div', { class: 'hm-plan' }, h('span', { class: 'hm-alert' }, 'runs out ' + p.runs_out)) : null,
      ])),
    today: () => tile(P.today, 'TODAY', ...todayRows),
    days: () => tile(P.days, 'LAST 30 DAYS' + (peak > 0 ? ' · peak ' + cash(peak) : ''), ...chartRows),
    models: () => tile(P.models, 'MODELS · ' + rangeLabel(), ...split(P.models, 'model', d.models, k => k.split('/').pop(), 'Enter opens Trends · Models')),
    projects: () => tile(P.projects, 'PROJECTS · ' + rangeLabel(), ...split(P.projects, 'project', d.projects, k => (Z ? shortPath(k) : projName(k)), 'Enter opens Trends · Projects')),
    look: () => tile(P.look, 'WORTH A LOOK', ...look),
    machines: () => tile(P.machines, 'MACHINES', ...(HOME_DATA.machines.length
      ? HOME_DATA.machines.slice(0, all(4)).map(machine => {
        const row = cell(P.machines, machine.loaded ? 'machine' : 'machine-info', machine.name,
          machine.loaded ? 'Enter filters the explorer to this machine' : 'No history open for this machine',
          h('span', { class: 'hm-title', title: machine.name }, machine.name),
          h('span', { class: 'hm-dim' }, homeMachineStatus(machine, now)));
        row.classList.add('hm-machine');
        return row;
      }) : [h('div', { class: 'hm-dim' }, 'No machine history.')])),
    month: () => tile(P.month, 'MONTH · ' + MN[+d.today_.slice(5, 7) - 1] + ' ' + d.today_.slice(0, 4) + (monthTotal > 0 ? ' · ' + cash(monthTotal) : ''), ...monthBody),
    calendar: () => tile(P.calendar, 'CALENDAR · ' + H_FIXED.calendarWeeks + ' weeks' + (calTotal > 0 ? ' · ' + cash(calTotal) : ''), ...calendarRows),
    harnesses: () => tile(P.harnesses, 'HARNESSES · ' + rangeLabel(), ...harnessRows()),
    tokens: () => tile(P.tokens, 'TOKENS', ...(Object.keys(DATA.models || {}).length || !ALL_W.length ? tokenRows() : [h('div', { class: 'hm-dim' }, 'No token detail.')])),
    averages: () => tile(P.averages, 'AVERAGES · ' + H_FIXED.averageDays + ' days', ...averageRows()),
    rhythm: () => tile(P.rhythm, 'RHYTHM · ' + (H_FIXED.rhythmDays / 7) + ' weeks', ...rhythmRows()),
  };
  const panel = h('div', { class: 'hm-panel' + (Z ? ' hm-zoom' : '') },
    // The explorer's mode switch with Home first, as in its sidebar (TUI: the strip).
    h('div', { class: 'mode hm-tabs' }, h('button', { class: 'on' }, 'Home'),
      ...BROWSE_TABS.map(([mode, label]) => h('button', { onclick: () => { closeHome(); setBrowse(mode); } }, label))),
    h('div', { class: 'tr-head' }, h('h3', null, 'Home · ' + rangeLabel()),
      h('span', { class: 'tr-note' }, 'j/k move · h/l columns · 1-' + Math.min(9, shown.length) + ' / tab panels · + maximise · enter open',
        ...(HOME_DATA.layout ? [' · ', h('span', { class: homeLayoutSeen() ? '' : 'hm-pulse' }, 'e layout')] : []), ' · . explorer')),
    ...(Z ? homeRows([[Z, 'full']], tiles) : homeRows(shown, tiles)),
    h('div', { id: 'home-hint', class: 'hm-hint' }));
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
  // Rows are built for every panel; only the drawn ones (all, or the maximised) count.
  const drawn = cells.filter(c => c.el.isConnected);
  drawn.sort((a, b) => a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1);
  HOME.cells = drawn;
  paintHomeCursor();
}
function paintHomeCursor() {
  const cells = HOME.cells || [];
  HOME.index = Math.max(0, Math.min(HOME.index, cells.length - 1));
  cells.forEach((c, i) => c.el.classList.toggle('on', i === HOME.index));
  const active = cells[HOME.index] ? cells[HOME.index].el.closest('.hm-tile') : null;
  document.querySelectorAll('#home .hm-tile').forEach(t => t.classList.toggle('on', t === active));
  const cur = cells[HOME.index], hint = document.getElementById('home-hint');
  if (hint) hint.textContent = cur ? '› ' + cur.hint : '';
  if (cur) cur.el.scrollIntoView({ block: 'nearest' });
}
function homeHop(right) {
  const cells = HOME.cells || [], cur = cells[HOME.index];
  if (!cur) return;
  const box = cur.el.getBoundingClientRect();
  let best = null;
  cells.forEach((c, i) => {
    const r = c.el.getBoundingClientRect();
    if (right ? r.left > box.right - 4 : r.right < box.left + 4) {
      // Nearest line first, then the nearest column (TUI: _home_hop): four tiles in a
      // row share a top, and Left from the fourth must reach the third, not the first.
      const dist = Math.abs(r.top - box.top), across = Math.abs(r.left - box.left);
      if (best == null || dist < best[0] || (dist === best[0] && across < best[1])) best = [dist, across, i];
    }
  });
  if (best) { HOME.index = best[2]; paintHomeCursor(); }
}
function homeZoom(widget) {
  // Maximise a widget (null: the grid again), keeping the selected cell where it shows.
  const cur = (HOME.cells || [])[HOME.index], was = HOME.zoom;
  HOME.zoom = widget;
  renderHome();
  const cells = HOME.cells || [];
  // One session can be a NOW row, a TODAY lane and an alert: the same panel first.
  let i = cur ? cells.findIndex(c => c.kind === cur.kind && c.key === cur.key && c.panel === cur.panel) : -1;
  if (i < 0 && cur) i = cells.findIndex(c => c.kind === cur.kind && c.key === cur.key);
  if (i < 0) i = Math.max(0, cells.findIndex(c => c.panel === HOME.shown.indexOf(widget || was) + 1));
  HOME.index = i; paintHomeCursor();
}
// --- Home's e picker (served live only; TUI: home_widget_menu) --------------------
const H_MARKS = { full: 'full', '2/3': '⅔', '1/2': '½', '1/3': '⅓', '1/4': '¼' };
// Until the first e (here or in the terminal app), "e layout" pulses (TUI: the chip).
function homeLayoutSeen() {
  if (HOME_DATA.layout && HOME_DATA.layout.seen) return true;
  try { return localStorage.getItem('opentab-home-layout-seen') === '1'; } catch (e) { return false; }
}
function openHomePick() {
  try { localStorage.setItem('opentab-home-layout-seen', '1'); } catch (e) { /* file:// may deny storage */ }
  HOME.zoom = null;
  // The preview may clamp the cursor; cancelling puts it back (TUI: _home_index_before_menu).
  HOME.pick = { draft: HOME_DATA.layout.order.map(r => r.slice()), i: 0, error: '', saving: false, index: HOME.index };
  renderHome(); renderHomePick();
}
function closeHomePick(saved) {
  const p = HOME.pick;
  HOME.pick = null;
  if (p) HOME.index = saved ? 0 : p.index;
  renderHomePick(); renderHome();
}
function homePickDefaults() {
  const cat = HOME_DATA.layout.catalog;
  return Object.keys(cat).map(k => [k, cat[k].show, cat[k].size]);
}
function homePickEdit(act, index) {
  const p = HOME.pick, d = p.draft, pinned = HOME_DATA.layout.pinned;
  const i = index == null ? p.i : index, row = d[i];
  if (!row || p.saving) return;  // the draft is being saved: an edit now would be lost
  if (act === 'toggle') { if (row[0] !== pinned) row[1] = !row[1]; }
  else if (act === 'narrower' || act === 'wider') {
    const sizes = HOME_DATA.layout.catalog[row[0]].sizes, at = sizes.indexOf(row[2]);
    const next = sizes[at + (act === 'narrower' ? 1 : -1)];  // widest first, as in the TUI
    if (next) row[2] = next;
  } else if (act === 'up' || act === 'down') {
    const j = i + (act === 'down' ? 1 : -1);
    if (j >= 0 && j < d.length && row[0] !== pinned && d[j][0] !== pinned) { d[i] = d[j]; d[j] = row; p.i = j; }
  } else if (act === 'defaults') p.draft = homePickDefaults();
  p.error = '';
  renderHomePick(); renderHome();
}
function saveHomePick() {
  const p = HOME.pick;
  if (!p || p.saving) return;
  p.saving = true; renderHomePick();
  fetch('/api/home-layout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ order: p.draft }) })
    .then(r => r.json().then(body => ({ ok: r.ok, body })))
    .then(({ ok, body }) => {
      if (!ok || !body.ok) throw new Error(body.message || 'not saved');
      Object.assign(HOME_DATA.layout, { order: body.order });
      HOME_DATA.widgets = body.widgets;
      // The roster is read only while Machines shows (privacy and cost): a page that
      // never carried it reloads to fetch it (the server dropped its cached page).
      if (body.widgets.some(([k]) => k === 'machines') && !HOME_DATA.machines.length) { location.reload(); return; }
      closeHomePick(true);
      const hint = document.getElementById('home-hint');
      if (hint) hint.textContent = 'Saved: Home shows ' + body.widgets.length + ' of ' + body.order.length + ' panels, here and in the terminal app';
    })
    .catch(err => { if (HOME.pick) { HOME.pick.saving = false; HOME.pick.error = 'Not saved: ' + err.message; renderHomePick(); } });
}
function homePickKey(e) {
  const p = HOME.pick, n = p.draft.length;
  if (e.key === 'Escape') closeHomePick();
  else if (e.key === 'Enter') saveHomePick();
  else if (e.key === 'j' || e.key === 'ArrowDown') { p.i = (p.i + 1) % n; renderHomePick(); }
  else if (e.key === 'k' || e.key === 'ArrowUp') { p.i = (p.i - 1 + n) % n; renderHomePick(); }
  else if (e.key === 'g' || e.key === 'Home') { p.i = 0; renderHomePick(); }
  else if (e.key === 'G' || e.key === 'End') { p.i = n - 1; renderHomePick(); }
  else if (e.key === ' ') homePickEdit('toggle');
  else if (e.key === 'J') homePickEdit('down');
  else if (e.key === 'K') homePickEdit('up');
  else if (e.key === '<') homePickEdit('narrower');
  else if (e.key === '>') homePickEdit('wider');
  else if (e.key === 'd') homePickEdit('defaults');
}
function renderHomePick() {
  const host = document.getElementById('homepick');
  if (!HOME.pick) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const p = HOME.pick, cat = HOME_DATA.layout.catalog, pinned = HOME_DATA.layout.pinned;
  const rows = p.draft.map(([k, on, size], i) => {
    const sizes = cat[k].sizes, at = sizes.indexOf(size), fixed = k === pinned;
    const stop = fn => e => { e.stopPropagation(); fn(); };
    const off = cond => (cond ? '' : null);  // h() sets attributes: false must be absent
    const row = h('div', { class: 'hp-row' + (i === p.i ? ' on' : '') + (on ? '' : ' off'),
      onclick: () => { p.i = i; renderHomePick(); } },
      h('input', { type: 'checkbox', checked: off(on), disabled: off(fixed), tabindex: '-1', title: fixed ? 'Now always shows' : 'show or hide',
        // Blur so Space stays the picker's key and never toggles the box a second time.
        onclick: e => { e.stopPropagation(); e.target.blur(); p.i = i; homePickEdit('toggle', i); } }),
      h('span', { class: 'hp-label' }, cat[k].label),
      h('button', { disabled: off(at >= sizes.length - 1), title: 'narrower (<)', onclick: stop(() => { p.i = i; homePickEdit('narrower', i); }) }, '‹'),
      h('span', { class: 'hp-size' }, H_MARKS[size] || size),
      h('button', { disabled: off(at <= 0), title: 'wider (>)', onclick: stop(() => { p.i = i; homePickEdit('wider', i); }) }, '›'),
      h('button', { disabled: off(fixed || i <= 1), title: 'move up (K)', onclick: stop(() => { p.i = i; homePickEdit('up', i); }) }, '↑'),
      h('button', { disabled: off(fixed || i >= p.draft.length - 1), title: 'move down (J)', onclick: stop(() => { p.i = i; homePickEdit('down', i); }) }, '↓'));
    return row;
  });
  const panel = h('div', { class: 'tr-panel tp-panel' },
    h('div', { class: 'tr-head' }, h('h3', null, 'Home layout'),
      h('button', { class: 'tr-close', style: 'margin-left:auto', onclick: () => closeHomePick() }, 'esc ✕')),
    h('p', { class: 'tr-note' }, 'top to bottom · space show/hide · K/J move · </> size · d defaults · saved for the terminal app too'),
    h('div', { class: 'tp-list', style: 'max-height:none' }, rows),
    p.error ? h('p', { class: 'hp-err' }, p.error) : null,
    h('div', { class: 'tp-foot' },
      h('button', { class: 'hbtn primary', disabled: p.saving ? '' : null, onclick: saveHomePick }, p.saving ? 'saving…' : 'keep (enter)'),
      h('button', { class: 'hbtn', onclick: () => homePickEdit('defaults') }, 'defaults (d)'),
      h('button', { class: 'hbtn', onclick: () => closeHomePick() }, 'cancel (esc)')));
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
  const cur = host.querySelectorAll('.hp-row')[p.i];
  if (cur) cur.scrollIntoView({ block: 'nearest' });
}
function homeKey(e) {
  const cells = HOME.cells || [], cur = cells[HOME.index];
  if (HOME.focus === 'chart') {
    // Stepped into the chart (TUI: home_focus): h/l walk, Enter opens, Esc steps out;
    // any other key leaves the chart and does what it does on Home.
    const step = { h: -1, ArrowLeft: -1, l: 1, ArrowRight: 1 }[e.key];
    if (step) { HOME.day = Math.max(0, Math.min(29, HOME.day + step)); renderHome(); return true; }
    HOME.focus = '';
    if (e.key === 'Escape') { renderHome(); return true; }
    if (e.key === 'Enter') { if (cur) homeGo(cur); return true; }
  }
  if (e.key === '+') { if (HOME.zoom) homeZoom(null); else if (cur) homeZoom(HOME.shown[cur.panel - 1]); }
  else if (e.key === 'Escape' && HOME.zoom) homeZoom(null);
  else if (HOME.zoom && /^[1-9]$/.test(e.key)) { if (HOME.shown[+e.key - 1]) homeZoom(HOME.shown[+e.key - 1]); }
  else if (HOME.zoom && e.key === 'Tab') {
    const n = HOME.shown.length, pos = HOME.shown.indexOf(HOME.zoom);
    homeZoom(HOME.shown[(pos + (e.shiftKey ? -1 : 1) + n) % n]);
  }
  else if (e.key === '.') closeHome();  // Home is the top: Esc stays, Enter on today goes down
  else if (e.key === 'j' || e.key === 'ArrowDown') { HOME.index++; paintHomeCursor(); }
  else if (e.key === 'k' || e.key === 'ArrowUp') { HOME.index--; paintHomeCursor(); }
  else if (e.key === 'h' || e.key === 'ArrowLeft' || e.key === 'l' || e.key === 'ArrowRight') {
    homeHop(e.key === 'l' || e.key === 'ArrowRight');  // the chart walks only once stepped in
  } else if (/^[1-9]$/.test(e.key)) {
    const i = cells.findIndex(c => c.panel === +e.key);
    if (i >= 0) { HOME.index = i; paintHomeCursor(); }
  } else if (e.key === 'Tab') {
    const panels = [...new Set(cells.map(c => c.panel))].sort((a, b) => a - b);  // 10 after 9
    if (panels.length && cur) {
      const pos = panels.indexOf(cur.panel), next = panels[(pos + (e.shiftKey ? -1 : 1) + panels.length) % panels.length];
      HOME.index = cells.findIndex(c => c.panel === next); paintHomeCursor();
    }
  } else if (e.key === 'Enter') {
    if (cur && cur.kind === 'chartday') { HOME.focus = 'chart'; renderHome(); }  // step in
    else if (cur) homeGo(cur);
  }
  else if (e.key === 'e') {
    if (HOME_DATA.layout) openHomePick();
    else { const host = document.getElementById('home-hint'); if (host) host.textContent = META.serve
      ? 'Layout editing is off here (demo or --no-state)' : 'This saved report shows the layout chosen with e in the terminal app'; }
  }
  else if (e.key === 'T') openTrends();
  else if (e.key === 'P') openPrices();
  else if (e.key === 'C') openTheme();
  else if (e.key === 'R') openRange();
  else if (e.key === '$' && !META.demo) { MODE = MODE === 'api' ? 'real' : 'api'; render(false); }
  else if (e.key === 't' || e.key === 'p' || e.key === 'u' || e.key === 'm') { closeHome(); return false; }
  else if (e.key === 'W') return false;  // What's New works from Home too
  else return true;
  return true;
}

function priceHeatColor(v, rng) {
  if (!rng || v <= 0) return null;
  const [lo, hi] = rng;
  if (v <= lo) return TH.priceHeat[0];
  const frac = (Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo));
  return TH.priceHeat[Math.max(0, Math.min(4, Math.round(frac * 4)))];
}
function priceRanges(rows) {
  const cols = [rows.map(r => r.eff).filter(v => v > 0), [], [], [], []];
  rows.forEach(r => r.price.forEach((v, i) => { if (v > 0) cols[i + 1].push(v); }));
  return cols.map(vals => { if (!vals.length) return null; const lo = Math.min(...vals), hi = Math.max(...vals); return hi > lo ? [lo, hi] : null; });
}
// Pin identity mirrors pricing.canonical_model but remains route-scoped.
const canonId = m => m.toLowerCase().replace(/-(\d{8}|\d{4}-\d{2}-\d{2})$/, '')
  .replace(/-(minimal|low|medium|high|xhigh)$/, '').replace(/(\d)\.(?=\d)/g, '$1-');
let PIN_SET = null;
function pins() {
  if (!PIN_SET) {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem('opentab-pins') || 'null'); } catch (e) { /* file:// may deny storage */ }
    PIN_SET = new Set(Array.isArray(saved) ? saved : (DATA.prices.pinned || []));
  }
  return PIN_SET;
}
const pinKeys = r => (r.routes.length ? r.routes : ['']).map(rt => rt ? rt + '/' + canonId(r.model) : canonId(r.model));
function togglePin(r) {
  const p = pins(), ks = pinKeys(r);
  if (ks.every(k => p.has(k))) ks.forEach(k => p.delete(k)); else ks.forEach(k => p.add(k));
  try { localStorage.setItem('opentab-pins', JSON.stringify([...p])); } catch (e) { /* file:// may deny storage */ }
}
function catalogRows() {
  if (!DATA.prices.catalogRows) {
    const mix = DATA.prices.mix || [1, 0, 0, 0];
    DATA.prices.catalogRows = (DATA.prices.catalog || []).map(c => {
      const [ir, orr, cr, cw] = c.p;
      const approx = cr <= 0 && ir > 0;
      const eff = mix[0] * ir + mix[1] * orr + mix[2] * (approx ? ir : cr) + mix[3] * cw;
      const card = {};
      if (c.t) card.tiers = c.t;
      if (c.rr != null) card.reasoning = c.rr;
      if (c.y) card.type = c.y;
      if (c.c) card.context = c.c;
      return { model: c.m, familyLabel: '', routes: [c.r], spend: 0, share: c.u || 0, price: c.p, eff, approx, status: c.s || '', card };
    });
  }
  return DATA.prices.catalogRows;
}
const priceRows = () => PRICES.view === 'provider' ? DATA.prices.byRoute
  : PRICES.view === 'all' ? catalogRows() : DATA.prices.byModel;
function priceIntro() {
  const m = DATA.prices.mix;
  if (!m) return null;
  const p = f => Math.round(f * 100) + '%';
  return h('div', { class: 'pr-intro' },
    'eff $/M prices each model’s list rates at your token mix: ',
    h('b', null, p(m[0]) + ' input'), ' · ' + p(m[1]) + ' output · ' + p(m[2]) + ' cacheR · ' + p(m[3]) + ' cacheW',
    DATA.prices.mixTokens ? ' (' + hTok(DATA.prices.mixTokens) + ' tokens).' : '.',
    ' models.dev snapshot: ' + ((DATA.meta.priceSource || {}).fetched_at || 'unavailable') + '. Copilot estimates use its route list prices.',
    ' ↑ marks rates that rise above a context size; click a row for its model card.');
}
// Mirrors views/prices.context_label: three significant digits, k below a million.
const ctxLabel = n => n >= 1e6 ? +(n / 1e6).toPrecision(3) + 'M' : +(n / 1e3).toPrecision(3) + 'k';
const tierTag = r => ((r.card || {}).tiers || []).length ? '↑' + ctxLabel(r.card.tiers[0][0]) : '';
function ratesText(rates, rr) {
  const [ir, orr, crr, cwr] = rates;
  let t = 'in ' + ir.toFixed(2) + ' · out ' + orr.toFixed(2) + ' · cacheR ' + (crr <= 0 && ir > 0 ? '—' : crr.toFixed(2))
    + ' · cacheW ' + cwr.toFixed(2);
  if (rr != null && rr !== orr) t += ' · reasoning ' + rr.toFixed(2);
  return t;
}
// The TUI drill-in's model card (views/prices.card_lines), as label/value rows.
function priceCardRows(r) {
  const card = r.card || {}, rows = [['List rates', ratesText(r.price, card.reasoning) + '  $/M']];
  const tiers = card.tiers || [];
  tiers.forEach(([size, rates, rr]) => rows.push(['Above ' + ctxLabel(size), ratesText(rates, rr)]));
  if (tiers.length) rows.push(['', 'a request over the threshold bills whole at the higher rates']);
  else if (Object.keys(card).length) rows.push(['Long context', 'no surcharge: the same rates at any request size']);
  if (tiers.length && r.tierShare) {
    const [tiered, total, unknown] = r.tierShare;
    let t = 'request sizes unknown, so all of it is priced at base rates (~)';
    if (unknown < total) {
      t = Math.round(100 * tiered / total) + '% of your list cost ran at long-context rates';
      if (unknown > 0) t += ' · ' + Math.round(100 * unknown / total) + '% lacks request size, priced at base (~)';
    }
    rows.push(['Your use', t]);
  }
  const facts = [];
  if (card.released) facts.push('released ' + card.released);
  if (card.knowledge) facts.push('knowledge ' + card.knowledge.slice(0, 7));
  const win = card.context || r.context;
  if (win) facts.push(ctxLabel(win) + ' context');
  if (card.maxOutput) facts.push(ctxLabel(card.maxOutput) + ' max output');
  if (card.open) facts.push('open weights');
  if (card.type) facts.push(card.type + ' model');
  if (facts.length) rows.push(['Model', facts.join(' · ')]);
  if (r.cheapest && r.cheapest[3] > 0) {
    const [route, eff, approx, own] = r.cheapest;
    if (!r.routes.includes(route) && eff < own * 0.95) {
      rows.push(['Cheapest route', route + ' ' + (approx ? '~' : '') + eff.toFixed(2) + ' eff $/M, '
        + Math.round(100 * (1 - eff / own)) + '% below this row at your mix']);
    }
  }
  return rows;
}
function renderPrices() {
  const host = document.getElementById('prices');
  if (!PRICES.open) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  let rows = priceRows().slice();
  if (PRICES.q) rows = rows.filter(r => modelMatches(PRICES.q, r.model, r.routes, r.familyLabel));
  const ASC = new Set(['model', 'eff']);
  const key = PRICES.sort;
  const val = { model: r => r.model.toLowerCase(), eff: r => r.eff, use: r => r.share,
    input: r => r.price[0], output: r => r.price[1], cache_read: r => r.price[2], cache_write: r => r.price[3],
    window: r => (r.card || {}).context || 0 }[key];
  const flip = PRICES.desc ? -1 : 1;
  if (PRICES.view === 'flat' || PRICES.view === 'all') {
    rows.sort((a, b) => { const x = val(a), y = val(b); return (x < y ? -1 : x > y ? 1 : 0) * flip; });
  } else {
    const gkey = r => PRICES.view === 'family' ? (r.familyLabel || 'Other') : (r.routes[0] || '(direct)');
    const spend = new Map();
    rows.forEach(r => spend.set(gkey(r), (spend.get(gkey(r)) || 0) + r.spend));
    rows.sort((a, b) => {
      const ga = gkey(a), gb = gkey(b);
      if (ga !== gb) { const sa = spend.get(ga), sb = spend.get(gb); if (sa !== sb) return sb - sa; return ga < gb ? -1 : 1; }
      const x = val(a), y = val(b); return (x < y ? -1 : x > y ? 1 : 0) * flip;
    });
  }
  const ranges = priceRanges(rows);
  const usePeak = Math.max(...rows.map(r => r.share), 0);
  const COLS = [['model', 'Model', 'l'], ['eff', 'eff $/M'], ['use', 'use'], ['input', 'in/M'], ['output', 'out/M'], ['cache_read', 'cacheR'], ['cache_write', 'cacheW'], ['window', 'ctx']];
  const th = COLS.map(([k, label, cls]) => h('th', {
    class: (cls === 'l' ? 'l' : '') + (key === k ? ' sorted' : ''),
    onclick: () => { PRICES.desc = key === k ? !PRICES.desc : !ASC.has(k); PRICES.sort = k; renderPrices(); },
  }, label, key === k ? (PRICES.desc ? ' ▾' : ' ▴') : ''));
  const heatTd = (v, rng, text) => { const c = priceHeatColor(v, rng); return h('td', { style: c ? 'color:' + c + ';font-weight:600' : null }, text); };
  const body = [];
  let lastGrp = null;
  // Cap the catalog DOM explicitly; pinned rows remain visible above the cut.
  const isPinned = r => pinKeys(r).some(k => pins().has(k));
  rows = rows.filter(isPinned).concat(rows.filter(r => !isPinned(r)));
  const CAP = 500;
  const cut = Math.max(0, rows.length - CAP);
  const shown = cut ? rows.slice(0, CAP) : rows;
  shown.forEach(r => {
    const pinnedRow = isPinned(r);
    if (pinnedRow) {
      if (lastGrp !== '★') { lastGrp = '★'; body.push(h('tr', { class: 'grp' }, h('td', { colspan: 8 }, '▸ ★ pinned'))); }
    } else if (PRICES.view === 'family' || PRICES.view === 'provider') {
      const g = PRICES.view === 'family' ? (r.familyLabel || 'Other') : (r.routes[0] || '(direct)');
      if (g !== lastGrp) { lastGrp = g; body.push(h('tr', { class: 'grp' }, h('td', { colspan: 8 }, '▸ ' + g))); }
    }
    const [ir, orr, crr, cwr] = r.price;
    const crCell = crr <= 0 && ir > 0 ? h('td', { class: 'mut' }, '—') : heatTd(crr, ranges[3], crr.toFixed(2));
    let tag = PRICES.view === 'provider' ? r.familyLabel : (r.routes.length ? r.routes.join(' ') : '');
    if (PRICES.view === 'all' && r.status) tag = tag ? tag + ' · ' + r.status : r.status;
    if (PRICES.view === 'all' && (r.card || {}).type) tag = tag ? tag + ' · ' + r.card.type : r.card.type;
    if (tierTag(r)) tag = tag ? tag + ' · ' + tierTag(r) : tierTag(r);
    const rowKey = PRICES.view + ':' + r.routes.join(',') + ':' + r.model;
    const open = PRICES.expanded === rowKey;
    body.push(h('tr', { class: 'pr-row' + (open ? ' open' : ''), title: 'model card',
      onclick: () => { PRICES.expanded = open ? null : rowKey; renderPrices(); } },
      h('td', { class: 'l' },
        h('span', { class: 'pin' + (pinnedRow ? ' on' : ''), title: pinnedRow ? 'unpin' : 'pin',
          onclick: ev => { ev.stopPropagation(); togglePin(r); renderPrices(); } }, pinnedRow ? '★' : '☆'),
        modelCell(r.model), tag ? h('span', { class: 'tag' }, tag) : null),
      heatTd(r.eff, ranges[0], (r.approx ? '~' : '') + '$' + r.eff.toFixed(2)),
      h('td', null, r.share > 0 ? h('span', { class: 'pr-use' }, pct(r.share, 1),
        h('span', { class: 'hb' }, h('i', { style: '--w:' + (usePeak > 0 ? Math.round(100 * r.share / usePeak) : 0) + '%' }))) : null),
      heatTd(ir, ranges[1], ir.toFixed(2)),
      heatTd(orr, ranges[2], orr.toFixed(2)),
      crCell,
      heatTd(cwr, ranges[4], cwr.toFixed(2)),
      // The largest window the card offers (TUI: prices.window_cell); a harness may run less.
      (r.card || {}).context ? h('td', null, ctxLabel(r.card.context)) : h('td', { class: 'mut' }, '—')));
    if (open) body.push(h('tr', { class: 'pr-card' }, h('td', { colspan: 8 },
      h('dl', null, priceCardRows(r).flatMap(([k, v]) => [h('dt', null, k), h('dd', null, v)])))));
  });
  if (cut) body.push(h('tr', { class: 'grp' }, h('td', { colspan: 8, class: 'mut' }, '… ' + cut.toLocaleString() + ' more — filter or sort to narrow')));
  const panel = h('div', { class: 'tr-panel' },
    h('div', { class: 'tr-head' },
      h('h3', null, 'Model prices'),
      h('div', { class: 'pr-views' }, PRICE_VIEWS.map(([v, label]) => h('button', { class: v === PRICES.view ? 'on' : null,
        onclick: () => { PRICES.view = v; renderPrices(); } }, label))),
      h('input', { id: 'pr-filter', type: 'search', placeholder: 'f filter…', value: PRICES.q,
        oninput: e => { PRICES.q = e.target.value; renderPrices(); const el = document.getElementById('pr-filter');
          if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } } }),
      h('button', { class: 'tr-close', onclick: closePrices }, 'esc ✕')),
    priceIntro(),
    rows.length ? h('div', { class: 'scroll' }, h('table', { class: 'prices' }, h('thead', null, h('tr', null, th)), h('tbody', null, body)))
      : h('div', { class: 'hint' }, PRICES.q ? 'No models match the filter.'
        : 'No priced models on record (local-only usage, or no models.dev rates). ' + (META.demo ? '' : 'Run opentab --refresh-models to price open models.')),
    h('div', { class: 'tr-nav', style: 'margin-top:12px' }, h('span', { class: 'tr-note' }, 'cheapest-for-your-mix first · click a header to sort · p cycles view · f filters · esc close')));
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
}
function openPrices() { PRICES.open = true; renderPrices(); }
function closePrices() { PRICES.open = false; renderPrices(); }

function renderRange() {
  const host = document.getElementById('rangepick');
  if (!RANGE.pick) { host.hidden = true; host.textContent = ''; return; }
  host.hidden = false; host.textContent = '';
  const presets = [
    ['All time', { kind: 'all', label: 'all time' }], ['Last 7 days', { kind: 'days', n: 7 }],
    ['Last 30 days', { kind: 'days', n: 30 }], ['Last 90 days', { kind: 'days', n: 90 }],
    ['Last 6 months', { kind: 'months', n: 6 }], ['Last 12 months', { kind: 'months', n: 12 }],
    ['This year', { kind: 'ytd' }],
  ];
  const same = d => d.kind === RANGE.kind && d.n === RANGE.n;
  const since = h('input', { type: 'date', id: 'rp-since', value: RANGE.kind === 'since' ? (RANGE.since || '') : '' });
  const until = h('input', { type: 'date', id: 'rp-until', value: RANGE.kind === 'since' ? (RANGE.until || '') : '' });
  const panel = h('div', { class: 'tr-panel rp-panel' },
    h('div', { class: 'tr-head' }, h('h3', null, 'Range'), h('button', { class: 'tr-close', style: 'margin-left:auto', onclick: closeRange }, 'esc ✕')),
    h('div', { class: 'rp-grid' }, presets.map(([label, desc]) =>
      h('button', { class: same(desc) ? 'on' : null, onclick: () => applyRange(desc) }, label))),
    h('div', { class: 'rp-custom' }, 'from', since, 'to', until,
      h('button', { onclick: () => { const s = since.value, u = until.value; if (s || u) applyRange({ kind: 'since', since: s, until: u }); } }, 'apply')));
  panel.addEventListener('click', e => e.stopPropagation());
  host.appendChild(panel);
}
function openRange() { RANGE.pick = true; renderRange(); }
function closeRange() { RANGE.pick = false; renderRange(); }

function focusOrder() {
  if (BROWSE === 'projects') return ['projects'];
  if (BROWSE === 'harnesses') return ['harnesses'];
  if (BROWSE === 'machines') return ['machines'];
  return distinctYears(W).length > 1 ? ['years', 'months', 'days'] : ['months', 'days'];
}
function sidebarList(sc) {
  if (BROWSE === 'harnesses') {
    const rows = sourceRows(W).sort((a, b) => b.cost - a.cost || a.source.localeCompare(b.source));
    return { rows: [{ go: () => go('h', '') }, ...rows.map(r => ({ go: () => go('h', r.source) }))],
      index: sc.kind === 'h' ? 1 + rows.findIndex(r => r.source === sc.source) : 0 };
  }
  if (BROWSE === 'machines') {
    const rows = machineRows(W).sort((a, b) =>
      ((MMETA[b.machine] || {}).live ? 1 : 0) - ((MMETA[a.machine] || {}).live ? 1 : 0) || b.cost - a.cost);
    return { rows: [{ go: () => go('', '') }, ...rows.map(r => ({ go: () => go('M', r.machine) }))],
      index: sc.kind === 'M' ? 1 + rows.findIndex(r => r.machine === sc.machine) : 0 };
  }
  if (BROWSE === 'projects') {
    const rows = projectRows(W).sort((a, b) => b.cost - a.cost);
    return { rows: [{ go: () => go('', '') }, ...rows.map(r => ({ go: () => go('p', r.project) }))],
      index: sc.kind === 'p' ? 1 + rows.findIndex(r => r.project === sc.project) : 0 };
  }
  if (FOCUS === 'years' && distinctYears(W).length > 1) {
    const years = distinctYears(W);
    const selYear = scopeYear(sc);
    return { rows: [{ go: () => go('', '') }, ...years.map(y => ({ go: () => go('y', y) }))],
      index: selYear ? 1 + years.indexOf(selYear) : 0 };
  }
  if (FOCUS === 'days') {
    const month = sc.month || (monthRows(W).length ? monthRows(W)[monthRows(W).length - 1].month : null);
    if (!month) return null;
    const days = dayRows(W.filter(w => w.date.startsWith(month))).sort((a, b) => b.day < a.day ? -1 : 1);
    return { rows: days.map(r => ({ go: () => go('d', r.day) })),
      index: days.findIndex(r => r.day === sc.day) };
  }
  const selYear = scopeYear(sc);
  const src = selYear ? W.filter(w => w.date.startsWith(selYear)) : W;
  const months = monthRows(src).slice().reverse();
  const hasAll = distinctYears(W).length <= 1;
  const monthGo = months.map(r => ({ go: () => go('m', r.month) }));
  const rows = hasAll ? [{ go: () => go('', '') }, ...monthGo] : monthGo;
  const mi = months.findIndex(r => r.month === sc.month);
  const index = sc.kind === 'm' || sc.kind === 'd' || sc.kind === 's'
    ? (hasAll ? 1 : 0) + Math.max(0, mi) : (hasAll ? 0 : -1);
  return { rows, index };
}
document.addEventListener('keydown', e => {
  if (typeof WORK_PICK !== 'undefined' && WORK_PICK) {
    if (e.key === 'Tab') {
      const controls=[...document.querySelectorAll('#workpick input:not([disabled]), #workpick textarea:not([disabled]), #workpick select:not([disabled]), #workpick button:not([disabled])')];
      if(controls.length)controls[(controls.indexOf(document.activeElement)+(e.shiftKey?-1:1)+controls.length)%controls.length].focus();
      e.preventDefault();
    } else if(e.key==='Escape'){closeWorkPick();e.preventDefault();}
    return;
  }
  if (typeof TAGPICK !== 'undefined' && TAGPICK && e.key === 'Tab') {
    const controls = [...document.querySelectorAll('#tagpick input:not([disabled]), #tagpick button:not([disabled]), #tagpick select:not([disabled])')];
    if (controls.length) {
      const current = controls.indexOf(document.activeElement);
      controls[(current + (e.shiftKey ? -1 : 1) + controls.length) % controls.length].focus();
    }
    e.preventDefault(); return;
  }
  if (e.target && e.target.matches &&
      e.target.matches('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) {
    if (e.key === 'Escape' && TAGPICK) closeTagPick();
    else if (e.key === 'Escape' && RANGE.pick) { closeRange(); e.preventDefault(); }
    else if (e.key === 'Escape') e.target.blur();
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  // Keyboard dispatch must follow visual overlay stacking order.
  if (STARTUP_WARNINGS.length) {
    if (e.key === 'Enter' || e.key === 'Escape') closeStartupWarning();
    e.preventDefault(); return;
  }
  if (WHATS_NEW_OPEN) {
    const body = document.querySelector('#whats-new .wn-scroll');
    const controls = Array.from(document.querySelectorAll('#whats-new button:not([disabled]), #whats-new a[href]'));
    if ((e.key === 'Enter' || e.key === ' ') && controls.includes(e.target)) return;
    if (e.key === 'Tab' && controls.length) {
      const current = controls.indexOf(document.activeElement);
      const step = e.shiftKey ? -1 : 1;
      controls[(current + step + controls.length) % controls.length].focus();
    }
    else if (e.key === 'Escape' || e.key === 'q' || e.key === 'W') closeWhatsNew();
    else if (e.key === 'h' || e.key === 'ArrowLeft') stepWhatsNew(-1, 'newer');
    else if (e.key === 'l' || e.key === 'ArrowRight') stepWhatsNew(1, 'older');
    else if (body && (e.key === 'j' || e.key === 'ArrowDown')) body.scrollBy(0, 56);
    else if (body && (e.key === 'k' || e.key === 'ArrowUp')) body.scrollBy(0, -56);
    else if (body && e.key === 'PageDown') body.scrollBy(0, body.clientHeight * .75);
    else if (body && e.key === 'PageUp') body.scrollBy(0, -body.clientHeight * .75);
    else if (body && (e.key === 'g' || e.key === 'Home')) body.scrollTo(0, 0);
    else if (body && (e.key === 'G' || e.key === 'End')) body.scrollTo(0, body.scrollHeight);
    e.preventDefault(); return;
  }
  if (TAGPICK) {
    // Native controls keep Tab/Enter/Space; nothing reaches the page underneath.
    if (e.key === 'Escape') { closeTagPick(); e.preventDefault(); }
    return;
  }
  if (THEMEPICK) { if (e.key === 'Escape' || e.key === 'C') closeTheme(); e.preventDefault(); return; }
  if (WHATIF.open) {
    const rows = whatifShown();
    if (e.key === 'Escape' || e.key === 'q') closeWhatif();
    else if (e.key === 'j' || e.key === 'ArrowDown' || e.key === 'w') stepWhatif(1);
    else if (e.key === 'k' || e.key === 'ArrowUp') stepWhatif(-1);
    else if (e.key === 'Tab' || e.key === 'h' || e.key === 'l' ||
             e.key === 'ArrowLeft' || e.key === 'ArrowRight') whatifFlip();
    else if (e.key === 'Enter') { if (rows.length) armWhatif(rows[WHATIF.i % rows.length].model); }
    else if (e.key === 'f' || e.key === '/') { const el = document.getElementById('wi-filter'); if (el) el.focus(); }
    else if (e.key === 'C') openTheme();
    e.preventDefault(); return;
  }
  if (PRICES.open) {
    if (e.key === 'Escape' || e.key === 'P') closePrices();
    else if (e.key === 'p') { const i = PRICE_VIEWS.findIndex(v => v[0] === PRICES.view); PRICES.view = PRICE_VIEWS[(i + 1) % PRICE_VIEWS.length][0]; renderPrices(); }
    else if (e.key === 'f' || e.key === '/') { const el = document.getElementById('pr-filter'); if (el) el.focus(); }
    else if (e.key === 'C') openTheme();
    else if (e.key === '$' && !META.demo) { MODE = MODE === 'api' ? 'real' : 'api'; render(false); }
    e.preventDefault(); return;
  }
  if (TRENDS.open) {
    // Escape leaves an inner trend drill before closing the overlay.
    if (e.key === 'Escape') { if (TRENDS.drill) { TRENDS.drill = null; TRENDS.drillTab = null; renderTrends(); } else closeTrends(); e.preventDefault(); }
    else if (e.key === 'T') { closeTrends(); e.preventDefault(); }
    else if (e.key === 'h' || e.key === 'ArrowLeft' || e.key === 'l' || e.key === 'ArrowRight') {
      if (TRENDS.drill && TRENDS.drill.kind === 'model') {
        TRENDS.drillTab = TRENDS.drillTab === 'Sessions' ? 'Economics' : 'Sessions';
        renderTrends(); e.preventDefault(); return;
      }
      const i = TREND_TABS.indexOf(TRENDS.tab), step = (e.key === 'h' || e.key === 'ArrowLeft') ? -1 : 1;
      TRENDS.tab = TREND_TABS[(i + step + TREND_TABS.length) % TREND_TABS.length]; TRENDS.drill = null; renderTrends(); e.preventDefault();
    } else if (e.key === 'j' || e.key === 'ArrowDown' || e.key === 'k' || e.key === 'ArrowUp') {
      const unit = { Daily: 'month', Weekly: 'week', Calendar: 'year' }[TRENDS.tab];
      if (unit) { stepTrend(unit, (e.key === 'j' || e.key === 'ArrowDown') ? 1 : -1); e.preventDefault(); }
    } else if (e.key === '$' && !META.demo) { MODE = MODE === 'api' ? 'real' : 'api'; render(false); e.preventDefault(); }
    else if (e.key === '#') { setChartMetric(byTokens() ? 'cost' : 'tokens'); e.preventDefault(); }
    else if (e.key === 'P') { openPrices(); e.preventDefault(); }
    else if (e.key === 'C') { openTheme(); e.preventDefault(); }
    return;
  }
  if (RANGE.pick) { if (e.key === 'Escape') closeRange(); e.preventDefault(); return; }
  if (HOME.pick) { homePickKey(e); e.preventDefault(); return; }
  if (HOME.open && homeKey(e) !== false) { e.preventDefault(); return; }
  if (TRACE && ['j', 'k', 'ArrowDown', 'ArrowUp'].includes(e.key)) {
    window.scrollBy(0, e.key === 'j' || e.key === 'ArrowDown' ? 56 : -56);
    e.preventDefault(); return;
  }
  if (TRACE && (e.key === 'Escape' || e.key === '[' || e.key === ']')) {
    if (e.key === 'Escape') closeTrace(); else stepTraceCall(e.key === '[' ? -1 : 1);
    e.preventDefault(); return;
  }
  if (e.key === 'W') { openWhatsNew(document.activeElement); e.preventDefault(); return; }
  if (e.key === '.') { openHome(); e.preventDefault(); return; }
  const sc = curScope();
  const tabs = tabsFor(sc);
  if (e.key === 'T') {
    openTrends();
  } else if (e.key === 'P') {
    openPrices();
  } else if (e.key === 'C') {
    openTheme();
  } else if (e.key === 'R') {
    openRange();
  } else if (e.key === 'a') {
    applyRange({ kind: 'all', label: 'all time' });
  } else if (/^[1-9]$/.test(e.key)) {
    const order = focusOrder(), index = Number(e.key) - 1;
    if (index < order.length) { FOCUS = order[index]; render(false); e.preventDefault(); }
  } else if (e.key === 'j' || e.key === 'ArrowDown' || e.key === 'k' || e.key === 'ArrowUp') {
    const list = sidebarList(sc);
    if (!list || !list.rows.length) return;
    const step = (e.key === 'j' || e.key === 'ArrowDown') ? 1 : -1;
    const next = Math.max(0, Math.min(list.rows.length - 1, list.index + step));
    if (next !== list.index) list.rows[next].go();
    e.preventDefault();
  } else if (e.key === 'Tab') {
    if (sc.kind === 's' && (TAB === 'Subagents' || TAB === 'Tools'
        || (TAB === 'Turns' && TURN_DRILL != null))) return; // Native focus reaches drill rows, token disclosures and Back.
    const order = focusOrder();
    const cur = order.indexOf(FOCUS);
    FOCUS = order[((cur < 0 ? 0 : cur) + (e.shiftKey ? -1 : 1) + order.length) % order.length];
    render(false);
    e.preventDefault();
  } else if (e.key === 'h' || e.key === 'ArrowLeft' || e.key === 'l' || e.key === 'ArrowRight') {
    const i = tabs.indexOf(TAB);
    const step = (e.key === 'h' || e.key === 'ArrowLeft') ? -1 : 1;
    abandonToolNavigation(); TAB = tabs[(i + step + tabs.length) % tabs.length];
    render(false);
  } else if (e.key === 'Escape') {
    if (NODE_DRILL != null && TAB === 'Subagents') { closeExecution(); e.preventDefault(); return; }
    if (typeof TOOL_TURN !== 'undefined' && TOOL_TURN != null && TAB === 'Turns') { closeToolTurn(); e.preventDefault(); return; }
    if (typeof TOOL_DRILL !== 'undefined' && TOOL_DRILL != null && TAB === 'Tools') { closeToolDrill(); e.preventDefault(); return; }
    // Escape leaves a visible prompt drill before popping the route scope.
    if (TURN_DRILL != null && TAB === 'Turns') { TURN_DRILL = null; render(false); e.preventDefault(); return; }
    if (MSUB) { clearMsub(); e.preventDefault(); return; }
    // Esc out of what a Home cell opened returns to Home, once its drills are closed.
    if (HOME.retHash && location.hash === HOME.retHash) { openHome(); e.preventDefault(); return; }
    const multiYear = distinctYears(W).length > 1;
    // A session opened out of a drill steps back INTO it, not to the session's day.
    if (sc.kind === 's' && RETURN && location.hash === RETURN.to) location.hash = RETURN.from;
    else if (sc.kind === 's') sc.day ? go('d', sc.day) : go('', '');
    else if (sc.kind === 'd') go('m', sc.month);
    else if (sc.kind === 'm') multiYear ? go('y', sc.year) : go('', '');
    else if (sc.kind === 'h') go('h', '');
    else if (sc.kind === 'H') go('', '');
    else if (sc.kind === 'y' || sc.kind === 'p' || sc.kind === 'M') go('', '');
    else if (!sc.kind || sc.kind === 'all') openHome();  // the top level: one step up is Home
  } else if (e.key === '$' && !META.demo) {
    setCostMode(MODE === 'api' ? 'real' : 'api');
  } else if (e.key === '#') {
    setChartMetric(byTokens() ? 'cost' : 'tokens');
  } else if (e.key === 'w') {
    // Demo scaling hides absolute values but preserves the comparison ratio.
    toggleWhatif();
  } else if (e.key === 'p' && BROWSE !== 'projects') {
    setBrowse('projects');
  } else if (e.key === 't' && BROWSE !== 'time') {
    setBrowse('time');
  } else if (e.key === 'u' && BROWSE !== 'harnesses') {
    setBrowse('harnesses');
  } else if (e.key === 'm' && BROWSE !== 'machines') {
    setBrowse('machines');
  }
});

function render(scrollTop = true) {
  const sc = curScope();
  if (BROWSE === 'work' && workOn()) { }
  else if (BROWSE === 'tags' && tagsOn()) { }
  else if (sc.kind === 'p') BROWSE = 'projects';
  else if (sc.kind === 'h' || sc.kind === 'H') BROWSE = 'harnesses';
  else if (sc.kind === 'M') BROWSE = 'machines';
  else if (sc.kind === 'y' || sc.kind === 'm' || sc.kind === 'd') BROWSE = 'time';
  else if (sc.kind === 'all' && BROWSE === 'harnesses') BROWSE = 'time';
  // Revalidate transient focus after mode or dataset changes.
  const order = focusOrder();
  if (!order.includes(FOCUS)) FOCUS = order[0];
  ensureExtras(sc);
  const tabs = tabsFor(sc);
  if (!tabs.includes(TAB)) TAB = tabs[0];
  const ws = scopeWorkflows(sc);
  chrome();
  renderSidebar(sc);
  renderTabs(sc, tabs);
  renderCrumbs(sc);
  if (BROWSE === 'work' && workOn() && sc.kind !== 's') renderWorkBrowse(sc);
  else if (BROWSE === 'tags' && tagsOn() && sc.kind !== 's') renderTagsBrowse(sc, ws);
  else renderDetail(sc, ws);
  renderHome();
  renderTrends();
  renderPrices();
  renderRange();
  renderWhatif();
  renderTheme();
  renderWhatsNew();
  renderStartupWarning();
  if (scrollTop) window.scrollTo(0, 0);
}
document.getElementById('trends').addEventListener('click', closeTrends);
if (location.hash === '' || location.hash === '#/') HOME.open = true;  // land on Home
document.getElementById('prices').addEventListener('click', closePrices);
document.getElementById('rangepick').addEventListener('click', closeRange);
document.getElementById('whatifpick').addEventListener('click', closeWhatif);
document.getElementById('themepick').addEventListener('click', closeTheme);
document.getElementById('whats-new').addEventListener('click', closeWhatsNew);
// Route changes clear scope-local state; render preserves only tabs valid in the new scope.
window.addEventListener('hashchange', () => { resetScopeState(); render(); });
// Same-URL history entries let browser Back close an execution without leaving its session.
window.addEventListener('popstate', e => {
  const sc = curScope(), state = e.state;
  const leavingTrace = TRACE;
  clearTrace();
  const leavingTool = TOOL_DRILL, returnFocus = TOOL_RETURN_FOCUS;
  NODE_DRILL = sc.kind === 's' && state && state.session === sc.id && Number.isInteger(state.execution)
    ? state.execution : null;
  const validToolState = sc.kind === 's' && state && state.session === sc.id && state.toolNav === TOOL_NAV;
  TOOL_DRILL = validToolState && state.toolDrill
    && (state.toolDrill.kind === 'tool' || state.toolDrill.kind === 'ns')
    ? { kind: state.toolDrill.kind, value: String(state.toolDrill.value) } : null;
  TOOL_RETURN_FOCUS = TOOL_DRILL ? String(state.rankFocus || '') : null;
  TOOL_TURN = validToolState && state.toolTurn && Number.isInteger(state.toolTurn.turnIndex)
    && Number.isInteger(state.toolTurn.callIndex)
    ? { turnIndex: state.toolTurn.turnIndex, callIndex: state.toolTurn.callIndex, group: state.toolTurn.group } : null;
  if (TOOL_TURN && TOOL_DRILL) {
    const groups = turnGroupRows(EXTRAS.turns);
    const group = groups.findIndex(g => g.indices.includes(TOOL_TURN.turnIndex));
    if (group >= 0) { TOOL_TURN.group = group; TURN_DRILL = group; TAB = 'Turns'; }
    else { TOOL_TURN = null; TAB = 'Tools'; TURN_DRILL = null; }
  } else if (TOOL_DRILL) { TAB = 'Tools'; TURN_DRILL = null; }
  else if (leavingTool) { TAB = 'Tools'; TURN_DRILL = null; }
  if (sc.kind === 's' && state && state.session === sc.id && state.traceNav === TOOL_NAV) {
    TAB = state.traceTab; TURN_DRILL = state.traceGroup;
    if (state.trace) {
      const scope = state.trace.node == null ? EXTRAS : Object.values(EXTRAS.executions || {}).find(x => x.id === state.trace.node);
      const turn = scope && scope.turns.find(t => t.contentKey === state.trace.key);
      if (turn) openTrace(turn, state.trace.node, true);
    }
  } else if (leavingTrace && leavingTrace.node == null && sc.kind === 's' && sc.id === leavingTrace.session) TAB = 'Turns';
  requestNodePrompt();
  render(false);
  if (TOOL_TURN) focusToolTarget('owner-turn', true);
  else if (TOOL_DRILL) focusToolTarget(String(state.toolFocus || 'back'));
  else if (leavingTool) focusToolTarget(returnFocus);
});
// Apply persisted or payload theme before charts render.
applyTheme((function () { try { return localStorage.getItem('opentab-theme'); } catch (e) { return null; } })() || META.theme || 'tokyo-night');
render();
"""


def render_html(payload: dict) -> str:
    meta = payload.get("meta", {})
    title = "OpenTab — AI spend browser" + (" (demo)" if meta.get("demo") else "")
    blob = json.dumps(payload, separators=(",", ":")).replace("<", "\\u003c")
    js = _JS.replace("__THEMES__", json.dumps(themes.web_payload(), separators=(",", ":")))
    page = _SHELL.replace("__TITLE__", html.escape(title))
    page = page.replace("__FAVICON__", _FAVICON)
    page = page.replace("__CSS__", _CSS)
    page = page.replace("__JS__", js)
    # User text may contain template tokens, so payload replacement must remain last.
    return page.replace("__PAYLOAD__", blob)
