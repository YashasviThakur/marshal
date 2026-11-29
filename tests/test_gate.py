"""gate, doctor and ship without Flagsmith or Postgres: the verdict order, every wiring check, the decision helpers."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
from marshal_ab import gate  # noqa: E402
from marshal_ab.decide import Verdict, expected_loss, identities_to_decide  # noqa: E402
from marshal_ab.stats import VariantStats  # noqa: E402

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
SERVED = {"control": 0.5, "treatment": 0.5}


def raw(**over):
    r = {"values": {"control": 3000, "treatment": 3000}, "identities": 6000, "multi": 0, "last_exposure": NOW,
         "events": {"purchase": 250}, "metrics": {"purchase": {"unexposed": 0, "before": 0}}}
    return {**r, **over}


def levels(checks):
    return [level for level, _ in checks]


class Wiring(unittest.TestCase):
    def judge(self, reallocated=False, **over):
        return gate.judge_wiring(raw(**over), SERVED, ["purchase"], reallocated, NOW)

    def test_healthy(self):
        self.assertEqual(levels(self.judge()), ["ok", "ok"])

    def test_exposures_on_one_side_only(self):
        checks = self.judge(values={"control": 6000})
        self.assertEqual(checks[0][0], "fail")
        self.assertIn("no exposures on treatment", checks[0][1])

    def test_value_that_is_no_variant(self):
        checks = self.judge(values={"control": 3000, "treatment": 2000, "": 1000})
        self.assertIn(("fail"), levels(checks))
        self.assertTrue(any("value ''" in t for _, t in checks))

    def test_near_miss_event_name(self):
        checks = self.judge(events={"purchase": 100, "Purchase ": 150})
        self.assertTrue(any(level == "fail" and "'Purchase '" in t for level, t in checks))

    def test_metric_never_fires(self):
        checks = self.judge(events={}, metrics={})
        self.assertTrue(any(level == "fail" and "no 'purchase' events" in t for level, t in checks))

    def test_unstable_identifier_and_late_flag_read(self):
        checks = self.judge(metrics={"purchase": {"unexposed": 100, "before": 40}})
        self.assertEqual([lvl for lvl, t in checks if "purchase" in t], ["warn", "warn"])

    def test_two_variants_is_flicker_unless_marshal_moved_traffic(self):
        self.assertIn("warn", levels(self.judge(multi=300)))
        self.assertNotIn("warn", levels(self.judge(reallocated=True, multi=300)))

    def test_stale_exposures(self):
        self.assertIn("warn", levels(self.judge(last_exposure=NOW - timedelta(hours=3))))


class Verdicts(unittest.TestCase):
    win, lose, unsure = Verdict(0.3, 0.1, 0.5), Verdict(-0.3, -0.5, -0.1), Verdict(0.05, -0.1, 0.2)

    def test_order_broken_data_first_then_floors_then_harm_then_result(self):
        fail = [("fail", "no exposures on treatment")]
        self.assertEqual(gate.gate_verdict({"treatment": self.win}, True, [], 0.5, fail)[0], "DON'T SHIP")
        self.assertEqual(gate.gate_verdict({"treatment": self.win}, True, [], 0.0001, [])[0], "DON'T SHIP")
        self.assertEqual(gate.gate_verdict({"treatment": self.win}, False, [], None, [])[0], "INSUFFICIENT DATA")
        self.assertEqual(gate.gate_verdict({"treatment": self.win}, True, ["checkout_error on treatment"], 0.5, [])[0],
                         "DON'T SHIP")
        self.assertEqual(gate.gate_verdict({"treatment": self.win}, True, [], 0.5, [("warn", "x")])[:2],
                         ("SHIP", "treatment"))
        self.assertEqual(gate.gate_verdict({"treatment": self.lose}, True, [], 0.5, [])[:2], ("DON'T SHIP", "control"))
        self.assertEqual(gate.gate_verdict({"treatment": self.unsure}, True, [], 0.5, [])[:2], ("HOLD", None))
        self.assertEqual({k: gate.EXIT[k] for k in gate.EXIT}, {"SHIP": 0, "HOLD": 10, "DON'T SHIP": 20,
                                                               "INSUFFICIENT DATA": 30})


class Helpers(unittest.TestCase):
    def test_identities_to_decide(self):
        c, t = VariantStats(2000, 84, 84), VariantStats(2000, 101, 101)  # +20%, undecided at 4,000
        more = identities_to_decide(c, t)
        self.assertGreater(more, 0)
        k = 1 + more / 4000
        from marshal_ab.decide import confidence_sequence
        scaled = [VariantStats(a.n * k, a.sum * k, a.sum_squares * k) for a in (c, t)]
        self.assertEqual(confidence_sequence(*scaled).state, "winner")  # that many really is enough
        self.assertEqual(identities_to_decide(VariantStats(2000, 84, 84), VariantStats(2000, 200, 200)), 0)
        self.assertIsNone(identities_to_decide(VariantStats(2000, 84, 84), VariantStats(2000, 84, 84)))

    def test_expected_loss(self):
        import random
        arms = {"control": VariantStats(5000, 210, 210), "treatment": VariantStats(5000, 300, 300)}
        loss = expected_loss(arms, occurrence=True, rng=random.Random(1), draws=4000)
        self.assertLess(loss["treatment"], 0.0005)  # almost surely best: shipping it costs ~nothing
        self.assertAlmostEqual(loss["control"], 0.018, delta=0.003)  # about the 1.8-point gap


class Ship(unittest.TestCase):
    def evidence(self, label, variant):
        api = mock.MagicMock()
        exp = {"name": "Checkout", "status": "running",
               "feature": {"name": "checkout_button", "multivariate_options": [{"id": 9, "key": "treatment"}]}}
        return {"gate": (label, variant, ["because"]), "exp": exp, "api": api, "env_key": "env", "exp_id": "7", "s": {}}

    def ship(self, e, **kw):
        args = mock.Mock(**{"env": None, "yes": False, "variant": None, "notify": None, "by": None,
                            "keep_control": None, **kw})
        with mock.patch.object(gate, "evidence", lambda env: e), mock.patch("builtins.print"):
            gate.ship(args)
        return e["api"].post.call_args_list

    def test_dry_run_sends_nothing(self):
        self.assertEqual(self.ship(self.evidence("SHIP", "treatment")), [])

    def test_ships_the_winner_through_complete(self):
        with mock.patch.object(gate, "Path") as p:
            p.return_value.mkdir = lambda **k: None
            with mock.patch("builtins.open", mock.mock_open()):
                calls = self.ship(self.evidence("SHIP", "treatment"), yes=True)
        self.assertEqual(calls, [mock.call("/environments/env/experiments/7/complete/",
                                           {"rollout_decision": "variant", "rollout_variant": 9})])

    def test_refuses_without_a_decision(self):
        with self.assertRaises(SystemExit):
            self.ship(self.evidence("HOLD", None), yes=True)


    def test_keep_control_needs_a_trait(self):
        with self.assertRaises(SystemExit):
            self.ship(self.evidence("SHIP", "treatment"), keep_control=["android"])

    def test_a_kept_segment_gets_an_override_with_zero_weights(self):
        api = mock.MagicMock()
        api.get.side_effect = lambda path: {
            "/environments/env/": {"project": 3, "id": 11},
            "/features/featurestates/?environment=11&feature=5": {"results": [
                {"id": 1, "feature_segment": None, "identity": None, "enabled": False,
                 "feature_state_value": {"type": "unicode", "string_value": "Buy now"}},
                {"id": 2, "feature_segment": 18, "identity": None, "enabled": True, "feature_state_value": "x"}]},
            "/projects/3/segments/?page_size=999": {"results": []}}[path]
        api.post.side_effect = lambda path, body: {"/projects/3/segments/": {"id": 21},
                                                   "/features/feature-segments/": {"id": 31},
                                                   "/features/featurestates/": {"id": 41, "multivariate_feature_state_values": [
                                                       {"multivariate_feature_option": 9, "percentage_allocation": 100}]}}[path]
        steps, control = gate.keep_control_requests(api, "env", {"feature": {"id": 5}}, "device", "android")
        gate.apply_keep_control(api, steps)
        self.assertEqual(control, "Buy now")
        seg = api.post.call_args_list[0][0][1]
        self.assertEqual(seg["rules"][0]["rules"][0]["conditions"], [{"property": "device", "operator": "EQUAL",
                                                                      "value": "android"}])
        self.assertEqual(api.post.call_args_list[1][0][1], {"feature": 5, "environment": 11, "segment": 21})
        path, body = api.patch.call_args[0]
        self.assertEqual(path, "/features/featurestates/41/")
        self.assertEqual((body["environment"], body["feature"], body["feature_segment"]), (11, 5, 31))
        self.assertEqual(body["feature_state_value"], {"type": "unicode", "string_value": "Buy now"})
        self.assertTrue(body["enabled"])  # control users saw the flag on during the experiment
        self.assertEqual(body["multivariate_feature_state_values"],
                         [{"multivariate_feature_option": 9, "percentage_allocation": 0}])


def conversions(n, rate):
    k = round(n * rate)
    return VariantStats(n, k, k)  # occurrence metric: each conversion counts once, so sum of squares = sum


class Segments(unittest.TestCase):
    def test_each_segment_is_judged_at_alpha_over_k(self):
        seg = {"android": {"control": conversions(6000, 0.05), "treatment": conversions(6000, 0.025)},
               "desktop": {"control": conversions(6000, 0.04), "treatment": conversions(6000, 0.07)},
               "ios": {"control": conversions(300, 0.04), "treatment": conversions(300, 0.03)},
               "tv": {"control": conversions(500, 0.04)}}
        v = gate.segment_verdicts(seg, "treatment")
        self.assertEqual((v["android"].state, v["desktop"].state, v["ios"].state, v["tv"]),
                         ("loser", "winner", "undecided", None))
        # the same android numbers in one segment of 40 need more evidence: alpha / 40 widens the interval
        many = {**{f"s{i}": seg["ios"] for i in range(39)}, "android": seg["android"]}
        wide = gate.segment_verdicts(many, "treatment")["android"]
        self.assertLess(wide.low, v["android"].low)


if __name__ == "__main__":
    unittest.main()
