#!/usr/bin/env python3
"""Compare a report's summary.json with the <recording>.truth.json written by make_test_recording.py.

  python tests/evaluate.py data/reports/<night>/summary.json data/test/night.m4a.truth.json
"""
import json, re, sys
from collections import Counter, defaultdict


def words(t):
    return re.findall(r"[a-z']+", (t or "").lower())


def wer(ref, hyp):
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def main(sum_path, truth_path):
    s = json.load(open(sum_path)); t = json.load(open(truth_path))["events"]
    ev = s["events"]
    used, conf, found, wers = set(), defaultdict(Counter), 0, []
    for g in t:
        hit = [e for e in ev if e["start_s"] < g["end_s"] + 1.0 and e["end_s"] > g["start_s"] - 1.0]
        if hit:
            found += 1
            e = max(hit, key=lambda e: e["confidence"])
            used.update(x["id"] for x in hit)
            conf[g["label"]][e["category"]] += 1
            if g["label"] == "Talking":
                wers.append(wer(g["text"], e.get("transcript")))
        else:
            conf[g["label"]]["(missed)"] += 1
    extra = [e for e in ev if e["id"] not in used]
    ok = sum(c[l] for l, c in conf.items())
    print(f"planted sounds: {len(t)}  detected: {found}  missed: {len(t) - found}  detected events without a planted sound: {len(extra)}")
    print("\nplanted -> reported label")
    tot_ok = 0
    for lab, c in sorted(conf.items()):
        n = sum(c.values()); tot_ok += c[lab]
        print(f"  {lab:16s} {c[lab]:2d}/{n:2d} correct   " + ", ".join(f"{k}:{v}" for k, v in c.most_common() if k != lab))
    print(f"label accuracy over planted sounds: {tot_ok}/{len(t)} = {100 * tot_ok / len(t):.0f}%")
    if wers:
        print(f"speech: word error rate per sentence, mean {100 * sum(wers) / len(wers):.0f}% over {len(wers)} sentences "
              f"({sum(1 for w in wers if w == 0)} perfect)")
    for e in extra[:8]:
        print(f"  extra event #{e['id']} at {e['start_s']:.0f}s: {e['category']} {e['confidence']}")
    r = s["runtime"]
    print(f"runtime: {r['total_s']}s total (pass1 {r['pass1_s']}s, classify {r['pass2_s']}s, whisper {r['whisper_s']}s); peak RAM of process {r['peak_rss_mb']} MB")


if __name__ == "__main__":
    main(*sys.argv[1:3])
