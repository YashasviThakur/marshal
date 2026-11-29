"""marshal gate, doctor and ship: the checks a ship decision needs, then the ship itself through Flagsmith.

  gate    one verdict with an exit code for CI: SHIP 0, HOLD 10, DON'T SHIP 20, INSUFFICIENT DATA 30 (2 on errors)
  doctor  the wiring mistakes that leave a healthy-looking dashboard over meaningless numbers
  ship    completes the experiment in Flagsmith with the gate's decision (a dry run until --yes)

All three use the same evidence as `run`: first-exposure attribution and the always-valid confidence sequence.
"""
import json
import random
import re
import sys
from datetime import datetime
from pathlib import Path

from .cli import configured_split, notify, past_intervals, sample_ratio, settings, ts
from .decide import (confidence_sequence, expected_loss, guardrail_breaches, identities_to_decide, running,
                     win_probabilities)
from .flagsmith import Admin
from .measure import FLAGSMITH_DATABASE_TABLE, Metric, read_stats, wiring_counts
from .stats import CONTROL, MIN_CONVERSIONS_PER_VARIANT, MIN_IDENTITIES_PER_VARIANT, SRM_MIN_TOTAL_IDENTITIES

EXIT = {"SHIP": 0, "HOLD": 10, "DON'T SHIP": 20, "INSUFFICIENT DATA": 30}


def _name(event: str) -> str:
    return re.sub(r"[\s\-_.]+", "_", event.strip().lower())


def judge_wiring(raw: dict, served: dict[str, float], metric_events: list[str], reallocated: bool,
                 now: datetime, stale_minutes: int = 60) -> list[tuple[str, str]]:
    """(level, text) per check, level ok | warn | fail. Fails mean the numbers cannot back a decision."""
    out, ids, seen = [], raw["identities"], raw["values"]
    if ids >= SRM_MIN_TOTAL_IDENTITIES:
        empty = [v for v, share in served.items() if share > 0 and not seen.get(v)]
        out.append(("fail", f"no exposures on {', '.join(empty)} although it is served: the flag is probably read in one "
                    "place and rendered from another") if empty else
                   ("ok", "exposures on every variant (" + ", ".join(f"{v} {seen.get(v, 0):,}" for v in served) + ")"))
    for v, n in seen.items():
        if v not in served:
            out.append(("fail", f"{n:,} identities exposed with value {v!r}, which is no variant of this experiment (a "
                        "variant created without a key records nothing; a flag made multivariate late keeps its old value)"))
    for event in metric_events:
        total = raw["events"].get(event, 0)
        twins = {e: n for e, n in raw["events"].items() if e != event and _name(e) == _name(event)}
        for e, n in twins.items():
            out.append(("fail", f"{n:,} events named {e!r}: the metric counts only {event!r}, so they are lost"))
        if not total:
            if ids >= 200 and not twins:
                out.append(("fail", f"no {event!r} events at all from {ids:,} exposed identities: is track_event called, "
                            "with this exact name?"))
            continue
        m = raw["metrics"].get(event, {"unexposed": 0, "before": 0})
        if m["unexposed"] / total > 0.05:
            out.append(("warn", f"{m['unexposed'] / total:.0%} of {event!r} events come from identities never exposed to "
                        "the flag: is the identifier the same in get_experiment_flag and track_event (not a fresh id "
                        "per request)?"))
        if m["before"] / total > 0.05:
            out.append(("warn", f"{m['before'] / total:.0%} of {event!r} events came before that identity's first exposure "
                        "and are not counted (as in Flagsmith): is the flag read after the conversion happens?"))
        if m["unexposed"] / total <= 0.05 and m["before"] / total <= 0.05:
            out.append(("ok", f"{event!r}: {total:,} events, from exposed identities after their exposure"))
    if ids and raw["multi"]:
        share = raw["multi"] / ids
        if reallocated:
            out.append(("ok", f"{raw['multi']:,} identities saw two variants after Marshal moved traffic: counted for the "
                        "first one (Flagsmith's scorecard drops them)"))
        elif share > 0.01:
            out.append(("warn", f"{share:.1%} of identities saw more than one variant with no reallocation: an unstable "
                        "identifier or changing targeting rules (Flagsmith drops them from its scorecard)"))
    if raw["last_exposure"] is not None:
        age = (now - raw["last_exposure"]).total_seconds() / 60
        if age > stale_minutes:
            out.append(("warn", f"last exposure {age / 60:.1f} h ago: is exposure tracking still on?"))
    elif ids == 0:
        out.append(("warn", "no exposures recorded yet: if traffic is arriving, is get_experiment_flag called (a plain "
                    "flag read records nothing)?"))
    return out


def gate_verdict(verdicts: dict, enough: bool, breaches: list[str], srm: float | None,
                 wiring: list[tuple[str, str]]) -> tuple[str, str | None, list[str]]:
    """-> (label, variant to ship or None, reasons). Broken data first, then too little data, harm, the result."""
    fails = [t for level, t in wiring if level == "fail"]
    if fails:
        return "DON'T SHIP", None, ["wiring: " + t for t in fails]
    if srm is not None and srm < 0.001:
        return "DON'T SHIP", None, [f"sample ratio mismatch (p = {srm:.4f}): assignment is broken, so is every interval"]
    if not enough:
        return "INSUFFICIENT DATA", None, [f"every variant needs {MIN_IDENTITIES_PER_VARIANT} identities and "
                                           f"{MIN_CONVERSIONS_PER_VARIANT} conversions (Flagsmith's floors)"]
    if breaches:
        return "DON'T SHIP", None, ["guardrail breached: " + ", ".join(breaches)]
    called = {v: x for v, x in verdicts.items() if x}
    winners = {v: x for v, x in called.items() if x.state == "winner"}
    if winners:
        v = max(winners, key=lambda k: winners[k].low)
        return "SHIP", v, [f"{v} is a winner: lift {winners[v].lift:+.1%}, always-valid interval "
                           f"[{winners[v].low:+.1%}, {winners[v].high:+.1%}]"]
    if called and len(called) == len(verdicts) and all(x.state == "loser" for x in called.values()):
        return "DON'T SHIP", CONTROL, ["every variant is credibly worse than control: keep control"]
    return "HOLD", None, ["no variant is called yet: keep the experiment running"]


def evidence(env_file) -> dict:
    """Everything gate, doctor and ship look at, measured once."""
    import psycopg

    s, key = settings(env_file)
    api = Admin(s["FLAGSMITH_API_URL"], key)
    env_key, exp_id = s["EXPERIMENT_ENV_KEY"], s["EXPERIMENT_ID"]
    exp = api.experiment(env_key, exp_id)
    if exp["status"] == "completed":  # decided already: there is no rollout left to judge
        keys = {o["id"]: o["key"] for o in exp["feature"]["multivariate_options"]}
        served = keys.get(exp.get("rollout_variant"), exp.get("rollout_decision"))
        print(f"experiment {exp_id} \"{exp['name']}\" is completed: Flagsmith serves {served} to everyone")
        sys.exit(0)
    metrics = []
    for em in exp["metrics"]:
        m = api.metric(env_key, em["metric"])
        metrics.append(Metric(m["id"], m["definition"]["event"], m["aggregation"], m["direction"] == "down"))
    start, table = ts(exp["started_at"]), s.get("MARSHAL_EVENTS_TABLE", FLAGSMITH_DATABASE_TABLE)
    now = datetime.now(start.tzinfo)
    with psycopg.connect(s["MARSHAL_WAREHOUSE_DSN"]) as conn:
        _, stats = read_stats(conn, env_key, exp["feature"]["name"], start, now, metrics, table, "first")
        raw = wiring_counts(conn, env_key, exp["feature"]["name"], start, now, [m.event for m in metrics], table)
    steer, served = metrics[0], configured_split(exp)
    arms, occ = stats[steer.id], steer.aggregation == "occurrence"
    enough = set(arms) == set(served) and all(
        a.n >= MIN_IDENTITIES_PER_VARIANT and (not occ or a.sum >= MIN_CONVERSIONS_PER_VARIANT) for a in arms.values())
    verdicts = {v: running(confidence_sequence(arms[CONTROL], a), past_intervals(exp_id, v))
                for v, a in arms.items() if v != CONTROL} if CONTROL in arms else {}
    rng = random.Random(1)
    wins = win_probabilities(arms, occurrence=occ, lower_is_better=steer.lower_is_better, draws=5000, rng=rng) if enough else {}
    loss = expected_loss(arms, occurrence=occ, lower_is_better=steer.lower_is_better, draws=5000, rng=rng) if enough else {}
    breaches = guardrail_breaches(metrics[1:], stats) if enough else []
    _, when, srm = sample_ratio(s, exp, table, start)
    log = Path(".marshal/decisions.jsonl")
    reallocated = log.exists() and '"decision": "reallocated"' in log.read_text()
    wiring = judge_wiring(raw, served, [m.event for m in metrics], reallocated, now)
    hours = ((raw["last_exposure"] or now) - start).total_seconds() / 3600
    to_decide = {v: identities_to_decide(arms[CONTROL], a) for v, a in arms.items() if v != CONTROL} if enough else {}
    return {"s": s, "api": api, "env_key": env_key, "exp_id": exp_id, "exp": exp, "steer": steer, "served": served,
            "arms": arms, "verdicts": verdicts, "wins": wins, "loss": loss, "breaches": breaches, "srm": srm,
            "srm_since": when, "wiring": wiring, "to_decide": to_decide, "rate": raw["identities"] / hours if hours > 0 else 0,
            "gate": gate_verdict(verdicts, enough, breaches, srm, wiring)}


def _duration(hours: float) -> str:
    return f"~{max(1, round(hours * 60))} min" if hours < 1 else f"~{hours:.1f} h" if hours < 48 else f"~{hours / 24:.0f} days"


def card(e: dict) -> list[tuple[str, str]]:
    """The verdict and what backs it, as (level, text) lines."""
    label, variant, reasons = e["gate"]
    rate_metric = e["steer"].aggregation == "occurrence"  # its loss reads better in conversion-rate points
    lines = [("verdict", f"{label}" + (f" {variant}" if variant else "") + f" (exit {EXIT[label]})")]
    lines += [("why", r) for r in reasons]
    for v, x in sorted(e["verdicts"].items()):
        if not x:
            continue
        line = f"{v}: lift {x.lift:+.1%}, always-valid interval [{x.low:+.1%}, {x.high:+.1%}], {x.state}"
        more = e["to_decide"].get(v)
        if x.state == "undecided":
            line += ("; not decidable at this effect within 64x today's traffic" if more is None else
                     f"; about {more:,} more identities to call it if the rates hold"
                     + (f" ({_duration(more / e['rate'])} at today's rate)" if e["rate"] else ""))
        lines.append(("info", line))
    for v, loss in sorted(e["loss"].items(), key=lambda x: x[1]):
        amount = f"{loss * 100:.3f} conversion-rate points" if rate_metric else f"{loss:.4g}"
        lines.append(("info", f"expected loss if you ship {v}: {amount} (chance it is best {e['wins'].get(v, 0):.0%})"))
    lines.append(("ok" if e["srm"] is None or e["srm"] >= 0.001 else "fail",
                  "sample ratio: " + ("too little traffic to check" if e["srm"] is None else f"p = {e['srm']:.3f}")
                  + f" (identities first seen since {e['srm_since']})"))
    lines.append(("fail" if e["breaches"] else "ok",
                  "guardrails: " + (", ".join(e["breaches"]) if e["breaches"] else "none credibly worse")))
    fails = sum(level == "fail" for level, _ in e["wiring"])
    warns = sum(level == "warn" for level, _ in e["wiring"])
    lines.append(("fail" if fails else "warn" if warns else "ok",
                  f"wiring: {fails} failed, {warns} warnings of {len(e['wiring'])} checks (marshal doctor)"))
    return lines


def segment_verdicts(seg_stats: dict, variant: str, alpha: float = 0.05) -> dict:
    """Each segment's verdict on `variant` against control, judged at alpha / k so that cutting the result into k
    segments does not manufacture findings. -> {segment: Verdict or None (a segment missing an arm)}"""
    k = max(1, len(seg_stats))
    return {seg: confidence_sequence(g[CONTROL], g[variant], alpha / k) if CONTROL in g and variant in g else None
            for seg, g in sorted(seg_stats.items())}


def keep_control_requests(api, env_key: str, exp: dict, trait: str, value: str) -> list:
    """The Flagsmith writes that keep one segment on control after the experiment ships: a segment (trait = value), a
    segment override on the experiment's feature, and its variant weights set to zero, because an override on a
    multivariate feature copies the default's weights when it is created and would still pick a variant by chance."""
    env = api.get(f"/environments/{env_key}/")
    pid, envid, fid = env["project"], env["id"], exp["feature"]["id"]
    default = next(st for st in api.get(f"/features/featurestates/?environment={envid}&feature={fid}")["results"]
                   if not st.get("feature_segment") and not st.get("identity"))
    name = f"marshal_{trait}_{value}"
    segment = {"name": name, "project": pid, "rules": [{"type": "ALL", "conditions": [], "rules": [
        {"type": "ANY", "rules": [], "conditions": [{"property": trait, "operator": "EQUAL", "value": value}]}]}]}
    # The default's value is control's (the admin API returns it typed, the list endpoint sometimes plain). Enabled,
    # because during the experiment Flagsmith served the flag on, through its own override, to control users too.
    raw = default["feature_state_value"]
    control = raw.get("string_value", raw.get("integer_value", raw.get("boolean_value"))) if isinstance(raw, dict) else raw
    value_body = raw if isinstance(raw, dict) else {"type": "unicode", "string_value": str(raw)}
    body = {"feature": fid, "environment": envid, "enabled": True, "feature_state_value": value_body}
    return [("segment", name, f"/projects/{pid}/segments/", segment),
            ("feature segment", None, "/features/feature-segments/", {"feature": fid, "environment": envid}),
            ("override", None, "/features/featurestates/", body),
            ("zero weights", None, None, body)], control


def apply_keep_control(api, steps):
    """Send keep_control_requests' writes in order, reusing a segment of the same name if one exists."""
    (_, name, seg_path, seg_body), (_, _, fsg_path, fsg_body), (_, _, st_path, st_body), (_, _, _, zero) = steps
    seg = next((x for x in api.get(seg_path + "?page_size=999")["results"] if x["name"] == name), None) \
        or api.post(seg_path, seg_body)
    fsg = api.post(fsg_path, {**fsg_body, "segment": seg["id"]})
    st = api.post(st_path, {**st_body, "feature_segment": fsg["id"]})
    # environment, feature and feature_segment are required on the PATCH too (without them the API answers 500)
    api.patch(f"/features/featurestates/{st['id']}/", {**zero, "feature_segment": fsg["id"],
              "multivariate_feature_state_values": [{"multivariate_feature_option": m["multivariate_feature_option"],
                                                     "percentage_allocation": 0}
                                                    for m in st.get("multivariate_feature_state_values") or []]})


def served_value(api, env_key: str, feature: str, identifier: str, traits: dict):
    """What Flagsmith's SDK API serves a brand-new identity with these traits (it creates the identity)."""
    r = api.call("POST", "/identities/", {"identifier": identifier, "traits": [
        {"trait_key": k, "trait_value": v} for k, v in traits.items()]},
        headers={"X-Environment-Key": env_key, "Content-Type": "application/json"})
    return next(f["feature_state_value"] for f in r["flags"] if f["feature"]["name"] == feature)


def print_lines(title: str, lines):
    print(title)
    for level, text in lines:
        print(f"  {level:<7} {text}")


def gate(args):
    try:
        e = evidence(args.env)
    except Exception as ex:  # an unreachable Flagsmith or warehouse is an error, not a verdict
        print(f"ERROR: {ex}", file=sys.stderr)
        sys.exit(2)
    a = sum(x.n for x in e["arms"].values())
    print_lines(f"experiment {e['exp_id']} \"{e['exp']['name']}\" {e['exp']['status']}, {a:,} identities, "
                f"steering metric {e['steer'].event}", card(e))
    sys.exit(EXIT[e["gate"][0]])


def doctor(args):
    e = evidence(args.env)
    print_lines(f"wiring of experiment {e['exp_id']} \"{e['exp']['name']}\"", e["wiring"])
    sys.exit(1 if any(level == "fail" for level, _ in e["wiring"]) else 0)


def segment_plan(e: dict, variant: str, args) -> list[str]:
    """With --by TRAIT: the segments to keep on control (the shipped variant is credibly worse there), printed with
    every segment's verdict, plus any a person names with --keep-control."""
    keep = list(args.keep_control or [])
    if keep and not args.by:
        sys.exit("--keep-control needs --by TRAIT")
    if not args.by:
        return keep
    import psycopg

    s, exp = e["s"], e["exp"]
    start = ts(exp["started_at"])
    with psycopg.connect(s["MARSHAL_WAREHOUSE_DSN"]) as conn:
        seg = read_stats(conn, e["env_key"], exp["feature"]["name"], start, datetime.now(start.tzinfo), [e["steer"]],
                         s.get("MARSHAL_EVENTS_TABLE", FLAGSMITH_DATABASE_TABLE), "first", args.by)[1][e["steer"].id]
    verdicts = segment_verdicts(seg, variant)
    print(f"{variant} by {args.by} (each segment judged at alpha / {len(verdicts)}):")
    for value, x in verdicts.items():
        if not value:
            continue  # identities without the trait follow the overall decision
        if x and x.state == "loser" and value not in keep:
            keep.append(value)
        print(f"  {value}: " + (f"lift {x.lift:+.1%} [{x.low:+.1%}, {x.high:+.1%}], {x.state}" if x else "no data")
              + (" -> keeps control" if value in keep else ""))
    return keep


def ship(args):
    """Complete the experiment in Flagsmith with a rollout decision: Flagsmith then serves that variant (or control) to
    everyone from the environment default and removes the experiment's rollout override."""
    e = evidence(args.env)
    label, variant, reasons = e["gate"]
    exp, keys = e["exp"], {o["key"]: o["id"] for o in e["exp"]["feature"]["multivariate_options"]}
    if args.variant:
        variant, why = args.variant, f"chosen by a person (--variant); the gate says {label}"
    elif variant:
        why = f"the gate says {label}: " + "; ".join(reasons)
    else:
        print_lines(f"not shipping: the gate says {label}", [("why", r) for r in reasons])
        sys.exit("pass --variant KEY (or control) to decide yourself")
    if variant != CONTROL and variant not in keys:
        sys.exit(f"{variant!r} is no variant of this experiment ({', '.join([CONTROL, *keys])})")
    if exp["status"] not in ("running", "paused"):
        sys.exit(f"experiment is {exp['status']}, nothing to ship")
    body = ({"rollout_decision": "control"} if variant == CONTROL else
            {"rollout_decision": "variant", "rollout_variant": keys[variant]})
    path = f"/environments/{e['env_key']}/experiments/{e['exp_id']}/complete/"
    keep = segment_plan(e, variant, args) if variant != CONTROL else []
    print(f"ship {variant}: {why}")
    print(f"POST {path} {json.dumps(body)}")
    print(f"  Flagsmith completes \"{exp['name']}\" and serves {variant} to everyone on {exp['feature']['name']}"
          + (f", except {args.by} = {', '.join(keep)} (kept on control)" if keep else ""))
    steps = {value: keep_control_requests(e["api"], e["env_key"], exp, args.by, value) for value in keep}
    for value, (requests, _) in steps.items():
        for what, _, path_, body_ in requests:
            print(f"  {args.by} = {value}: {what}" + (f" POST {path_} {json.dumps(body_)}" if path_ else
                                                       " PATCH the override: every variant weight 0"))
    if not args.yes:
        return print("dry run: nothing sent. Run again with --yes to ship it.")
    e["api"].post(path, body)
    for value, (requests, _) in steps.items():
        apply_keep_control(e["api"], requests)
    if keep:  # ask Flagsmith what a brand-new identity in each kept segment, and one outside them, is now served
        feature, stamp = exp["feature"]["name"], datetime.now().strftime("%H%M%S")
        for value, (_, control_value) in steps.items():
            got = served_value(e["api"], e["env_key"], feature, f"marshal-check-{value}-{stamp}", {args.by: value})
            print(f"checked: a new identity with {args.by} = {value} is served {got!r}"
                  + (" (control) ok" if got == control_value else f", NOT control {control_value!r}"))
        got = served_value(e["api"], e["env_key"], feature, f"marshal-check-other-{stamp}", {})
        print(f"checked: a new identity outside those segments is served {got!r}")
    why += f"; {args.by} = {', '.join(keep)} kept on control" if keep else ""
    record = {"at": datetime.now().isoformat(timespec="seconds"), "decision": f"shipped {variant}", "why": why}
    Path(".marshal").mkdir(exist_ok=True)
    with open(".marshal/decisions.jsonl", "a") as f:
        f.write(json.dumps(record) + chr(10))
    print(f"shipped: experiment completed, {variant} now served to everyone"
          + (f" except {args.by} = {', '.join(keep)}" if keep else ""))
    url = args.notify or e["s"].get("MARSHAL_NOTIFY_URL")
    if url:
        notify(url, f"Marshal, experiment \"{exp['name']}\": shipped {variant} ({why})")
