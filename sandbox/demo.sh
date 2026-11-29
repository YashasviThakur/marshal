#!/bin/sh
# The demo, start to finish: a fresh 50/50 experiment, then rounds of simulated traffic. After each round Marshal
# measures, decides and moves the split. Watch it on http://localhost:8765 (python -m marshal_ab serve).
# Run from the repo root.  sh sandbox/demo.sh [rounds] [users-per-round] [guardrail]
# REPLAY=1 also records each round into docs/replay.json, so the replay page can play the run back.
# With a third argument "guardrail" the treatment also inflates a checkout_error metric, and Marshal must halt on it
# (ON_BREACH=protect: move traffic off the treatment instead).
export UV_CACHE_DIR=E:/uv-cache PYTHONIOENCODING=utf-8
ROUNDS=${1:-6}; USERS=${2:-1000}; G=""; H=""; [ "$3" = guardrail ] && G="--guardrail" && H="--health"  # --health: Flagsmith shows the feature Unhealthy while Marshal holds
if [ -z "$PY" ]; then if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; else PY=.venv/bin/python; fi; fi  # Windows or Linux/macOS venv
$PY sandbox/seed_experiment.py --reset $G > /dev/null && mkdir -p .marshal && rm -f .marshal/decisions.jsonl
echo "fresh experiment, 50/50"
[ -n "$REPLAY" ] && rm -f docs/replay.json  # REPLAY=1: record every round into docs/replay.json for the replay page
for i in $(seq 1 "$ROUNDS"); do
  uv run simulator/sim.py --mode ab --transport sdk --users "$USERS" --prefix "d${i}_" --seed "$i" $G > /dev/null
  $PY -m marshal_ab run --mode act $H --on-breach "${ON_BREACH:-hold}" | $PY -c "import sys,json; r=json.loads(sys.stdin.read()); print('round $i:', {k: round(v*100) for k,v in r['current'].items()}, '->', r['decision'], '| P(best)', {k: round(v,2) for k,v in r.get('chance_best',{}).items()})"
  [ -n "$REPLAY" ] && $PY -m marshal_ab snapshot --frame > /dev/null
done
$PY -m marshal_ab segments device
