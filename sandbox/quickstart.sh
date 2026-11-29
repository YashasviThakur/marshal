#!/bin/sh
# Marshal, start to finish, with one command from a fresh clone: self-hosted Flagsmith 2.295.2 with Experimentation,
# a 50/50 experiment on simulated shoppers, Marshal's dashboard, and Marshal steering the split after every round.
# Needs Docker (with Compose) and uv. Safe to run again.
#   sh sandbox/quickstart.sh [rounds] [users-per-round]          (default 6 rounds of 1500)
set -e
cd "$(dirname "$0")/.."
command -v docker > /dev/null || { echo "Marshal's quickstart needs Docker: https://docs.docker.com/get-docker/"; exit 1; }
command -v uv > /dev/null || { echo "Marshal's quickstart needs uv: https://docs.astral.sh/uv/"; exit 1; }

echo "1/5 Python environment"
[ -d .venv ] || uv venv -q --python 3.12 .venv
if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; else PY=.venv/bin/python; fi
uv pip install -q --python "$PY" -r requirements.txt
export PY PYTHONIOENCODING=utf-8

echo "2/5 self-hosted Flagsmith with Experimentation (http://localhost:8100)"
docker compose -f sandbox/compose.yml up -d
i=0
until curl -sf -o /dev/null http://localhost:8100/api/v1/; do
  i=$((i + 1)); [ "$i" -gt 100 ] && { echo "Flagsmith did not answer on :8100 after 5 minutes"; exit 1; }
  sleep 3
done

echo "3/5 admin, organisation and API key (sandbox/.env), then a running 50/50 experiment"
[ -f sandbox/.env ] && grep -q FLAGSMITH_API_KEY sandbox/.env && grep -q MARSHAL_WAREHOUSE_DSN sandbox/.env || "$PY" sandbox/bootstrap.py
"$PY" sandbox/seed_experiment.py > /dev/null

echo "4/5 Marshal's dashboard: http://localhost:8765"
mkdir -p .marshal
if curl -sf -o /dev/null http://localhost:8765/; then
  echo "    (a dashboard is already running on :8765)"
else
  "$PY" -m marshal_ab serve > .marshal/serve.log 2>&1 &
fi

echo "5/5 traffic: ${1:-6} rounds of ${2:-1500} simulated shoppers through Flagsmith's SDK; Marshal acts after each"
sh sandbox/demo.sh "${1:-6}" "${2:-1500}"
git checkout -q simulator/sim.toml 2> /dev/null || true  # seeding writes this run's environment key into it

echo
echo "Marshal's verdict (marshal gate, the same exit code CI gets):"
"$PY" -m marshal_ab gate || true
echo
echo "Dashboard: http://localhost:8765   Flagsmith: http://localhost:8100 (login in sandbox/.env)"
echo "Next: python -m marshal_ab ship --by device   (a dry run; add --yes to ship)"
