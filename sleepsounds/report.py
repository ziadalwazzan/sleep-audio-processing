"""Builds summary.json data and the self-contained, offline, phone-friendly HTML pages."""
from __future__ import annotations

import html
import json
from datetime import datetime, timedelta
from pathlib import Path

from .categories import CATEGORIES, color
from .util import fmt_dur, fmt_offset

CSS = """
:root{--bg:#0d1117;--card:#161b22;--card2:#1c232d;--line:#2a3340;--tx:#e6edf3;--mut:#8b98a8;--acc:#4cc9f0}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:1100px;margin:0 auto;padding:14px 14px 60px}
a{color:var(--acc);text-decoration:none}
h1{font-size:1.45rem;margin:.3rem 0 .1rem}h2{font-size:1.1rem;margin:1.6rem 0 .6rem;color:#cfd8e3}
.sub{color:var(--mut);font-size:.88rem}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.card b{display:block;font-size:1.5rem;line-height:1.2}.card span{color:var(--mut);font-size:.8rem}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
table{width:100%;border-collapse:collapse}td,th{padding:6px 4px;text-align:left;vertical-align:middle;border-bottom:1px solid var(--line)}
th{color:var(--mut);font-weight:500;font-size:.8rem}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:0}
.dot{display:inline-block;width:.7em;height:.7em;border-radius:50%;margin-right:.5em;background:var(--c)}
.bar{height:6px;border-radius:3px;background:var(--c);min-width:2px}
.tl{overflow-x:auto;-webkit-overflow-scrolling:touch;border-radius:12px;background:var(--card);border:1px solid var(--line)}
.tl svg{display:block;min-width:900px;width:100%;height:auto}
.tl a:hover rect{stroke:#fff;stroke-width:1}
.chips{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:8px 0}
.chip{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;border:1px solid var(--c);color:var(--tx);background:transparent;font-size:.82rem;cursor:pointer;font-family:inherit}
.chip.on{background:var(--c);color:#0d1117;font-weight:600}
.chip.static{cursor:default}
#events{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}
.ev{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--c);border-radius:10px;padding:10px 12px;scroll-margin-top:12px}
.ev:target,.ev.flash{outline:2px solid var(--c);background:var(--card2)}
.ev-h{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px}
.ev .cat{font-weight:650;color:var(--c)}.ev .t{font-variant-numeric:tabular-nums}
.ev .m{color:var(--mut);font-size:.82rem}
.ev .tr{margin:6px 0;font-style:italic;color:#f1e7c8;unicode-bidi:plaintext}
.lang{display:inline-block;font-style:normal;font-size:.68rem;font-weight:700;letter-spacing:.04em;padding:0 6px;border-radius:6px;border:1px solid #6b7785;color:#cfd8e3;margin-inline-end:6px;vertical-align:1px}
.say .tx{unicode-bidi:plaintext}
.onlytalk{margin-inline-start:auto}
.ev audio{width:100%;height:34px;margin-top:6px}
.say{display:flex;gap:10px;padding:7px 0;border-bottom:1px solid var(--line)}.say:last-child{border:0}
.say time{color:var(--mut);font-variant-numeric:tabular-nums;white-space:nowrap}
.note{color:var(--mut);font-size:.8rem;margin-top:8px}
.grid2{display:grid;grid-template-columns:1fr;gap:12px}@media(min-width:800px){.grid2{grid-template-columns:3fr 2fr}}
.empty{color:var(--mut);padding:18px;text-align:center}
.night{display:block;color:var(--tx);background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:10px 0}
.night:hover{border-color:var(--acc)}.night h3{margin:0 0 4px;font-size:1.05rem}
.night .row{display:flex;flex-wrap:wrap;gap:4px 16px;color:var(--mut);font-size:.88rem}.night .row b{color:var(--tx)}
"""

JS = """
(function(){
  var chips=document.querySelectorAll('.chip[data-f]'),evs=document.querySelectorAll('.ev'),active=null;
  function apply(f){
    active=f;
    chips.forEach(function(x){x.classList.toggle('on',x.getAttribute('data-f')===active)});
    evs.forEach(function(e){e.style.display=(!active||e.getAttribute('data-cat')===active)?'':'none'});
  }
  chips.forEach(function(c){c.addEventListener('click',function(){
    var f=c.getAttribute('data-f');apply(active===f?null:f);
  })});
  var auds=document.querySelectorAll('audio');
  auds.forEach(function(a){a.addEventListener('play',function(){auds.forEach(function(o){if(o!==a)o.pause()})})});
  // timeline markers, "loudest moments" and "what you said" links: jump to the event and play its clip
  document.querySelectorAll('a[href^="#ev-"]').forEach(function(a){a.addEventListener('click',function(ev){
    var id=a.getAttribute('href').slice(1),el=document.getElementById(id);if(!el)return;
    ev.preventDefault();
    apply(null);
    el.classList.add('flash');setTimeout(function(){el.classList.remove('flash')},2500);
    try{el.scrollIntoView({behavior:'smooth',block:'center'})}catch(e){el.scrollIntoView()}
    var au=el.querySelector('audio');
    if(au){try{au.currentTime=0}catch(e){}
      var p=au.play();if(p&&p.catch)p.catch(function(){});   // blocked autoplay: the player is still visible
    }
    if(history.replaceState)history.replaceState(null,'','#'+id);
  })});
})();
"""

SHELL = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">
<title>{title}</title><style>{css}</style></head><body><main>{body}</main><script>{js}</script></body></html>"""


def esc(s) -> str:
    return html.escape(str(s), quote=True)


# --------------------------------------------------------------------------- summary
def build_summary(*, source, night, start_dt, start_how, duration, events, curve, floor_median, dropped,
                  classifier, whisper, settings, runtime) -> dict:
    cats: dict[str, dict] = {}
    for e in events:
        c = cats.setdefault(e["category"], {"count": 0, "minutes": 0.0})
        c["count"] += 1
        c["minutes"] += e["duration_s"] / 60.0
    for c in cats.values():
        c["minutes"] = round(c["minutes"], 2)
    order = {k: i for i, k in enumerate(CATEGORIES)}
    cats = dict(sorted(cats.items(), key=lambda kv: order.get(kv[0], 99)))
    loud = sorted(events, key=lambda e: -e["peak_db"])[:5]
    end_dt = start_dt + timedelta(seconds=duration)
    return {
        "version": 1,
        "night": night,
        "source_file": source,
        "start_time": start_dt.isoformat(timespec="seconds"),
        "end_time": end_dt.isoformat(timespec="seconds"),
        "start_time_source": start_how,
        "duration_s": round(duration, 1),
        "totals": {
            "events": len(events),
            "event_minutes": round(sum(e["duration_s"] for e in events) / 60.0, 2),
            "snoring_minutes": cats.get("Snoring", {}).get("minutes", 0.0),
            "talking_events": cats.get("Talking", {}).get("count", 0),
            "events_dropped_over_cap": dropped,
            "noise_floor_db_median": round(floor_median, 1),
        },
        "categories": cats,
        "loudest": [{"id": e["id"], "clock": e["clock"], "category": e["category"], "peak_db": e["peak_db"]} for e in loud],
        "classifier": classifier,
        "transcription": whisper,
        "settings": settings,
        "runtime": runtime,
        "curve": curve,
        "events": events,
    }


# --------------------------------------------------------------------------- timeline
def _timeline_svg(s: dict) -> str:
    W, X0, XR = 1000, 84, 992
    PW = XR - X0
    dur = max(s["duration_s"], 1.0)
    curve = s["curve"]
    mx, fl = curve["max_db"], curve["floor_db"]
    cats_present = [c for c in CATEGORIES if c in s["categories"]]
    lane_h, lane_gap = 11, 3
    ch = 120                                  # curve plot height
    lanes_top = ch + 10
    H = lanes_top + len(cats_present) * (lane_h + lane_gap) + 26
    out = [f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Loudness through the night">']
    lo = max(min(fl) - 4 if fl else -80, -90)
    hi = max(max(mx) + 2 if mx else -10, lo + 20)

    def y(db):
        return ch - (min(max(db, lo), hi) - lo) / (hi - lo) * (ch - 6)

    def x(sec):
        return X0 + sec / dur * PW

    start = datetime.fromisoformat(s["start_time"])
    # time grid: aim for roughly 6-12 labelled ticks
    step = next((c for c in (60, 120, 300, 600, 900, 1800, 3600, 7200) if dur / c <= 12), 7200)
    t = start.replace(minute=0, second=0, microsecond=0)
    while t < start:
        t += timedelta(seconds=step)
    while (t - start).total_seconds() <= dur:
        px = x((t - start).total_seconds())
        out.append(f'<line x1="{px:.1f}" y1="0" x2="{px:.1f}" y2="{H - 22}" stroke="#2a3340" stroke-width="1"/>')
        anchor = "end" if px > XR - 14 else "middle"
        out.append(f'<text x="{px:.1f}" y="{H - 8}" fill="#8b98a8" font-size="11" text-anchor="{anchor}">{t:%H:%M}</text>')
        t += timedelta(seconds=step)
    # dB gridlines
    d = int(lo // 10 * 10) + 10
    while d < hi:
        out.append(f'<line x1="{X0}" y1="{y(d):.1f}" x2="{XR}" y2="{y(d):.1f}" stroke="#222a35" stroke-width="1"/>')
        out.append(f'<text x="{X0 - 6}" y="{y(d) + 4:.1f}" fill="#6b7785" font-size="10" text-anchor="end">{d} dB</text>')
        d += 20 if hi - lo > 50 else 10
    # loudness curve (decimated to <= ~1200 points, keeping peaks)
    n = len(mx)
    if n:
        k = max(1, -(-n // 1200))
        pts = [(i * curve["bin_s"], max(mx[i:i + k])) for i in range(0, n, k)]
        bin_w = k * curve["bin_s"]
        poly = " ".join(f"{x(t0 + bin_w / 2):.1f},{y(v):.1f}" for t0, v in pts)
        out.append(f'<polygon points="{X0},{ch} {poly} {XR},{ch}" fill="#4cc9f0" fill-opacity=".22" stroke="#4cc9f0" stroke-width="1" stroke-linejoin="round"/>')
        fpts = " ".join(f"{x(i * curve['bin_s'] + curve['bin_s'] / 2):.1f},{y(fl[i]):.1f}" for i in range(0, n, k))
        out.append(f'<polyline points="{fpts}" fill="none" stroke="#f9c74f" stroke-width="1.2" stroke-dasharray="4 3"/>')
    # event lanes
    for li, cat in enumerate(cats_present):
        ly = lanes_top + li * (lane_h + lane_gap)
        out.append(f'<rect x="{X0}" y="{ly}" width="{PW}" height="{lane_h}" fill="#1c232d" rx="2"/>')
        out.append(f'<text x="{X0 - 6}" y="{ly + lane_h - 2}" fill="{color(cat)}" font-size="10" text-anchor="end">{esc(cat.split("/")[0])}</text>')
        for e in s["events"]:
            if e["category"] != cat:
                continue
            w = max((e["end_s"] - e["start_s"]) / dur * PW, 2.2)
            out.append(f'<a href="#ev-{e["id"]}"><rect x="{x(e["start_s"]):.1f}" y="{ly}" width="{w:.1f}" height="{lane_h}" '
                       f'fill="{color(cat)}" rx="1"><title>{esc(e["clock"])} {esc(cat)} ({fmt_dur(e["duration_s"])})</title></rect></a>')
    out.append("</svg>")
    return "".join(out)


# --------------------------------------------------------------------------- night page
def _event_card(e: dict) -> str:
    c = color(e["category"])
    labels = ", ".join(f'{esc(l["label"])} {int(l["score"] * 100)}%' for l in e["top_labels"][:3])
    lang = e.get("language")
    tag = f'<span class="lang" title="detected language">{esc(lang.upper())}</span>' if (lang and e.get("transcript")) else ""
    tr = f'<div class="tr" dir="auto">{tag}&ldquo;{esc(e["transcript"])}&rdquo;</div>' if e.get("transcript") else ""
    audio = ""
    if e.get("clip"):
        mime = "audio/mp4" if str(e["clip"]).endswith(".m4a") else "audio/mpeg"
        audio = f'<audio controls preload="none" playsinline src="{esc(e["clip"])}" type="{mime}"></audio>'
    return (f'<article class="ev" id="ev-{e["id"]}" data-cat="{esc(e["category"])}" style="--c:{c}">'
            f'<div class="ev-h"><span class="cat">{esc(e["category"])}</span>'
            f'<span class="t">{esc(e["clock"])}</span><span class="m">+{fmt_offset(e["start_s"])} into the night</span></div>'
            f'<div class="m">{int(round(e["confidence"] * 100))}% confidence &middot; {fmt_dur(e["duration_s"]) if e["duration_s"] >= 1 else format(e["duration_s"], ".1f") + "s"} '
            f'&middot; peak {e["peak_db"]:.0f} dBFS (+{e["above_floor_db"]:.0f} dB over background)</div>'
            f'{tr}<div class="m">{labels}</div>{audio}</article>')


def render_night(s: dict) -> str:
    start = datetime.fromisoformat(s["start_time"])
    end = datetime.fromisoformat(s["end_time"])
    tot = s["totals"]
    cats = s["categories"]
    title = f'Night of {start:%a %d %b %Y}'
    h = [f'<a href="../index.html" class="sub">&larr; all nights</a><h1>{esc(title)}</h1>',
         f'<div class="sub">{start:%H:%M} &rarr; {end:%H:%M} &middot; {esc(s["source_file"])}</div>']
    h.append('<div class="cards">'
             f'<div class="card"><b>{fmt_dur(s["duration_s"])}</b><span>recording length</span></div>'
             f'<div class="card"><b>{tot["events"]}</b><span>sound events</span></div>'
             f'<div class="card"><b>{tot["snoring_minutes"]:.1f} min</b><span>snoring</span></div>'
             f'<div class="card"><b>{tot["talking_events"]}</b><span>times you talked</span></div>'
             f'<div class="card"><b>{tot["event_minutes"]:.1f} min</b><span>total event time</span></div></div>')

    # category table + loudest
    rows = []
    maxm = max([c["minutes"] for c in cats.values()] + [0.01])
    for cat, c in cats.items():
        rows.append(f'<tr style="--c:{color(cat)}"><td><span class="dot"></span>{esc(cat)}</td><td class="n">{c["count"]}</td>'
                    f'<td class="n">{("<0.1" if 0 < c["minutes"] < 0.05 else format(c["minutes"], ".1f"))}</td><td style="width:28%"><div class="bar" style="width:{max(c["minutes"] / maxm * 100, 2):.0f}%"></div></td></tr>')
    table = ('<table><tr><th>Sound</th><th class="n">Events</th><th class="n">Minutes</th><th></th></tr>' + "".join(rows) + "</table>"
             if rows else '<div class="empty">No sound events above the background level. A quiet night!</div>')
    loud = "".join(f'<tr><td><a href="#ev-{l["id"]}">{esc(l["clock"])}</a></td><td>{esc(l["category"])}</td><td class="n">{l["peak_db"]:.0f} dBFS</td></tr>'
                   for l in s["loudest"])
    h.append('<div class="grid2"><div><h2>Summary by sound</h2><div class="panel">' + table + '</div></div>'
             '<div><h2>Loudest moments</h2><div class="panel">' +
             (f'<table>{loud}</table>' if loud else '<div class="empty">&ndash;</div>') + '</div></div></div>')

    # timeline
    h.append('<h2>Timeline</h2><div class="tl">' + _timeline_svg(s) + '</div>')
    h.append('<div class="note">Blue = loudest moment in each ' + f'{int(s["curve"]["bin_s"])}' + ' s, dashed yellow = background noise level. '
             'Coloured bars are detected sounds &ndash; tap one to jump to it and play its clip. Scroll sideways on a phone.</div>')

    # what you said
    said = [e for e in s["events"] if e.get("transcript")]
    if said:
        h.append('<h2>What you said</h2><div class="panel">' + "".join(
            f'<div class="say"><time>{esc(e["clock"])}</time><div dir="auto" class="tx"><a href="#ev-{e["id"]}" style="color:inherit">{('<span class="lang">' + esc(e["language"].upper()) + '</span>') if e.get("language") else ""}&ldquo;{esc(e["transcript"])}&rdquo;</a></div></div>'
            for e in said) + '</div>')

    # events
    talk_btn = (f'<button class="chip onlytalk" data-f="Talking" style="--c:{color("Talking")}">&#9654; Talking only &middot; {cats["Talking"]["count"]}</button>'
                if "Talking" in cats else "")
    h.append('<h2>All events</h2><div class="chips">' + "".join(
        f'<button class="chip" data-f="{esc(c)}" style="--c:{color(c)}">{esc(c)} &middot; {v["count"]}</button>' for c, v in cats.items()) + talk_btn + '</div>')
    h.append('<div id="events">' + "".join(_event_card(e) for e in s["events"]) + '</div>' if s["events"] else '')
    rt = s["runtime"]
    foot = (f'Analysed with {esc(s["classifier"])}; speech-to-text: {esc(s["transcription"] or "off")}. '
            f'Processing took {fmt_dur(rt["total_s"])} (peak RAM {rt["peak_rss_mb"]:.0f} MB). '
            f'Start time from {esc(s["start_time_source"])}. Confidence is the classifier&rsquo;s score, not a calibrated probability; '
            f'clips are amplified for listening.')
    if tot["events_dropped_over_cap"]:
        foot += f' {tot["events_dropped_over_cap"]} of the quietest events were left out (cap).'
    h.append(f'<div class="note">{foot}</div>')
    return SHELL.format(title=esc(title), css=CSS, js=JS, body="".join(h))


# --------------------------------------------------------------------------- all nights
def write_index(reports_dir: Path) -> Path:
    nights = []
    for d in sorted(reports_dir.iterdir(), reverse=True):
        sj = d / "summary.json"
        if d.is_dir() and not d.name.startswith(".") and sj.exists():
            try:
                nights.append((d.name, json.loads(sj.read_text())))
            except (OSError, ValueError):
                pass
    body = ['<h1>Sleep sounds</h1><div class="sub">One report per recorded night, newest first.</div>']
    if not nights:
        body.append('<div class="empty">No nights yet. Copy a recording into the inbox folder.</div>')
    for name, s in nights:
        start = datetime.fromisoformat(s["start_time"])
        t = s["totals"]
        talk = [e for e in s["events"] if e.get("transcript")]
        top = sorted(s["categories"].items(), key=lambda kv: -kv[1]["minutes"])[:3]
        chips = " ".join(f'<span class="chip static" style="--c:{color(c)}">{esc(c)} {v["count"]}</span>' for c, v in top)
        body.append(f'<a class="night" href="{esc(name)}/index.html"><h3>{start:%A %d %B %Y}</h3>'
                    f'<div class="row"><span><b>{fmt_dur(s["duration_s"])}</b> recorded ({start:%H:%M}&ndash;{datetime.fromisoformat(s["end_time"]):%H:%M})</span>'
                    f'<span><b>{t["events"]}</b> events</span><span><b>{t["snoring_minutes"]:.1f}</b> min snoring</span>'
                    f'<span><b>{len(talk)}</b> transcribed phrases</span></div><div class="chips">{chips}</div></a>')
    out = reports_dir / "index.html"
    out.write_text(SHELL.format(title="Sleep sounds", css=CSS, js="", body="".join(body)))
    return out
