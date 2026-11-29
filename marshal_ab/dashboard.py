"""marshal serve: a read-only dashboard over the same measure -> decide numbers `run` uses. Standard library only."""
import json
import random
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .cli import configured_split, past_intervals, settings, ts
from .decide import confidence_sequence, guardrail_breaches, running, win_probabilities
from .flagsmith import Admin
from .measure import FLAGSMITH_DATABASE_TABLE, Metric, read_stats
from .stats import CONTROL, VariantStats, compare_to_control


def snapshot(args, trait):
    import psycopg

    s, key = settings(args.env)
    api = Admin(s["FLAGSMITH_API_URL"], key)
    env_key, exp_id = s["EXPERIMENT_ENV_KEY"], s["EXPERIMENT_ID"]
    exp = api.experiment(env_key, exp_id)
    metrics = []
    for em in exp["metrics"]:
        m = api.metric(env_key, em["metric"])
        metrics.append(Metric(m["id"], m["definition"]["event"], m["aggregation"], m["direction"] == "down"))
    start, table = ts(exp["started_at"]), s.get("MARSHAL_EVENTS_TABLE", FLAGSMITH_DATABASE_TABLE)
    now = datetime.now(start.tzinfo)
    steer = metrics[0]
    with psycopg.connect(s["MARSHAL_WAREHOUSE_DSN"]) as conn:
        _, stats = read_stats(conn, env_key, exp["feature"]["name"], start, now, metrics, table, "first")
        seg_stats = {}
        if trait:
            seg_stats = read_stats(conn, env_key, exp["feature"]["name"], start, now, [steer], table, "first",
                                   trait)[1][steer.id]
    arms, served = stats[steer.id], configured_split(exp)
    wins = win_probabilities(arms, occurrence=steer.aggregation == "occurrence", lower_is_better=steer.lower_is_better,
                             draws=5000, rng=random.Random(1)) if arms and all(a.n > 1 for a in arms.values()) else {}

    def row(variant, a, control, alpha=0.05, past=()):
        cs = running(confidence_sequence(control, a, alpha), list(past)) if variant != CONTROL and control else None
        naive = compare_to_control(control, a) if variant != CONTROL and control else None
        return {"variant": variant, "n": a.n, "mean": a.mean, "lift": cs and cs.lift, "low": cs and cs.low,
                "high": cs and cs.high, "verdict": cs.state if cs else None,
                "naive_low": naive and naive.ci_low, "naive_high": naive and naive.ci_high}

    total = sum(a.n for a in arms.values())
    # Conversions actually earned versus a fixed even split at the rates measured so far (an estimate).
    extra = (sum(a.sum for a in arms.values()) - total * sum(a.mean for a in arms.values()) / len(arms)) if arms else 0
    log = Path(".marshal/decisions.jsonl")
    history = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    from .gate import EXIT, card, evidence  # the ship verdict, exactly as `marshal gate` gives it
    e = evidence(args.env)
    return {"experiment": exp["name"], "status": exp["status"], "metric": steer.event, "served": served,
            "gate": {"label": e["gate"][0], "variant": e["gate"][1], "exit": EXIT[e["gate"][0]], "lines": card(e)[1:]},
            "arms": [{**row(v, a, arms.get(CONTROL), past=past_intervals(exp_id, v)), "chance_best": wins.get(v), "loss": e["loss"].get(v)}
                     for v, a in sorted(arms.items(), key=lambda x: (x[0] != CONTROL, x[0]))],
            "guardrails": [{"metric": g.event, "breaches": guardrail_breaches([g], stats),
                            "rates": {v: a.mean for v, a in stats[g.id].items()}} for g in metrics[1:]],
            "extra_conversions": extra, "identities": total, "trait": trait,
            "segments": [{"segment": seg or "(none)", **row(v, a, g.get(CONTROL), 0.05 / len(seg_stats))}
                         for seg, g in sorted(seg_stats.items()) for v, a in sorted(g.items()) if v != CONTROL],
            "history": [{"at": r["at"], "served": r["current"], "decision": r["decision"], "verdicts": r.get("verdicts"),
                         "identities": r.get("identities"), "guardrail": r.get("guardrail"), "stopped": r.get("stopped")}
                        for r in history[-60:] if "current" in r]}


def record(args):
    """Save what the dashboard shows now (every trait given) so `serve --replay FILE` can show it with no Flagsmith."""
    out = {"recorded_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "states": {t: snapshot(args, t) for t in args.traits}}
    if getattr(args, "frame", False):  # one step of a time-lapse (sandbox/demo.sh with REPLAY=1): keep earlier moments
        old = json.loads(Path(args.out).read_text()) if Path(args.out).exists() else {}
        out["frames"] = old.get("frames", []) + [out["states"][args.traits[0]]]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, default=str, indent=1))
    # The same page next to the recording works on any static host (GitHub Pages: serve /docs): it falls back to replay.json.
    Path(args.out).with_name("index.html").write_bytes(Path(__file__).with_name("dashboard.html").read_bytes())
    print(f"recorded {len(args.traits)} trait views -> {args.out} (+ index.html for static hosting)")


def _recording(file):
    """A file saved by `snapshot`, or its published copy (e.g. https://yashasvithakur.github.io/marshal/replay.json)."""
    if str(file).startswith(("http://", "https://")):
        if file not in _recording.cache:  # a published recording does not change: fetch it once
            import urllib.request
            with urllib.request.urlopen(file, timeout=30) as r:
                _recording.cache[file] = json.loads(r.read())
        return _recording.cache[file]
    return json.loads(Path(file).read_text())


_recording.cache = {}


def replayed(file, trait):
    rec = _recording(file)
    state = rec["states"].get(trait) or next(iter(rec["states"].values()))
    return {**state, "replay": True, "recorded_at": rec["recorded_at"], "frames": rec.get("frames", [])}


def serve(args):
    page = Path(__file__).with_name("dashboard.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/api/state":
                try:
                    trait = parse_qs(url.query).get("trait", [args.trait])[0]
                    state = replayed(args.replay, trait) if args.replay else snapshot(args, trait)
                    body, code = json.dumps(state, default=str).encode(), 200
                except Exception as e:  # show the problem on the page instead of a blank screen
                    body, code = json.dumps({"error": str(e)}).encode(), 500
                kind = "application/json"
            else:
                body, code, kind = page, 200, "text/html; charset=utf-8"
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    print(f"Marshal dashboard on http://localhost:{args.port}" + (" (recorded replay)" if args.replay else ""))
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
