import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from marshal_ab.bench import one_run, plan  # noqa: E402


class Bench(unittest.TestCase):
    def test_marshal_earns_more_and_never_invents_a_winner(self):
        rng = random.Random(3)
        runs = {p: [one_run(p, 0.042, 0.5, 8, 2500, rng) for _ in range(60)] for p in ("fixed", "marshal")}
        mean = lambda p: sum(r["conversions"] for r in runs[p]) / len(runs[p])
        self.assertGreater(mean("marshal"), mean("fixed"))  # a real +50% effect: more users on the winner
        aa = [one_run("marshal", 0.042, 0.0, 8, 2500, rng) for _ in range(150)]
        self.assertLess(sum(r["ever"] for r in aa) / len(aa), 0.05)  # no effect: at most 5% called a winner at any look


    def test_a_called_winner_stays_called(self):
        rng = random.Random(5)
        for _ in range(40):
            r = one_run("marshal", 0.042, 0.2, 8, 2500, rng)
            if r["ever"]:  # the running interval: once a winner, still a winner at the end
                self.assertTrue(r["end"])

    def test_plan_reports_each_lift_and_the_smallest_it_can_call(self):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        out = io.StringIO()
        with redirect_stdout(out):
            plan(SimpleNamespace(baseline=0.042, per_day=2500, lift=[0.05, 0.5], days=7, runs=12, seed=2, env=None))
        text = out.getvalue()
        self.assertIn("| +50% | 100% |", text)  # a +50% lift at 2,500 a day is called within a week every time
        self.assertIn("| +5% |", text)
        self.assertIn("calls in 80% of runs within 7 days: +50%", text)

if __name__ == "__main__":
    unittest.main()
