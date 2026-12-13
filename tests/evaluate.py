#!/usr/bin/env python3
"""Compare a report's summary.json with the <recording>.truth.json written by make_test_recording.py.

  python tests/evaluate.py data/reports/<night>/summary.json data/test/night.m4a.truth.json
"""
import json, re, sys
from collections import Counter, defaultdict


def words(t, lang="en"):
    t = (t or "").lower()
    if lang == "ar":
        t = re.sub(r"[\u064b-\u0652\u0640]", "", t)                 # diacritics, tatweel
        t = re.sub("[إأآ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
        return re.findall(r"[\u0600-\u06ff]+", t)
    return re.findall(r"[a-z']+", t)


def wer(ref, hyp, lang="en"):
    r, h = words(ref, lang), words(hyp, lang)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def script_lang(text):
    """Language guess from the writing system of a transcript (for reports made before language was recorded)."""
    if not text:
        return None
    return "ar" if re.search(r"[\u0600-\u06ff]", text) else "en"


def main(sum_path, truth_path):
    s = json.load(open(sum_path)); t = json.load(open(truth_path))["events"]
    ev = s["events"]
    used, conf, found = set(), defaultdict(Counter), 0
    wers = defaultdict(list)
    lang_ok, lang_n, lang_rows = 0, 0, []
    speech_clips_ok, speech_n = 0, 0
    import os
    base = os.path.dirname(sum_path)
    for g in t:
        hit = [e for e in ev if e["start_s"] < g["end_s"] + 1.0 and e["end_s"] > g["start_s"] - 1.0]
        if hit:
            found += 1
            e = max(hit, key=lambda e: e["confidence"])
            used.update(x["id"] for x in hit)
            conf[g["label"]][e["category"]] += 1
            if g["label"] == "Talking":
                lang = g.get("lang", "en")
                wers[lang].append(wer(g["text"], e.get("transcript"), lang))
                speech_n += 1
                if e.get("clip") and os.path.exists(os.path.join(base, e["clip"])) and os.path.getsize(os.path.join(base, e["clip"])) > 200:
                    speech_clips_ok += 1
                det = e.get("language") or script_lang(e.get("transcript"))
                lang_n += 1
                lang_ok += det == lang
                lang_rows.append((lang, det))
        else:
            conf[g["label"]]["(missed)"] += 1
    extra = [e for e in ev if e["id"] not in used]
    print(f"planted sounds: {len(t)}  detected: {found}  missed: {len(t) - found}  detected events without a planted sound: {len(extra)}")
    print("\nplanted -> reported label")
    tot_ok = 0
    for lab, c in sorted(conf.items()):
        n = sum(c.values()); tot_ok += c[lab]
        print(f"  {lab:16s} {c[lab]:2d}/{n:2d} correct   " + ", ".join(f"{k}:{v}" for k, v in c.most_common() if k != lab))
    print(f"label accuracy over planted sounds: {tot_ok}/{len(t)} = {100 * tot_ok / len(t):.0f}%")
    for lang in sorted(wers):
        w = wers[lang]
        print(f"speech [{lang}]: word error rate per sentence, mean {100 * sum(w) / len(w):.0f}% over {len(w)} sentences "
              f"({sum(1 for x in w if x == 0)} perfect)")
    if lang_n:
        print(f"language detection: {lang_ok}/{lang_n} speech events in the right language   "
              + ", ".join(f"{a}->{b}:{n}" for (a, b), n in sorted(Counter(lang_rows).items(), key=str)))
        print(f"speech events with a clip file on disk: {speech_clips_ok}/{speech_n}")
    for e in extra[:8]:
        print(f"  extra event #{e['id']} at {e['start_s']:.0f}s: {e['category']} {e['confidence']}")
    r = s["runtime"]
    print(f"runtime: {r['total_s']}s total (pass1 {r['pass1_s']}s, classify {r['pass2_s']}s, whisper {r['whisper_s']}s); peak RAM of process {r['peak_rss_mb']} MB")


if __name__ == "__main__":
    main(*sys.argv[1:3])
