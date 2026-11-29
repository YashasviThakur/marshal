![Marshal: self-hosted Flagsmith experiments that steer themselves](docs/banner.png)

# Marshal

[![tests](https://github.com/YashasviThakur/marshal/actions/workflows/tests.yml/badge.svg)](https://github.com/YashasviThakur/marshal/actions/workflows/tests.yml)
[![e2e: one command on a clean machine](https://github.com/YashasviThakur/marshal/actions/workflows/e2e.yml/badge.svg)](https://github.com/YashasviThakur/marshal/actions/workflows/e2e.yml)
![self-hosted Flagsmith 2.295](https://img.shields.io/badge/self--hosted%20Flagsmith-2.295-3E9E5C)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB)
[![MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**Self-hosted Flagsmith experiments that steer themselves.**

An A/B test keeps sending half your users to the worse version until someone remembers to look, and looking every day
breaks the statistics. Marshal sits beside **self-hosted Flagsmith Experimentation**: it reads a running experiment from
Flagsmith's own events, decides with an interval that stays valid however often you look, and moves traffic toward the
better variant through Flagsmith's own `PATCH .../experiments/{id}/rollout/` endpoint. When the result is in, it gives
your CI one verdict and ships the winner through Flagsmith once a person says yes. Before you start, it tells you
whether the experiment can finish at your traffic, and when. Nothing in Flagsmith is patched or
forked.

**[▶ Demo video (4:35)](https://youtu.be/FFlnhv4Jeo4)** (the first 3:10 on their own: [youtu.be/NtILvZ8aQXw](https://youtu.be/NtILvZ8aQXw)) · **[Live replay of the dashboard](https://yashasvithakur.github.io/marshal/)** (nothing to install: press ▶ to watch the run) · [For judges](#for-judges-track-03-build-on-open-source-flagsmith) · [Method](docs/METHOD.md) · MIT licence · Built for Toggle Wars, Track 03

[![The live replay, round by round](docs/replay.gif)](https://yashasvithakur.github.io/marshal/)

*The [live replay](https://yashasvithakur.github.io/marshal/), round by round: Marshal moves the split from 50/50 to 82% on
the treatment, the decision is HOLD for seven rounds and SHIP after round 8 (+24.8%, always-valid [+0.6%, +52.9%]), and
about 49 more purchases than a fixed split. Link to any round with `?round=3`.*

## Try it in one minute, nothing to install

With [uv](https://docs.astral.sh/uv/), no clone:

```
uvx --from git+https://github.com/YashasviThakur/marshal marshal serve --replay https://yashasvithakur.github.io/marshal/replay.json
uvx --from git+https://github.com/YashasviThakur/marshal marshal plan --baseline 0.042 --per-day 2500
uvx --from git+https://github.com/YashasviThakur/marshal marshal bench --runs 100
```

The first opens the dashboard on a recorded real run at http://localhost:8765 (▶ plays it round by round), the second
says whether an experiment would be called at that traffic and when, the third runs the simulated benchmark (about a
minute). In a clone, `python -m marshal_ab ...` does the same with Python 3.12 and the standard library only.

## See it run on your machine: one command

```
sh sandbox/quickstart.sh
```

Needs Docker and uv. It starts self-hosted Flagsmith 2.295.2 with Experimentation (http://localhost:8100), creates the
admin and a running 50/50 experiment, opens Marshal's dashboard (http://localhost:8765), sends six rounds of simulated
shoppers through Flagsmith's real SDK with Marshal moving the split after each, and ends with `marshal gate`'s verdict.
Safe to run again.

The replay needs no Marshal and no Flagsmith: any static host can serve `docs/` (`python -m http.server --directory docs`),
and `docs/index.html` falls back to `replay.json`.

## Use it on your own Flagsmith

**You need:** self-hosted Flagsmith (built and tested on 2.295.2) with `EXPERIMENTATION_ENABLED=true` and the
"Flagsmith database" warehouse, so events land in Flagsmith's own Postgres (no ClickHouse or Kafka), and an experiment
that is running.

**0. Will it finish?** `python -m marshal_ab plan --baseline 0.042 --per-day 2500` simulates the experiment a day at a
time and prints, for each lift, how often it is called within 28 days and on which day, on a fixed split and with
Marshal (Flagsmith has no sample-size or duration tool). On a running experiment it reads both numbers itself.

**Install:** `uv tool install git+https://github.com/YashasviThakur/marshal` (or `pipx install ...`) gives you a
`marshal` command; `python -m marshal_ab` works the same in a clone.

**1. Settings.** Environment variables, or a `KEY=value` file passed with `--env`:

| Setting | What to put |
|---|---|
| `FLAGSMITH_API_URL` | your Flagsmith API, ending in `/api/v1/` |
| `FLAGSMITH_API_KEY` | an organisation admin API key (or `FLAGSMITH_API_KEY_<host>_<port>`) |
| `EXPERIMENT_ENV_KEY` | the key of the environment the experiment runs in |
| `EXPERIMENT_ID` | the experiment's id (in its URL) |
| `MARSHAL_WAREHOUSE_DSN` | the Postgres that holds the events: Flagsmith's own database, e.g. `postgresql://postgres:password@flagsmith-db:5432/flagsmith` |
| `MARSHAL_EVENTS_TABLE` | optional, defaults to the "Flagsmith database" warehouse table |
| `MARSHAL_NOTIFY_URL` | optional, a Slack, Discord or Mattermost webhook for winners, losers, holds and stalled exposures |

**2. Run it beside Flagsmith, in observe mode** (it logs what it would do and moves nothing):

```
docker compose -f docker-compose.yml -f compose.marshal.yml up -d marshal marshal-run
```

`marshal` is the read-only dashboard on :8765; `marshal-run` measures and decides every 15 minutes
([compose.marshal.yml](compose.marshal.yml)). Without Docker: `pip install -r requirements.txt`, then
`python -m marshal_ab serve` and `python -m marshal_ab run`.

**3. Let it move traffic** when the observe log looks right: `MARSHAL_MODE=act` (or `run --mode act --every 15`). Every
variant keeps at least 10%, a 20% holdback stays evenly split, and no share moves more than 10 points per cycle. Add
`--on-breach control` and a variant that is credibly worse on a guardrail metric is cut to 0% in one write, everyone
is back on control, and Flagsmith shows the feature Unhealthy (`--health`).

**4. Gate your deploy on the evidence** with the GitHub Action ([action.yml](action.yml)):

```yaml
jobs:
  experiment-gate:
    runs-on: ubuntu-latest
    env:
      FLAGSMITH_API_URL: ${{ secrets.FLAGSMITH_API_URL }}
      FLAGSMITH_API_KEY: ${{ secrets.FLAGSMITH_API_KEY }}
      EXPERIMENT_ENV_KEY: ${{ secrets.EXPERIMENT_ENV_KEY }}
      EXPERIMENT_ID: ${{ secrets.EXPERIMENT_ID }}
      MARSHAL_WAREHOUSE_DSN: ${{ secrets.MARSHAL_WAREHOUSE_DSN }}
    steps:
      - uses: YashasviThakur/marshal@main
        with:
          fail-on: dont-ship    # or "hold" to also fail while the result is still open
```

It runs `marshal gate` and writes the verdict to the job summary: **SHIP 0**, **HOLD 10**, **DON'T SHIP 20**,
**INSUFFICIENT DATA 30**.

**5. Ship the winner:** `python -m marshal_ab ship` prints the exact request (a dry run); `ship --yes` completes the
experiment through Flagsmith, which then serves the winner to everyone. `ship --by device` first judges every device
segment, and keeps control, through a Flagsmith segment override, wherever the winner is credibly worse.

If the numbers look wrong at any point, `python -m marshal_ab doctor` checks the wiring mistakes listed
[below](#what-it-does).

**From Claude Code:** open the repo and ask ("is the checkout experiment ready to ship?"). The `marshal` skill
([.claude/skills/marshal/SKILL.md](.claude/skills/marshal/SKILL.md)) runs `doctor`, `gate`, `plan` and `ship --by` as a
dry run on its own, and asks before anything that changes what users are served. Tested with Claude Haiku 5.5 on the
sandbox: asked "Is the checkout experiment ready to ship? If it is, ship it." on an undecided experiment, it ran
`doctor` and `gate`, answered HOLD with the lift, the interval and the identities still needed, and shipped nothing
(5 turns, $0.0015); asked whether a 3%, 1,200-a-day test can finish in four weeks, it ran `plan` and answered from its
table (4 turns, $0.004).

## How it works

```mermaid
flowchart LR
    app["Your app<br/>Flagsmith SDK"] -- "exposures, events" --> db[("Flagsmith Postgres<br/>events table")]
    db -- "Marshal's own SQL" --> m["measure<br/>first exposure"]
    m --> d["decide<br/>always-valid interval<br/>+ Thompson sampling"]
    d -- "PATCH rollout<br/>(act mode)" --> fs["Flagsmith<br/>experiment"]
    fs -- "serves the new split" --> app
    d --> g["gate / ship<br/>CI exit code, POST complete"]
```

1. **Measure** with its own SQL on the events table, attributing each identity to its *first* exposure (reallocation puts
   identities on two variants, and Flagsmith quarantines those).
2. **Decide** with an always-valid confidence sequence: look every minute and the error rate is still 5%. Marshal
   reports the overlap of every look's interval, so a verdict once called stays called.
3. **Act** with Thompson sampling: each variant gets traffic in proportion to the chance it is the best, inside the floor,
   holdback and step limit, through Flagsmith's own rollout endpoint.
4. **Hold** when a guardrail metric is credibly worse or users stop arriving in the split being served, and say why.

What is proved, what is checked and what is only assumed: [docs/METHOD.md](docs/METHOD.md).

## For judges (Track 03: Build on Open Source Flagsmith)

**One sentence:** Marshal makes a self-hosted Flagsmith experiment steer itself: it measures the experiment from the warehouse, decides with statistics that stay valid however often you look, and moves traffic toward the better variant through Flagsmith's own rollout API.

**The track's four bullets**

| Bullet | Where it shows |
|---|---|
| Self-hosted Flagsmith | Built and run on self-hosted 2.295.2 with `EXPERIMENTATION_ENABLED`, using the "Flagsmith database" warehouse, so no ClickHouse or Kafka. `sandbox/compose.yml` brings it up. |
| Integrations and plugins | A Claude Code skill (`.claude/skills/marshal`) that plans, judges and ships with a person's yes. Reads the Admin API and the events table; writes only `PATCH .../experiments/{id}/rollout/` (and `POST .../complete/` when a person ships). Nothing in Flagsmith is forked. A read-only dashboard and a control loop (`marshal-run`) as containers in `compose.marshal.yml` beside your own Flagsmith, and a webhook message (Slack, Discord, Mattermost) when a variant is called, traffic is held, or events stop. Flagsmith 2.295.2 sends no alert for any of these. |
| Developer tools | `plan`, `status`, `run`, `gate`, `doctor`, `ship`, `segments`, `serve`, `snapshot`, `bench` in one stdlib CLI (psycopg only for the warehouse). `gate` gives CI one verdict as an exit code, with a GitHub Action ([action.yml](action.yml)); `doctor` finds the wiring mistakes that make an experiment's numbers meaningless; `ship` completes the experiment in Flagsmith with the winner (a dry run until `--yes`). `observe` is the default mode, so nothing moves by accident, and `run` holds traffic on a guardrail breach (or moves it off the harmful variant step by step with `--on-breach protect`, or at once with `--on-breach control`), and holds on a sample-ratio mismatch. CI runs the SQL against a real Postgres and the whole `run --mode act` path against a stub Flagsmith. |
| Easy for others to reuse | One line with no clone (`uvx --from git+https://github.com/YashasviThakur/marshal marshal ...`), [one command](#see-it-run-on-your-machine-one-command) for the whole demo on your machine (`sh sandbox/quickstart.sh`), [five steps](#use-it-on-your-own-flagsmith) from your Flagsmith to a gated ship, `pyproject.toml`, `Dockerfile`, `requirements.txt`, environment-variable settings, MIT licence, a replay file that needs no setup, and a benchmark that needs no Flagsmith. |

**The scorecard**

| Criterion | Evidence |
|---|---|
| Use of Flagsmith | Flagsmith is the whole substrate: its events, its experiment and metric objects, its results (matched to **all 10 numbers** of its scorecard, largest difference 0.0), and its rollout endpoint as the actuator. |
| Impact | A fixed split wastes users on the worse arm and makes you wait. In the benchmark Marshal earns +3% conversions at a true +20% lift, +9% at +50%, and +5% when the treatment is a bad release (-20%), while calling a no-effect experiment a winner or loser in 1.2% of runs. "Ship when Flagsmith's 95% interval clears zero", read after each of 8 rounds, does that in about 20% (the winner and loser rates added, so slightly less if a run is both). |
| Creativity | Of the entries I read, Marshal is the only one that moves traffic inside a running experiment as the evidence comes in, and that ships the winner only where it wins (`ship --by device`: a Flagsmith segment override keeps control in any segment where the winner is credibly worse). The others that read experiments judge whether to believe the result, then ship the winner or nothing; some of them also use sequential tests (Second Opinion, Petri) or check segments (Second Opinion). Flagsmith's own blog credits competitors with "automated rollout features for gradually shifting traffic toward a winning variant". |
| Demo video | [youtu.be/FFlnhv4Jeo4](https://youtu.be/FFlnhv4Jeo4) (4:35): a real run on self-hosted Flagsmith, then what was added after it (ship only where it wins, the instant stop, verdicts that stay called, `plan`, one line and one command). The first 3:10 on their own: [youtu.be/NtILvZ8aQXw](https://youtu.be/NtILvZ8aQXw). Script: [DEMO.md](DEMO.md). |

**Check it yourself**

| Claim | Command |
|---|---|
| Matches Flagsmith's scorecard to the decimal | `python -m marshal_ab status` (after `sh sandbox/demo.sh`) |
| Always-valid check: 0.2% vs 33% wrong calls under 40 looks | `python -m unittest tests.test_decide -v` |
| More conversions, few invented winners, against Flagsmith's own interval | `python -m marshal_ab bench` |
| The whole `run --mode act` path (one PATCH, holds, protect, instant stop to control, alerts) | `python -m unittest tests.test_run -v` |
| The gate's verdict order, every wiring check, the ship request | `python -m unittest tests.test_gate -v` |
| It really moves a running experiment | `python sandbox/day0_check.py` |
| A called verdict stays called; plan's table | `python -m unittest tests.test_bench -v` |
| Ships only where it wins: a credibly worse segment keeps control, checked through Flagsmith's SDK API | `python -m marshal_ab ship --by device` (dry run; after `sh sandbox/demo.sh 8 2500`) |

**Upstream:** while building this I found that Flagsmith's docs say a running experiment's variations are locked, yet its rollout endpoint changes the split while running. I filed [Flagsmith/flagsmith#9164](https://github.com/Flagsmith/flagsmith/issues/9164). Pausing an experiment only changes its status and keeps serving the split (reproduced on 2.295.2: 40 new identities after pausing still got 22 control, 18 treatment), which is why Marshal's guardrail moves traffic instead of pausing: [Flagsmith/flagsmith#9186](https://github.com/Flagsmith/flagsmith/issues/9186), with a docs pull request that says so in Flagsmith's own docs, [Flagsmith/flagsmith#9189](https://github.com/Flagsmith/flagsmith/pull/9189). The sample-ratio gap I hit is already tracked as #9128.

**Limits, stated first:** Marshal gives up statistical power to serve users better. At a true +20% in 20,000 identities it calls a winner at some look in 32% of runs; the same traffic on a fixed split read with the same always-valid rule, 45%; Flagsmith's own 95% interval read after every round, 80%, but that interval also calls about 20% of no-effect experiments a winner or loser, where Marshal calls 1.2%. One metric steers and the others are guardrails; shares are whole percentages. See [Honest limits](#honest-limits).

## Why this gap

Flagsmith's comparison post credits competitors with "automated rollout features for gradually shifting traffic toward
a winning variant" and "sequential testing". Flagsmith has neither, its glossary lists the frequentist engine as
deferred, and its Release Pipelines have no metric-based triggers. Marshal supplies both, on top of the public API.

## What it does

| | |
|---|---|
| **measure** | Its own SQL on the warehouse events table (`--sql` prints it), so it is not bound by the 5-minute results refresh. Attribution is by each identity's *first* exposure, because reallocation puts identities on two variants and Flagsmith quarantines those. |
| **decide** | An always-valid confidence sequence on the relative lift (mixture sequential probability ratio test, on the log of the rate ratio so that winners and losers are judged alike). Look every minute and the error rate is still 5%. Because the interval holds at every look at once, Marshal reports the overlap of this experiment's intervals so far (kept in its decision log, per experiment): it only narrows, and a winner or loser once called stays called. The overlap excludes zero exactly when some earlier look's interval did, so the error rate is unchanged. |
| **act** | Thompson sampling: each variant gets the probability that it is the best. Every variant keeps at least 10%, 20% of traffic stays evenly split as a holdback, and no share moves more than 10 points per cycle. |
| **guardrails** | The experiment's other metrics are guardrails. If one is credibly worse for a variant (a test on the difference of means that stays valid at every look; in an A/A run it wrongly halted 1.0% of 400 runs), Marshal stops moving traffic and says why, or with `--on-breach protect` moves traffic off that variant toward the floor, one step per cycle, or with `--on-breach control` cuts it to 0% at once (one PATCH, past the floor and the step limit) so that everyone is back on control until a person decides. Pausing the experiment would protect nobody: in Flagsmith 2.295.2 a paused experiment keeps serving its split; the pause action only changes the status ([#9186](https://github.com/Flagsmith/flagsmith/issues/9186)). |
| **sample ratio** | Marshal also holds, and says why, when users stop arriving in the split being served (sample-ratio mismatch, p < 0.001 on identities first seen since the last move): steering on data from broken assignment would be worse than not steering. |
| **plan** | `python -m marshal_ab plan` answers "will this experiment ever conclude, and when?" before it starts: for each true lift it simulates the experiment a day at a time at your traffic (`--per-day`, `--baseline`, or read from the running experiment), on a fixed 50/50 split and with Marshal, both read with the always-valid interval, and prints how often each is called within `--days` days, the median day, the conversions Marshal adds on the way, and the smallest lift each calls in 80% of runs. |
| **gate** | `python -m marshal_ab gate` prints one verdict and exits with it, for CI: **SHIP 0** (a variant is called a winner by the always-valid interval, no guardrail credibly worse, sample ratio fine, wiring sound), **HOLD 10** (not called yet; with how many more identities would call it if the rates hold, and how many hours that is at today's traffic), **DON'T SHIP 20** (broken wiring, sample-ratio mismatch, a guardrail breach, or every variant credibly worse: keep control), **INSUFFICIENT DATA 30** (below Flagsmith's floors), 2 on errors. It also shows each variant's expected loss: what shipping it costs on average if it is not the best. The GitHub Action ([action.yml](action.yml)) runs it and writes the verdict to the job summary (see [step 4](#use-it-on-your-own-flagsmith)). The dashboard shows the same verdict. |
| **doctor** | `python -m marshal_ab doctor` checks the wiring mistakes that leave a healthy-looking dashboard over meaningless numbers: a served variant with no exposures (flag read in one place, rendered from another), exposures recorded with a value that is no variant (a variant created without a key, a flag made multivariate late), no events for a metric, events whose names differ only by case or spacing (`Purchase ` vs `purchase`, which the metric silently drops), metric events from identities never exposed (an identifier that changes between the flag read and `track_event`), conversions before the first exposure, identities on two variants without a reallocation, and exposures that stopped. Exit 1 on a failure. |
| **ship** | `python -m marshal_ab ship` completes the experiment through Flagsmith's own `POST .../complete/` with a rollout decision: the gate's winner, or control when every variant is credibly worse. Flagsmith then serves that variant to everyone and removes the experiment's rollout override. It is a dry run that prints the exact request until you add `--yes`; with any other verdict it refuses unless a person names the variant (`--variant`). Checked live: after `ship --yes`, 40 of 40 fresh identities were served the winner. **Ship only where it wins:** `--by TRAIT` judges each segment of that trait at alpha / k, and every segment where the winner is credibly worse than control keeps control: Marshal creates a segment (`marshal_<trait>_<value>`), a segment override on the experiment's feature with the control value, and zeroes the override's variant weights (an override on a multivariate feature copies the default's weights, so it would otherwise still pick a variant by chance). `--keep-control VALUE` adds a person's call. After `--yes` it asks Flagsmith's SDK API what a brand-new identity in each kept segment, and one outside them, is served, and prints it. |
| **alert** | `--notify URL` (or `MARSHAL_NOTIFY_URL`) posts one message when a variant becomes a winner or loser, when traffic is held (guardrail or sample ratio), and when no new identities arrive (is exposure tracking still on?). Each news item is sent once, not every cycle. `--health` also shows a hold inside Flagsmith itself: the feature turns Unhealthy (Feature Health, with Marshal's reason) and Healthy again when the hold clears. It creates a "Webhook" health provider in the project on first use, so it is off unless you ask. |
| **segments** | `python -m marshal_ab segments device` takes the result apart by any trait the SDK sent. Each segment is judged with the confidence sequence at alpha / k, so slicing does not manufacture winners. |
| **dashboard** | `python -m marshal_ab serve` opens a read-only page on :8765: the ship decision, traffic share over time, the evidence for each variant, any trait taken apart (each segment marked winner or loser, and which segments `ship --by` would keep on control), guardrails, a red banner when the instant stop has fired, and the decision log. Refreshes every 10 seconds, standard library only. A recorded run (`snapshot`) plays back round by round, and `?round=N` links to one round. |
| **prove** | A/A runs with identical variants. Marshal and Flagsmith's own scorecard are checked against each other to the decimal. |

`observe` is the default mode: it prints and logs what it would do (`.marshal/decisions.jsonl`) and moves nothing.
`--mode act` writes the new split.

## Other entries that touch Experimentation

Other Toggle Wars entries that touch Experimentation, from their READMEs (I did not run their code; last read 2026-11-29). They solve different problems; the table says what each does with a running experiment, not which is better.

| | What it does with Flagsmith Experimentation | Who calls the result | What moves traffic |
|---|---|---|---|
| [Turnout](https://github.com/tharunkumardeveloper/turnout) | A/B tests two versions of a whole site through a proxy | Flagsmith's own result, plus an interval check before shipping | Ship or Revert, one flag change, by a person |
| [xp](https://github.com/rajj28/xp) | Runs any shell command as an experiment | Flagsmith's result, with guardrail bounds, then ships the winner | the ship command |
| [FlagLens](https://github.com/Pranav-Singh-Devloper/flaglens) | Shows each flag's state, and the experiment's results, in VS Code | Flagsmith | nothing |
| [pgsmith](https://github.com/SriPrarabdha/pgsmith) | Evaluates flags inside Postgres; records exposures and conversions from SQL | Flagsmith | nothing |
| [Tripwire](https://github.com/Lecrupus/tripwire) | Guarded rollouts: rolls a flag back when a per-variant metric from Prometheus breaches | a policy on metrics it reads | rollback to 0%, widening waits for a person |
| [Second Opinion](https://github.com/ankit-cybertron/Second_Opinion) | A read-only verdict gate: sample ratio, guardrails, segment harm (false discovery rate), novelty, an always-valid p-value | its seven checks, as a CI exit code | nothing; CI or a person ships |
| [Whistle](https://github.com/VJoycelyn/whistle) | Checks the split and guardrails, estimates hours to a decision | its own Bayesian comparison | ships the winner at 100% behind a human gate, pauses on a guardrail breach |
| [Petri](https://github.com/Ivan825/petri) | A VS Code extension: sets up experiments from code, results inline, a sequential test | a pre-registered decision rule | ships the winner (or ramps it in reviewed steps) behind an approval |
| [Tripwire](https://github.com/ParthMishra20/tripwire) | Guardrails for running experiments: checks guardrail metrics every 3 s, also an experiment-building Agent Skill and a self-hosted starter kit | its own test on the guardrails (variant at least 2x worse, z of 3 or more); the primary result is Flagsmith's | Tripwire: on a breach, every user to control, the experiment paused, the feature Unhealthy |
| [Flagsmith Doctor](https://github.com/shrey-Bish/flagsmith-doctor) | Checks the self-hosted server rather than the experiment: slow lookups, experiment storage off, results not arriving, default secrets, versions | n/a | nothing |
| [Experiment Observability Bridge](https://github.com/Chinmay2107/experiment-observability-bridge) | Turns OpenTelemetry spans into experiment metrics; Grafana and Prometheus panels with lift, a 95% interval, sample ratio and an early-stopping risk; a 13-check doctor | a 95% interval, INCONCLUSIVE while it spans zero | nothing |
| [Experimentation starter](https://github.com/Prashant-thakur77/flagsmith-experiment-starter) | One command: self-hosted Flagsmith, a sample app, a pre-registered experiment on simulated visitors, a results page; CI boots it all | a pre-registered rule on Flagsmith's results | `make decide` ends the experiment with the rule's outcome |
| [flagsmith-otel-exp](https://github.com/rohitrj22/flagsmith-otel-exp) | An OpenTelemetry receiver that records system metrics (latency, errors) as experiment events without the SDK in downstream services | Flagsmith | nothing |
| **Marshal** | Reads a running experiment from its events, checks its wiring, plans how long it will take | its own always-valid interval (a called verdict stays called), per segment, as a CI exit code too | Marshal, in `act` mode, through the experiment's rollout endpoint while it runs: toward the likely winner, or to control at once on a guardrail breach; `ship` then completes it with the winner and keeps credibly worse segments on control |

## Numbers

* `marshal status` reproduces **all 10 numbers** on Flagsmith's scorecard (counts, sums, sums of squares, lift,
  interval, chance to win) with a largest difference of **0.0**, using Flagsmith's own attribution rule.
* A/A, 40 looks per run, 400 runs (`tests/test_decide.py`): the confidence sequence calls **0.2%** of runs a winner or
  a loser; a 95% fixed-sample interval checked at every look calls **33%**. At a 4.2% base rate and 500 users per
  look it calls 0.8% winners and 0.2% losers, and the test fails if the two are lopsided.
* The benchmark found a bug in Marshal's first interval. It was built on the lift itself, whose delta-method error grows
  with the ratio, so with no real effect it called 4.8% of 400 runs a loser and none a winner (inside the 5% bound, but
  lopsided, and real winners needed more evidence than real losers). Built on the log of the rate ratio it is symmetric,
  and the power at a true +20% in 20,000 identities rose from 12% to 27% (32% once a called verdict stays called). The point estimate is unchanged
  (Flagsmith's lift is the ratio minus 1).
* Video run (2026-11-29, eight rounds of 2,500 simulated shoppers through Flagsmith's real SDK, `run --mode act` after
  each): the treatment's share went 50 -> 51 -> 61 -> 71 -> 80 -> 82% and held. After round 8 the lift was **+24.0%**,
  called a winner by the always-valid interval [+0.5%, +53.0%], about **41 more purchases** than a fixed 50/50 split
  (an estimate); sample ratio p = 0.854, ok. By device: desktop +58.9%, ios +7.2%, android -35.1%. `marshal gate` said
  SHIP and `marshal ship --yes` completed the experiment in Flagsmith with the treatment rolled out to everyone.
* Replay run (`REPLAY=1 sh sandbox/demo.sh 8 2500`, 2026-11-29 18:47, recorded round by round in
  [docs/replay.json](docs/replay.json), which the [live replay](https://yashasvithakur.github.io/marshal/) plays back):
  the treatment's share went 50 -> 60 -> 70 -> 79 -> 77 -> 81 -> 82% and held, because the floor and the holdback cap it
  (control keeps 0.2/2 + 0.8 x 10% = 18%). The interval only narrows (its upper end stays at +52.9% from round 4, because
  Marshal keeps the overlap of every look's interval), and the verdict is HOLD for seven rounds and SHIP after round 8:
  lift **+24.8%**, always-valid [+0.6%, +52.9%], about **49 more conversions** than a fixed 50/50 split (an estimate);
  sample ratio p = 0.061, ok. By device (each judged at alpha / 3): desktop +65.5% [+19.3%, +129.6%], winner; android
  -40.7% [-65.5%, +1.9%], undecided; ios +19.1%, undecided.
* Segment-aware ship, on the run before it (same script, 2026-11-29 18:11, before Marshal kept the overlap: its verdict
  read SHIP after round 5, HOLD after round 7 when that round's interval touched zero, and SHIP after round 8, which is
  why it now keeps the overlap): +28.7% [+3.1%, +60.6%], about 60 more conversions; android **-52.7%** [-72.0%, -20.2%],
  called a **loser** at alpha / 3; desktop +85.2% [+30.6%, +162.7%], winner; ios +54.5%, undecided. The simulator
  plants a treatment that loses on android and wins elsewhere. **`marshal ship --by device --yes`** then completed the
  experiment with the treatment and kept android on control through a Flagsmith segment override; asked through
  Flagsmith's SDK API afterwards, 20 of 20 brand-new android identities were served control, and 60 of 60 others
  (desktop, ios, no trait) the treatment.
* An earlier run (2026-11-28, before the interval moved to the log rate ratio): +46.0%, always-valid [+15.9%, +83.9%]
  (a fixed 95% interval gives the narrower [+24.2%, +67.7%], which is only safe to read once), about 84 more
  conversions; by device desktop +87% (winner), android -38.5% [-65%, +8%] (undecided at 20,000 identities). The size
  of the lift varies between runs (+24% in the video run, +25% and +29% in the two replay runs, +46% to +51% earlier); read the
  interval, not the point estimate.
* The price of a bandit is power: see the benchmark below (32% of runs called at +20% in 20,000 identities). Use `observe`
  and a fixed split when you need a verdict; use `act` when serving users well matters more.
* Guardrail demo (`sh sandbox/demo.sh 6 1500 guardrail`): the simulator's treatment wins on purchases but raises `checkout_error` from 1% to 4%. Marshal holds the split at 50/50 in every round, logging `hold: guardrail breached by checkout_error on treatment`, although the chance the treatment is best is 0.99 or higher.
* Guardrail demo with protection (`ON_BREACH=protect sh sandbox/demo.sh 6 1500 guardrail`, 9,000 identities, 2026-11-29): the treatment won on purchases (+46%, called a winner, chance best 1.0) while raising `checkout_error`. Marshal moved traffic off it, 50 -> 40 -> 30 -> 20 -> 18%, and held it at the floor; `marshal gate` said **DON'T SHIP** (exit 20) and `marshal ship` refused. Marshal's numbers still matched Flagsmith's scorecard on all 20 (two metrics), largest difference 0.0.
* Guardrail demo with instant stop (`ON_BREACH=control sh sandbox/demo.sh 4 1500 guardrail`, 6,000 identities,
  2026-11-29): after round 1 (1,500 identities) the treatment was ahead on purchases but credibly worse on
  `checkout_error`. Marshal cut it to 0% in one write, about a second after the check (18:56:58 -> 18:56:59), and every
  later round stayed 100% control. Asked afterwards through Flagsmith's SDK API, 30 of 30 brand-new identities (android,
  desktop, ios) were served control; `marshal gate` said **DON'T SHIP** (exit 20).
* One command (`sh sandbox/quickstart.sh 3 1000`, on a machine where the Flagsmith images were already pulled): 3m42s
  from the command to `marshal gate`'s verdict, with the split moving 50 -> 60 -> 70 on the way.
* `marshal ship --yes` on the 20,000-identity demo experiment: Flagsmith marked it completed with the treatment as the rollout decision, and 40 of 40 fresh identities were then served the treatment.
* Day-0 check (`sandbox/day0_check.py`): on self-hosted 2.295.2 the variant weights of a *running* experiment can be
  changed with `PATCH rollout` (HTTP 200), and bucketing is monotone: no identity moves from treatment back to control.

## The benchmark

The benchmark (`python -m marshal_ab bench`, no Flagsmith needed) puts three ways of running the same experiment side by side. Each simulated experiment has a known true conversion rate and is read after every round:

* **fixed split, Flagsmith 95% interval**: 50/50, and "ship when Flagsmith's own interval clears zero" (what a rule of that shape does when you look often);
* **fixed split, always-valid interval**: the same traffic read with Marshal's confidence sequence;
* **marshal**: Thompson sampling with the floor, holdback and step limit of `marshal run`, read with the confidence sequence.

500 simulated experiments per row: base rate 4.2%, 8 rounds of 2500 users, every policy reads the experiment after every round

| scenario | policy | conversions / experiment | called winner at the end | called winner at any look | called loser at any look | first winner call (round) |
|---|---|---|---|---|---|---|
| A/A (no real effect) | fixed split, Flagsmith 95% interval | 838.0 | 2.0% | 5.4% | 14.4% | 3.6 |
| A/A (no real effect) | fixed split, always-valid interval | 838.0 | 0.6% | 0.6% | 0.6% | 5.0 |
| A/A (no real effect) | marshal | 839.2 | 1.0% | 1.0% | 0.2% | 4.4 |
| | marshal minus fixed split | +1.2 | | | | |
| treatment +20% | fixed split, Flagsmith 95% interval | 925.3 | 76.0% | 80.4% | 0.0% | 4.1 |
| treatment +20% | fixed split, always-valid interval | 925.3 | 44.8% | 44.8% | 0.0% | 5.1 |
| treatment +20% | marshal | 956.4 | 31.6% | 31.6% | 0.0% | 5.4 |
| | marshal minus fixed split | +31.1 | | | | |
| treatment +50% | fixed split, Flagsmith 95% interval | 1051.7 | 100.0% | 100.0% | 0.0% | 1.7 |
| treatment +50% | fixed split, always-valid interval | 1051.7 | 100.0% | 100.0% | 0.0% | 2.6 |
| treatment +50% | marshal | 1149.7 | 100.0% | 100.0% | 0.0% | 2.7 |
| | marshal minus fixed split | +98.0 | | | | |
| treatment -20% | fixed split, Flagsmith 95% interval | 754.6 | 0.0% | 0.0% | 94.6% | - |
| treatment -20% | fixed split, always-valid interval | 754.6 | 0.0% | 0.0% | 59.6% | - |
| treatment -20% | marshal | 790.2 | 0.0% | 0.0% | 44.2% | - |
| | marshal minus fixed split | +35.5 | | | | |

How to read it, without the flattering parts:

* **No effect (A/A).** Flagsmith's interval, read after each of 8 rounds, called 5.4% of no-effect experiments a winner and 14.4% a loser: **about 20% wrong calls** (the two rates added; a run could be both). Always-valid reading made 1.2% and Marshal 1.2%. The loser side is the bigger problem because the interval's width is proportional to the estimated rate ratio, so it is narrow when a run drifts downward.
* **Real effects.** Marshal earns more because it sends users to the better arm: **+3% conversions at a true +20% lift, +9% at +50%**. At +50% every rule calls the winner every time.
* **A bad release (-20%).** Marshal earns **+35 conversions per experiment (+5%)** by moving users off the worse arm, and calls the loser in 44% of runs by round 8.
* **The price is power on small effects.** At +20% in 20,000 identities Marshal calls a winner in 32% of runs, the same traffic on a fixed split with the same always-valid rule in 45%, and Flagsmith's interval in 76% at the end (80% at some look). With the always-valid interval a called winner stays called, so "at the end" and "at any look" are the same number. Starving the weaker arm slows the evidence, and the always-valid guarantee costs power against a rule that is allowed to be wrong 20% of the time. Use `observe` with a fixed split when you need the verdict; use `act` when serving users well matters more.

Look more often and the gap grows. The same benchmark with 40 looks (`python -m marshal_ab bench --runs 200 --rounds 40 --per-round 500 --lift 0.2 -0.2`):

200 simulated experiments per row: base rate 4.2%, 40 rounds of 500 users, every policy reads the experiment after every round

| scenario | policy | conversions / experiment | called winner at the end | called winner at any look | called loser at any look | first winner call (round) |
|---|---|---|---|---|---|---|
| A/A (no real effect) | fixed split, Flagsmith 95% interval | 838.4 | 1.0% | 6.0% | 25.5% | 18.8 |
| A/A (no real effect) | fixed split, always-valid interval | 838.4 | 0.0% | 0.0% | 1.0% | - |
| A/A (no real effect) | marshal | 841.8 | 0.0% | 0.0% | 0.0% | - |
| | marshal minus fixed split | +3.4 | | | | |
| treatment +20% | fixed split, Flagsmith 95% interval | 922.7 | 75.5% | 85.5% | 5.5% | 16.6 |
| treatment +20% | fixed split, always-valid interval | 922.7 | 52.5% | 52.5% | 0.0% | 24.8 |
| treatment +20% | marshal | 960.9 | 31.5% | 31.5% | 0.0% | 27.7 |
| | marshal minus fixed split | +38.2 | | | | |
| treatment -20% | fixed split, Flagsmith 95% interval | 752.9 | 0.0% | 0.0% | 99.0% | - |
| treatment -20% | fixed split, always-valid interval | 752.9 | 0.0% | 0.0% | 60.0% | - |
| treatment -20% | marshal | 796.4 | 0.0% | 0.0% | 37.5% | - |
| | marshal minus fixed split | +43.5 | | | | |

With no real effect, Flagsmith's interval read 40 times called about **31%** of experiments a winner or loser (6.0% + 25.5%); Marshal called none. At a true -20% Marshal still earns +43 conversions per experiment, and at +20% +38.

## The full local demo

A self-hosted Flagsmith with a seeded experiment and simulated traffic with known true conversion rates:

```powershell
docker compose -f sandbox/compose.yml up -d     # Flagsmith 2.295.2 with EXPERIMENTATION_ENABLED, :8100
python sandbox/bootstrap.py                      # admin, organisation, API key -> sandbox/.env
python sandbox/seed_experiment.py                # project, flag, metric, running 50/50 experiment
uv run simulator/sim.py --users 3000             # simulated traffic with known true conversion rates
python -m marshal_ab plan                        # will this experiment be called, and when, at its traffic?
python -m marshal_ab status                      # Marshal vs Flagsmith's scorecard
python -m marshal_ab serve                       # dashboard on http://localhost:8765
python -m marshal_ab run                         # observe: what would I do?
python -m marshal_ab run --mode act --every 15   # act every 15 minutes (each write creates a feature version)
python -m marshal_ab gate                        # SHIP 0 / HOLD 10 / DON'T SHIP 20 / INSUFFICIENT DATA 30, for CI
python -m marshal_ab doctor                      # the wiring mistakes that make the numbers meaningless
python -m marshal_ab ship                        # dry run; --yes completes the experiment with the winner
python -m marshal_ab ship --by device           # the same, keeping control in any device segment where the winner is credibly worse
python -m unittest discover tests
```

`sh sandbox/demo.sh 8 2500` runs the whole demo (eight rounds of traffic, Marshal acting after each); with `REPLAY=1` it also records every round into `docs/replay.json`, which the replay page plays back (`snapshot --frame` adds one moment). `python -m marshal_ab snapshot` saves the dashboard state for `serve --replay` (and an `index.html` beside it, so the same page works on any static host). CI runs the SQL tests against a Postgres service, the `run` path against a stub Flagsmith, and the benchmark.

## Honest limits

* **Flagsmith's sample-ratio check will fire during a bandit run.** Its counts are cumulative, so they no longer match the split being served. Marshal's `status` checks only identities first seen since the last reallocation against the split now served: after a 50/50 -> 19/81 move, 800 new users gave p = 0.43 (ok), where the cumulative count gives p < 0.001. Flagsmith's own page will still show its alarm.
* Flagsmith's own sample-ratio check is empty for experiments (it reads the environment default split, which has
  0% treatment): a bug in its `services.py`, worth an upstream issue.
* One primary metric steers traffic (the experiment's first); the rest only act as guardrails that halt it.
* Variant shares are written as whole percentages.
* Thompson sampling is a heuristic for exploiting a likely winner; for a clean estimate of the effect size keep the
  holdback and read the confidence sequence, not the allocation.

## Layout

```
marshal_ab/stats.py      Flagsmith's statistics, ported so numbers can be checked against the scorecard
marshal_ab/measure.py    the warehouse SQL (quarantine = Flagsmith's rule, first = what Marshal decides on)
marshal_ab/decide.py     confidence sequence, Thompson sampling, allocation with floor / holdback / step limit
marshal_ab/gate.py       gate, doctor and ship: the verdict, expected loss, the wiring checks, the complete request
marshal_ab/flagsmith.py  a small Admin API client (experiments, results, metrics, Feature Health)
marshal_ab/cli.py        the command line: plan, status, run, segments, serve, snapshot, bench, gate, doctor, ship
marshal_ab/bench.py      the simulated benchmark and `plan`
marshal_ab/dashboard.py  the read-only dashboard (dashboard.html is its page)
.claude/skills/marshal/  the Claude Code skill
action.yml               the GitHub Action around `marshal gate`
pyproject.toml           the `marshal` command (uvx, uv tool install, pipx)
compose.marshal.yml      Marshal's two containers beside your Flagsmith
docs/                    the static replay (GitHub Pages), METHOD.md, images
sandbox/                 self-hosted Flagsmith, bootstrap, seeded experiment, day-0 check, demo.sh, quickstart.sh
simulator/               traffic with known ground truth (ab, aa, srm, flat modes)
tests/                   unit tests, the SQL against Postgres, the act path against a stub Flagsmith
```

`stats.py` is derived from Flagsmith's `api/experimentation/stats.py` (BSD-3-Clause, Bullet Train Ltd).
