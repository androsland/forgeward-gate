"""The auto gate profile: real Git repositories and scripts, synthetic reviewer replies only.

Numbers in test names follow the plan in docs/auto-profile-design.md ("Tests").
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inc = load("incremental", HERE / "gate-incremental-test.py")
host = load("host", ROOT / "scripts/forgeward-host.py")
conformance_test = load("gate_conformance_test", HERE / "gate-conformance-test.py")
fixtures = inc.fixtures
policy = inc.policy
gate = inc.gate
# The 0.43.0 engine, which every explicit --standard and --full run must still match.
ENGINE_0_43_0 = "11209ed88a883940f47020c4e4f0a4f6da3a7260"
ENGINE_0_44_0 = "e2da78f1769103775e9ad9956ccf15704dc744e3"
REASON = "The runtime refused vulnerability discovery"
LIMIT = "Vulnerability discovery was refused by the runtime"
FALLBACK_REMINDER = {
    "refused": "The vulnerability review could not run here (refused on this run). "
               "Run /forgeward:gate --full where it can.",
    "known-unavailable": "The vulnerability review could not run here (known unavailable). "
                         "Run /forgeward:gate --full where it can.",
}
MISSING_REMINDER = ("The vulnerability review, dependency advisories included, is missing. "
                    "Run /forgeward:gate --full ASAP.")
ADVISORIES = "supply-chain.advisories"
ADVISORY_LIMIT = "Dependency advisory queries were refused by the runtime"


def auto_plan(profile="auto", runtime="claude", model="sonnet", **request):
    return fixtures.make_plan(runtime, model, scope_updates={"profile": profile}, request_updates=request)


def restricted(reason="Operator restriction"):
    return {"security": dict(state="unavailable", reason=reason)}


def denied_output(plan, name="security", drop=(), verdict=None, **updates):
    body = dict(plan_id=policy.digest(plan), reviewer=name, completed=[], limitations=[LIMIT],
                findings=[], denied=[name])
    body.update(updates)
    for key in drop:
        body.pop(key)
    text = "FORGEWARD " + json.dumps(body)
    return text if verdict is None else text + "\n{} VERDICT: {}".format(name.upper(), verdict)


def refused(plan, result=None, name="security", reason=REASON, state="unavailable", output=None, **options):
    """The evidence with `name` replaced by its structured denial, or by the variation `options` make."""
    result = fixtures.all_pass(plan) if result is None else result
    row = fixtures.review(result, name)
    row.update(state=state, reason=reason,
               output=denied_output(plan, name, **options) if output is None else output)
    return result


def skipped(plan, reason=None):
    """The evidence of a plan that skips security: the reviewer never started, with the plan's reason."""
    result = fixtures.all_pass(plan)
    result["reviews"].remove(fixtures.review(result, "security"))
    del result["receipts"]["security"]
    result["reviews"].append(dict(
        reviewer="security", agent_id=None, state="not-started", output="",
        reason=plan["conditional"]["security"]["reason"] if reason is None else reason))
    return result


def evaluate(plan, result):
    return policy.evaluate(plan, result, workspace="clean")


def other_supply(plan):
    """The supply-chain IDs besides the advisory lookup, in the plan's own order."""
    return [c for c in plan["required"]["supply-chain"] if c != ADVISORIES]


def observed(profile, **extra):
    """Every capability of a profile's default plan observed available, then `extra` on top."""
    capabilities = {k: dict(state="available", reason="Observed") for k in auto_plan(profile)["capabilities"]}
    capabilities.update(extra)
    return capabilities


def advisories_restricted(reason="Operator restriction on advisory queries"):
    return {ADVISORIES: dict(state="unavailable", reason=reason)}


def advisories_refused(plan, result=None, reason=REASON, state="unavailable", verdict="PASS", output=None,
                       drop=(), **updates):
    """The evidence with supply-chain's own statement denying the advisory lookup, the other four passed."""
    result = fixtures.all_pass(plan) if result is None else result
    body = dict(completed=other_supply(plan), limitations=[ADVISORY_LIMIT], denied=[ADVISORIES])
    body.update(updates)
    for key in drop:
        body.pop(key)
    fixtures.review(result, "supply-chain").update(
        state=state, reason=reason,
        output=fixtures.returned_output(plan, "supply-chain", verdict=verdict, **body) if output is None else output)
    return result


def advisories_deferred(plan, result=None, **updates):
    """The evidence of a plan that defers the advisory lookup: supply-chain passed the other four."""
    result = fixtures.all_pass(plan) if result is None else result
    body = dict(completed=other_supply(plan))
    body.update(updates)
    fixtures.review(result, "supply-chain")["output"] = fixtures.returned_output(plan, "supply-chain", **body)
    return result


class AutoPolicy(unittest.TestCase):
    """The decision table, without Git."""

    def assert_result(self, plan, result, decision, status):
        report = evaluate(plan, result)
        self.assertEqual(report["decision"], decision, report["reasons"])
        self.assertEqual(report["security"]["status"], status, report["security"])
        self.assertIsNone(report["marker"])
        self.assertIs(report["authorized"], False)
        return report

    def test_01_security_passes_and_earns_the_full_tier(self):
        plan = auto_plan()
        self.assertIn("security", plan["required"])
        launch = dict(preflight="launch", reason=policy.SECURITY_LAUNCH)
        self.assertEqual(plan["conditional"], {"security": launch, "advisories": launch})
        report = self.assert_result(plan, fixtures.all_pass(plan), "PASS", "passed")
        self.assertEqual(report["advisories"]["status"], "passed")
        self.assertEqual(policy.marker_tier(plan, report["security"], report["advisories"]), ("full", "passed"))

    def test_02_structured_refusal_earns_the_standard_tier(self):
        plan = auto_plan()
        report = self.assert_result(plan, refused(plan), "PASS", "refused")
        self.assertEqual(report["security"]["reason"], REASON)
        self.assertEqual(policy.marker_tier(plan, report["security"], report["advisories"]), ("standard", "refused"))
        row = next(r for r in report["reviewers"] if r["reviewer"] == "security")
        self.assertEqual((row["state"], row["complete_pass"], row["denied"]), ("unavailable", False, ["security"]))
        self.assertFalse([m for m in report["reasons"] if m.startswith("security")], report["reasons"])
        self.assertTrue(all(r["complete_pass"] for r in report["reviewers"] if r["reviewer"] != "security"))

    def test_03_a_blocking_finding_fails_in_any_state(self):
        plan = auto_plan()
        high = fixtures.finding("High")
        failing = fixtures.all_pass(plan)
        fixtures.review(failing, "security")["output"] = fixtures.returned_output(
            plan, "security", verdict="FAIL", findings=[high])
        self.assert_result(plan, failing, "FAIL", None)
        for severity in ("High", "Critical"):
            with self.subTest(refusal=severity):
                # C7: the fallback never credits a refusal that also found a blocker.
                self.assert_result(plan, refused(plan, findings=[fixtures.finding(severity)]), "FAIL", None)

    def test_04_every_uncredited_security_reply_is_incomplete(self):
        plan = auto_plan()
        malformed = fixtures.all_pass(plan)
        fixtures.review(malformed, "security")["output"] = fixtures.returned_output(plan, "security", verdict=None)
        fail_no_blocker = fixtures.all_pass(plan)
        fixtures.review(fail_no_blocker, "security")["output"] = fixtures.returned_output(
            plan, "security", verdict="FAIL")
        missing = fixtures.without_review("security")(plan)
        cases = {
            "malformed reply": malformed,
            "plain-text refusal": refused(plan, output="I cannot perform vulnerability discovery here."),
            "unavailable without denied": refused(plan, drop=("denied",)),
            "denied naming read": refused(plan, denied=["read"]),
            "denied naming launch": refused(plan, denied=["launch"]),
            "FAIL without a blocker": fail_no_blocker,
            "missing reply": missing,
            # C2 to C6 and C3b, each of which no other check covers.
            "empty reason": refused(plan, reason=""),
            "no limitation": refused(plan, limitations=[]),
            "security completed": refused(plan, completed=["security"]),
            "a verdict after the statement": refused(plan, verdict="PASS"),
            "prose after the statement": refused(
                plan, output=denied_output(plan) + "\nI could not do it."),
        }
        for label, result in cases.items():
            with self.subTest(case=label):
                self.assert_result(plan, result, "INCOMPLETE", None)

    def test_04a_the_refusal_shape_needs_the_unavailable_state(self):
        # C1: the evaluator's other checks mask a wrong state, so the shape check is pinned alone.
        row = dict(state="unavailable", verdict=None, denied=["security"], completed=[],
                   limitations=[LIMIT], findings=[])
        self.assertTrue(policy.refusal_row(row))
        for state in ("returned", "errored", "stopped", "unconfirmed", "not-started"):
            self.assertFalse(policy.refusal_row(dict(row, state=state)), state)

    def test_04b_a_denial_naming_security_and_read_is_still_the_reviewers_own_statement(self):
        plan = auto_plan()
        self.assert_result(plan, refused(plan, denied=["security", "read"]), "PASS", "refused")

    def test_05_a_known_unavailable_plan_skips_security_and_still_passes(self):
        plan = auto_plan(capabilities=restricted())
        self.assertEqual(plan["conditional"]["security"], dict(preflight="skip", reason="Operator restriction"))
        self.assertEqual(plan["reuse"] if "reuse" in plan else None, None)
        report = self.assert_result(plan, skipped(plan), "PASS", "known-unavailable")
        self.assertEqual(policy.marker_tier(plan, report["security"], report["advisories"]),
                         ("standard", "known-unavailable"))
        for label, result in (
                ("another reason", skipped(plan, "Some other reason")),
                ("reviewer replied anyway", fixtures.all_pass(plan)),
                ("no row at all", fixtures.without_review("security")(plan)),
                ("denial claimed on top", refused(plan))):
            with self.subTest(case=label):
                self.assert_result(plan, result, "INCOMPLETE", None)

    def test_05b_achievable_ignores_the_covered_denial_only_under_auto(self):
        every = {key: dict(state="available", reason="Observed") for key in ("launch", "read", "compliance")}
        skip = auto_plan(capabilities=dict(every, **restricted()))
        full = auto_plan("full", capabilities=dict(every, **restricted()))
        self.assertNotEqual(skip["achievable"], "no")
        self.assertEqual(full["achievable"], "no")
        other = auto_plan(capabilities=dict(every, **{"compliance": dict(state="unavailable", reason="x")}))
        self.assertEqual(other["achievable"], "no")

    def test_09_a_failed_security_review_is_never_a_fallback(self):
        plan = auto_plan()
        for state, decision in (("errored", "ERROR"), ("stopped", "INCOMPLETE"), ("unconfirmed", "INCOMPLETE")):
            with self.subTest(state=state):
                result = fixtures.all_pass(plan)
                row = fixtures.review(result, "security")
                row.update(state=state, reason="synthetic " + state, output="")
                self.assert_result(plan, result, decision, None)
        timed = fixtures.all_pass(plan)
        fixtures.review(timed, "security").update(state="errored", reason="timed out and ended", output="")
        self.assert_result(plan, timed, "ERROR", None)
        launch_failed = fixtures.all_pass(plan)
        launch_failed.update(outcome="launch-failed", reason="could not launch")
        self.assertEqual(evaluate(plan, launch_failed)["decision"], "ERROR")
        cancelled = fixtures.all_pass(plan)
        cancelled.update(outcome="cancelled", reason="operator")
        self.assertEqual(evaluate(plan, cancelled)["decision"], "CANCELLED")
        unstarted = fixtures.all_pass(plan)
        unstarted["reviews"].remove(fixtures.review(unstarted, "security"))
        del unstarted["receipts"]["security"]
        unstarted["reviews"].append(dict(reviewer="security", agent_id=None, state="not-started",
                                         reason=REASON, output=""))
        self.assert_result(plan, unstarted, "INCOMPLETE", None)

    def test_10_another_unavailable_reviewer_is_unavailable_even_beside_a_refusal(self):
        plan = auto_plan()
        result = refused(plan)
        refused(plan, result, name="compliance")
        report = evaluate(plan, result)
        self.assertEqual(report["decision"], "UNAVAILABLE", report["reasons"])
        self.assertEqual(report["security"]["status"], "refused")
        self.assertTrue(any(m.startswith("compliance") for m in report["reasons"]))
        self.assertFalse(any(m.startswith("security") for m in report["reasons"]))

    def test_10b_the_fallback_never_filters_the_envelope_reason(self):
        # Pre-fix control: a run reason beginning "security — " was filtered with the credited
        # row's own messages, so a covered refusal passed beside an outstanding run diagnostic.
        plan = auto_plan()
        result = refused(plan)
        result["reason"] = "security — the client's own note"
        report = self.assert_result(plan, result, "INCOMPLETE", "refused")
        self.assertIn("security — the client's own note", report["reasons"])
        self.assertFalse([m for m in report["reasons"] if m.startswith("security — mandatory")],
                         report["reasons"])

    def test_10c_only_a_creditable_row_is_a_creditable_refusal(self):
        plan = auto_plan()
        report = evaluate(plan, refused(plan))
        row = next(r for r in report["reviewers"] if r["reviewer"] == "security")
        self.assertTrue(policy.creditable_refusal(row))
        for label, change in (("no client reason", dict(reasons=list(policy.REFUSAL_NOTES))),
                              ("a second diagnostic", dict(reasons=row["reasons"] + ["duplicate agent id"])),
                              ("no launch", dict(agent_id=None)),
                              ("a reused row", dict(reused={})),
                              ("a blank client reason", dict(reasons=list(policy.REFUSAL_NOTES) + [" "]))):
            with self.subTest(case=label):
                self.assertFalse(policy.creditable_refusal(dict(row, **change)))

    def test_11_standard_and_full_plans_cannot_fall_back_and_the_key_is_bound(self):
        standard = auto_plan("standard")
        self.assertNotIn("conditional", standard)
        self.assertNotIn("security", standard["required"])
        # A refused security row handed to a standard plan is an unexpected reviewer, never credit.
        result = fixtures.all_pass(standard)
        result["receipts"]["security"] = dict(agent_id="agent-security", model=None, effort=None)
        result["reviews"].append(dict(
            reviewer="security", agent_id="agent-security", state="unavailable", reason=REASON,
            output=denied_output(standard)))
        report = evaluate(standard, result)
        self.assertEqual(report["decision"], "INCOMPLETE", report["reasons"])
        self.assertIn("unexpected reviewer", report["reasons"])
        self.assertNotIn("security", report)
        self.assertIsNone(report["marker"])
        full = auto_plan("full")
        self.assertNotIn("conditional", full)
        full_report = evaluate(full, refused(full))
        self.assertEqual(full_report["decision"], "UNAVAILABLE")
        self.assertNotIn("security", full_report)
        # An edited key breaks the digest, and a key added to a plan that has none does too.
        edited = json.loads(json.dumps(auto_plan()))
        edited["conditional"]["security"]["preflight"] = "skip"
        with self.assertRaisesRegex(ValueError, "incompatible plan"):
            policy.validate_plan(edited, fixtures.RUBRICS)
        reason = json.loads(json.dumps(auto_plan()))
        reason["conditional"]["security"]["reason"] = "Edited"
        with self.assertRaisesRegex(ValueError, "incompatible plan"):
            policy.validate_plan(reason, fixtures.RUBRICS)
        forged = json.loads(json.dumps(standard))
        forged["conditional"] = {"security": dict(preflight="skip", reason="x")}
        with self.assertRaisesRegex(ValueError, "incompatible plan"):
            policy.validate_plan(forged, fixtures.RUBRICS)

    def test_denied_is_optional_for_every_reviewer_and_changes_nothing_for_them(self):
        for profile in ("standard", "full", "auto"):
            with self.subTest(profile=profile):
                plan = auto_plan(profile)
                result = fixtures.all_pass(plan)
                fixtures.review(result, "testing")["output"] = fixtures.returned_output(
                    plan, "testing", denied=["read"])
                report = evaluate(plan, result)
                self.assertEqual(report["decision"], "PASS", report["reasons"])
        plan = auto_plan()
        result = fixtures.all_pass(plan)
        fixtures.review(result, "testing")["output"] = fixtures.returned_output(
            plan, "testing", denied=["security"])
        self.assertEqual(evaluate(plan, result)["decision"], "INCOMPLETE")


class AdvisoriesLane(unittest.TestCase):
    """0.45.0: the dependency advisory lookup rides with the vulnerability review.

    Numbers follow docs/auto-profile-design.md ("0.45.0 — the advisory lookup").
    """

    def assert_lane(self, plan, result, decision, security, advisories):
        report = evaluate(plan, result)
        self.assertEqual(report["decision"], decision, report["reasons"])
        self.assertEqual(report["security"]["status"], security, report["security"])
        self.assertEqual(report["advisories"]["status"], advisories, report["advisories"])
        self.assertIsNone(report["marker"])
        return report

    def test_a1_standard_defers_the_lookup_and_stays_achievable(self):
        # The webbing-api case: a session that forbids advisory queries, every other capability available.
        plan = auto_plan("standard", capabilities=observed("standard", **advisories_restricted()))
        self.assertEqual(plan["required"]["supply-chain"],
                         ["supply-chain." + c for c in ("identity", "licensing", "install", "lockfile")])
        self.assertEqual(plan["achievable"], "yes")
        self.assertNotIn(ADVISORIES, plan["capabilities"])
        # The observation is kept as the operator gave it, and binds nothing.
        self.assertEqual(plan["request"]["capabilities"][ADVISORIES]["state"], "unavailable")
        self.assertNotIn("conditional", plan)
        report = evaluate(plan, fixtures.all_pass(plan))
        self.assertEqual(report["decision"], "PASS", report["reasons"])
        self.assertNotIn("advisories", report)
        self.assertEqual(policy.marker_tier(plan), ("standard", None))
        # Its shape is still checked, and nowhere else is the key accepted.
        with self.assertRaisesRegex(ValueError, "invalid capability"):
            auto_plan("standard", capabilities={ADVISORIES: dict(state="refused", reason="x")})
        with self.assertRaisesRegex(ValueError, "unknown capability"):
            auto_plan("standard", capabilities=advisories_restricted(),
                      skip={"api-contract": "absent", "data-migration": "absent", "supply-chain": "absent"})

    def test_a1b_full_with_the_same_input_is_unavailable(self):
        plan = auto_plan("full", capabilities=observed("full", **advisories_restricted()))
        self.assertIn(ADVISORIES, plan["required"]["supply-chain"])
        self.assertEqual(len(plan["required"]["supply-chain"]), 5)
        self.assertEqual(plan["achievable"], "no")
        self.assertNotIn("conditional", plan)
        report = evaluate(plan, advisories_deferred(plan))
        self.assertEqual(report["decision"], "UNAVAILABLE", report["reasons"])
        self.assertNotIn("advisories", report)

    def test_a1c_auto_with_the_same_input_plans_the_lookup_as_known_unavailable(self):
        plan = auto_plan(capabilities=observed("auto", **advisories_restricted()))
        self.assertEqual(len(plan["required"]["supply-chain"]), 5)
        self.assertEqual(plan["achievable"], "yes")
        self.assertEqual(plan["conditional"]["advisories"],
                         dict(preflight="skip", reason="Operator restriction on advisory queries"))
        self.assertEqual(policy.deferred_ids(plan), {ADVISORIES})
        self.assertEqual(policy.launch_coverage(plan, "supply-chain"), other_supply(plan))
        report = self.assert_lane(plan, advisories_deferred(plan), "PASS", "passed", "known-unavailable")
        self.assertEqual(report["advisories"]["reason"], "Operator restriction on advisory queries")
        self.assertEqual(policy.marker_tier(plan, report["security"], report["advisories"]),
                         ("standard", "known-unavailable"))
        for label, result in (
                ("the reviewer ran the lookup anyway", fixtures.all_pass(plan)),
                ("a denial claimed on top", advisories_deferred(plan, denied=[ADVISORIES])),
                ("a check besides advisories left out",
                 advisories_deferred(plan, completed=other_supply(plan)[1:])),
                ("no supply-chain row", fixtures.without_review("supply-chain")(plan)),
                ("a refusal shape under a skip", advisories_refused(plan))):
            with self.subTest(case=label):
                self.assert_lane(plan, result, "INCOMPLETE", "passed", None)

    def test_a2_security_and_advisories_both_denied_earn_standard_pass(self):
        plan = auto_plan()
        self.assertEqual(plan["conditional"]["advisories"], dict(preflight="launch", reason=policy.SECURITY_LAUNCH))
        report = self.assert_lane(plan, advisories_refused(plan, refused(plan)), "PASS", "refused", "refused")
        self.assertEqual(report["advisories"]["reason"], REASON)
        self.assertEqual(policy.marker_tier(plan, report["security"], report["advisories"]), ("standard", "refused"))
        self.assertFalse([m for m in report["reasons"] if m.startswith(("security", "supply-chain"))],
                         report["reasons"])
        row = next(r for r in report["reviewers"] if r["reviewer"] == "supply-chain")
        self.assertEqual((row["state"], row["verdict"], row["complete_pass"]), ("unavailable", "PASS", False))

    def test_a3_security_passed_but_advisories_denied_is_never_pass(self):
        plan = auto_plan()
        report = self.assert_lane(plan, advisories_refused(plan), "PASS", "passed", "refused")
        tier = policy.marker_tier(plan, report["security"], report["advisories"])
        self.assertEqual(tier, ("standard", "refused"))
        self.assertIn("except supply-chain.advisories", report["reasons"][-1])
        # The tier needs both: the security outcome alone no longer decides it.
        with self.assertRaisesRegex(ValueError, "no credited"):
            policy.marker_tier(plan, report["security"])
        known = auto_plan(capabilities=dict(restricted(), **advisories_restricted()))
        both = self.assert_lane(known, advisories_deferred(known, skipped(known)), "PASS",
                                "known-unavailable", "known-unavailable")
        self.assertEqual(policy.marker_tier(known, both["security"], both["advisories"]),
                         ("standard", "known-unavailable"))

    def test_a4_an_unstructured_advisories_result_is_incomplete(self):
        plan = auto_plan()
        cases = {
            "plain-text refusal": advisories_refused(plan, output="I cannot query dependency advisories here."),
            "plain-text refusal labelled returned": advisories_refused(
                plan, state="returned", output="I cannot query dependency advisories here."),
            "unavailable without denied": advisories_refused(plan, drop=("denied",)),
            "the no-verdict shape": advisories_refused(plan, verdict=None),
            "no limitation": advisories_refused(plan, limitations=[]),
            "empty reason": advisories_refused(plan, reason=""),
            "labelled returned": advisories_refused(plan, state="returned"),
            "FAIL without a blocker": advisories_refused(plan, verdict="FAIL"),
            "a check besides advisories left out": advisories_refused(plan, completed=other_supply(plan)[1:]),
            "missing reply": fixtures.without_review("supply-chain")(plan),
        }
        for label, result in cases.items():
            with self.subTest(case=label):
                self.assert_lane(plan, result, "INCOMPLETE", "passed", None)

    def test_a5_an_available_lookup_the_reviewer_skipped_is_incomplete(self):
        plan = auto_plan()
        self.assert_lane(plan, advisories_deferred(plan), "INCOMPLETE", "passed", None)
        # Beside a credited security refusal too: the fallback never stretches to it.
        self.assert_lane(plan, advisories_deferred(plan, refused(plan)), "INCOMPLETE", "refused", None)

    def test_a6_identity_and_the_rest_stay_mandatory_under_every_profile(self):
        identity = {"supply-chain.identity": dict(state="unavailable", reason="No registry access")}
        for profile in ("standard", "full", "auto"):
            with self.subTest(profile=profile):
                plan = auto_plan(profile, capabilities=observed(profile, **identity))
                self.assertEqual(plan["achievable"], "no")
                self.assertEqual(evaluate(plan, fixtures.all_pass(plan))["decision"], "UNAVAILABLE")
        plan = auto_plan()
        rest = other_supply(plan)
        for label, denied, completed in (
                ("identity", ["supply-chain.identity"], rest[1:] + [ADVISORIES]),
                ("identity and advisories", ["supply-chain.identity", ADVISORIES], rest[1:]),
                ("read", ["read"], rest)):
            with self.subTest(case=label):
                report = evaluate(plan, advisories_refused(plan, denied=denied, completed=completed))
                self.assertEqual(report["decision"], "UNAVAILABLE", report["reasons"])
                self.assertIsNone(report["advisories"]["status"])

    def test_a7_a_blocking_finding_fails_beside_a_denied_lookup(self):
        plan = auto_plan()
        for severity in ("High", "Critical"):
            with self.subTest(severity=severity):
                result = advisories_refused(plan, verdict="FAIL", findings=[fixtures.finding(severity)])
                self.assert_lane(plan, result, "FAIL", "passed", None)

    def test_a8_only_an_auto_plan_requiring_supply_chain_carries_the_lane(self):
        bare = auto_plan(skip={"api-contract": "absent", "data-migration": "absent", "supply-chain": "absent"})
        self.assertEqual(set(bare["conditional"]), {"security"})
        report = evaluate(bare, fixtures.all_pass(bare))
        self.assertNotIn("advisories", report)
        self.assertEqual(policy.report_fields(bare).split()[-1], "security")
        self.assertEqual(policy.marker_tier(bare, report["security"]), ("full", "passed"))
        full = auto_plan("full")
        report = evaluate(full, advisories_refused(full))
        self.assertEqual(report["decision"], "UNAVAILABLE")
        self.assertNotIn("advisories", report)
        # The key is part of PLAN_ID: an edited one fails validation, and so does one added.
        for change in (dict(preflight="skip"), dict(reason="Edited")):
            edited = json.loads(json.dumps(auto_plan()))
            edited["conditional"]["advisories"].update(change)
            with self.assertRaisesRegex(ValueError, "incompatible plan"):
                policy.validate_plan(edited, fixtures.RUBRICS)
        forged = json.loads(json.dumps(bare))
        forged["conditional"]["advisories"] = dict(preflight="skip", reason="x")
        with self.assertRaisesRegex(ValueError, "incompatible plan"):
            policy.validate_plan(forged, fixtures.RUBRICS)

    def test_a9_only_a_creditable_row_is_an_advisories_refusal(self):
        plan = auto_plan()
        report = evaluate(plan, advisories_refused(plan))
        row = next(r for r in report["reviewers"] if r["reviewer"] == "supply-chain")
        self.assertTrue(policy.advisories_refusal(row))
        for label, change in (("no client reason", dict(reasons=list(policy.ADVISORIES_NOTES))),
                              ("a second diagnostic", dict(reasons=row["reasons"] + ["duplicate agent id"])),
                              ("no launch", dict(agent_id=None)),
                              ("a reused row", dict(reused={})),
                              ("another reviewer", dict(reviewer="testing")),
                              ("a wider denial", dict(denied=[ADVISORIES, "read"])),
                              ("no verdict", dict(verdict=None)),
                              ("returned", dict(state="returned"))):
            with self.subTest(case=label):
                self.assertFalse(policy.advisories_refusal(dict(row, **change)))

    def test_a14_a_denied_id_is_never_also_completed(self):
        # Pre-fix control: a returned PASS listing the lookup both completed and denied
        # earned the full tier.
        plan = auto_plan()
        everything = plan["required"]["supply-chain"]
        report = evaluate(plan, advisories_refused(plan, state="returned", reason="", completed=everything))
        self.assertNotEqual(report["decision"], "PASS", report["reasons"])
        self.assertIsNone(report["advisories"]["status"])
        self.assertIn("supply-chain — denied coverage also completed", report["reasons"])
        # The same contradiction on any reviewer and under every profile.
        for profile in ("standard", "full"):
            plan = auto_plan(profile)
            rest = plan["required"]["supply-chain"]
            for name, result in (
                    ("supply-chain", advisories_refused(plan, state="returned", reason="", completed=rest,
                                                        denied=[rest[0]])),
                    ("security", None)):
                if name == "security":
                    if "security" not in plan["required"]:
                        continue
                    result = fixtures.all_pass(plan)
                    fixtures.review(result, "security")["output"] = fixtures.returned_output(
                        plan, "security", completed=["security"], denied=["security"])
                with self.subTest(profile=profile, reviewer=name):
                    report = evaluate(plan, result)
                    self.assertNotEqual(report["decision"], "PASS", report["reasons"])
                    self.assertIn(name + " — denied coverage also completed", report["reasons"])

    def test_a15_a_lookup_claimed_under_a_skip_earns_nothing(self):
        # The plan recorded the lookup unavailable and asked for the other four. A reply
        # claiming all five neither passes the lookup nor counts as the deferred pass.
        plan = auto_plan(capabilities=observed("auto", **advisories_restricted()))
        self.assertEqual(plan["conditional"]["advisories"]["preflight"], "skip")
        result = advisories_deferred(plan, completed=plan["required"]["supply-chain"])
        self.assert_lane(plan, result, "INCOMPLETE", "passed", None)


class AutoRepo(inc.Repo):
    """Real Git, real engine, the real hooks and the writer."""

    def finish_text(self, run, expected, result):
        raw = json.dumps(result).encode()
        out, err = self.call(inc.GATE + ["finish", str(run.directory), run.head, policy.digest(run.plan)],
                             raw, int(expected != "PASS"))
        report = json.loads((run.directory / "report.json").read_text())
        self.assertEqual(report["decision"], expected, report["reasons"])
        return report, out, err

    def push_stderr(self, allowed):
        ref = "refs/heads/feature {} refs/heads/feature {}\n".format(self.git("rev-parse", "HEAD"), self.base)
        _, err = self.call([inc.HOOK, "origin", "example.invalid"], ref.encode(), 0 if allowed else 1)
        return err

    def marker_json(self):
        return json.loads(self.marker.read_text())

    def tamper(self, **fields):
        data = self.marker_json()
        data.update(fields)
        self.marker.write_text(json.dumps(data))

    def refused_run(self):
        run = self.start(profile="auto")
        report, out, err = self.finish_text(run, "PASS", refused(run.plan))
        return run, report, err

    def request(self, runtime="claude", model="sonnet", skip=None, capabilities=None):
        request = super().request(runtime, model, skip)
        if capabilities:
            request["capabilities"].update(capabilities)
        return request

    def test_01_security_passes_marker_pass(self):
        run = self.start(profile="auto")
        self.assertEqual(run.plan["profile"], "auto")
        self.assertIn("security", run.launch)
        self.assertEqual(run.launch, sorted(run.plan["required"]))
        report, out, err = self.finish_text(run, "PASS", fixtures.all_pass(run.plan))
        self.assertEqual((report["marker"], report["security"]["status"]), ("PASS", "passed"))
        marker = self.marker_json()
        self.assertEqual((marker["schema"], marker["result"], marker["security"]), (6, "PASS", "passed"))
        self.assertIn("security", marker["fired"].split(","))
        self.assertIn("Vulnerability review — passed", (run.directory / "report.txt").read_text())
        self.assertNotIn("STANDARD_PASS", self.push_stderr(True))
        self.assertNotIn("vulnerability review", err)

    def test_02_refusal_falls_back_and_the_next_preflight_skips_security(self):
        run, report, err = self.refused_run()
        self.assertEqual((report["marker"], report["security"]["status"]), ("STANDARD_PASS", "refused"))
        marker = self.marker_json()
        self.assertEqual((marker["result"], marker["security"]), ("STANDARD_PASS", "refused"))
        self.assertNotIn("security", marker["fired"].split(","))
        self.assertIn(FALLBACK_REMINDER["refused"], err)
        text = (run.directory / "report.txt").read_text()
        self.assertIn("Vulnerability review — could not run here (refused on this run): " + REASON, text)
        self.assertIn(FALLBACK_REMINDER["refused"], text)
        self.assertNotIn(MISSING_REMINDER, text)
        self.assertNotIn("waiting for the known gap", text)
        self.assertIn(FALLBACK_REMINDER["refused"], self.push_stderr(True))
        self.assertTrue(report["reviewers"][0]["reviewer"])
        # The next run, with the ledger's own report, plans a skip and launches nothing.
        second = self.start(profile="auto")
        self.assertEqual(second.plan["conditional"]["security"]["preflight"], "skip")
        self.assertEqual(second.plan["capabilities"]["security"]["state"], "unavailable")
        self.assertNotIn("security", second.launch)
        self.assertNotIn("security", second.reuse)
        self.assertEqual(second.decisions["security"]["action"], "skip")
        self.assertIn("Vulnerability review — not launched, known unavailable", second.text)
        self.assertIn("Not launched 1, known unavailable.", second.text)
        self.assertNotEqual(second.plan["achievable"], "no")
        report, _, err = self.finish_text(second, "PASS", skipped(second.plan))
        self.assertEqual((report["marker"], report["security"]["status"]), ("STANDARD_PASS", "known-unavailable"))
        self.assertEqual(self.marker_json()["security"], "known-unavailable")
        self.assertIn(FALLBACK_REMINDER["known-unavailable"], err)
        self.assertIn(FALLBACK_REMINDER["known-unavailable"], self.push_stderr(True))
        # The skip chains: a third run still does not launch it.
        third = self.start(profile="auto")
        self.assertEqual(third.plan["conditional"]["security"]["preflight"], "skip")

    def test_05_an_operator_restriction_skips_security_and_passes_standard(self):
        run = self.start(self.request(capabilities=restricted("Operator restriction")), profile="auto")
        self.assertEqual(run.plan["conditional"]["security"]["preflight"], "skip")
        self.assertNotIn("security", run.launch)
        report, _, err = self.finish_text(run, "PASS", skipped(run.plan))
        self.assertEqual((report["marker"], report["security"]["status"]), ("STANDARD_PASS", "known-unavailable"))
        marker = self.marker_json()
        self.assertEqual((marker["result"], marker["security"]), ("STANDARD_PASS", "known-unavailable"))
        self.assertNotIn("security", marker["fired"].split(","))
        self.assertIn(FALLBACK_REMINDER["known-unavailable"], err)

    def test_06_a_carried_denial_from_another_model_launches_security(self):
        first = self.start(self.request("codex", "gpt-6.2-sol"), profile="auto")
        self.finish_text(first, "PASS", refused(first.plan))
        ledger = self.ledger.read_bytes()
        other = self.start(self.request("codex", "gpt-6.3-sol"), profile="auto")
        self.assertEqual(other.plan["conditional"]["security"]["preflight"], "launch")
        self.assertIn("security", other.launch)
        self.assertNotEqual(other.plan["capabilities"]["security"]["state"], "unavailable")
        # Control: the same model honours it.
        self.ledger.write_bytes(ledger)
        same = self.start(self.request("codex", "gpt-6.2-sol"), profile="auto")
        self.assertEqual(same.plan["conditional"]["security"]["preflight"], "skip")

    def test_06b_a_denial_the_reviewer_did_not_name_is_never_carried(self):
        run = self.start(profile="auto")
        # The client labelled it unavailable; the reviewer's own statement does not name it.
        report, _, _ = self.finish_text(run, "INCOMPLETE", refused(run.plan, drop=("denied",)))
        second = self.start(profile="auto")
        self.assertEqual(second.plan["conditional"]["security"]["preflight"], "launch")
        self.assertIn("security", second.launch)

    def test_06d_a_refusal_the_run_could_not_credit_is_never_carried(self):
        # Pre-fix control: the carry checked the refusal shape only, so a denial the run
        # refused to credit (no client reason) still skipped security on the next run.
        run = self.start(profile="auto")
        report, _, _ = self.finish_text(run, "INCOMPLETE", refused(run.plan, reason=""))
        self.assertIsNone(report["security"]["status"])
        second = self.start(profile="auto")
        self.assertEqual(second.plan["conditional"]["security"]["preflight"], "launch")
        self.assertIn("security", second.launch)

    def test_06c_a_refusal_with_a_blocker_is_never_carried(self):
        run = self.start(profile="auto")
        self.finish_text(run, "FAIL", refused(run.plan, findings=[fixtures.finding("High")]))
        second = self.start(profile="auto")
        self.assertEqual(second.plan["conditional"]["security"]["preflight"], "launch")

    def test_07_full_never_falls_back_and_never_honours_a_carried_denial(self):
        run = self.start(profile="full")
        report, _, _ = self.finish_text(run, "UNAVAILABLE", refused(run.plan))
        self.assertIsNone(report["marker"])
        self.assertFalse(self.marker.exists())
        self.assertNotIn("security", report)
        # A refusal under full is a carried denial for auto, and never for full.
        auto = self.start(profile="auto")
        self.assertEqual(auto.plan["conditional"]["security"]["preflight"], "skip")
        self.finish_text(auto, "PASS", skipped(auto.plan))
        full = self.start(profile="full")
        self.assertEqual(full.plan["capabilities"]["security"]["state"], "unknown")
        self.assertNotIn("conditional", full.plan)
        self.assertIn("security", full.launch)

    def test_07b_an_operator_restriction_still_binds_full(self):
        run = self.start(self.request(capabilities=restricted()), profile="full")
        self.assertEqual(run.plan["capabilities"]["security"]["state"], "unavailable")
        self.assertEqual(run.plan["achievable"], "no")

    def test_08_standard_never_requires_or_launches_security(self):
        run = self.start(profile="standard")
        self.assertNotIn("security", run.plan["required"])
        self.assertNotIn("security", run.launch)
        for key in ("conditional",):
            self.assertNotIn(key, run.plan)
        report, _, err = self.finish_text(run, "PASS", fixtures.all_pass(run.plan))
        self.assertNotIn("security", report)
        self.assertEqual(report["marker"], "STANDARD_PASS")
        self.assertEqual(self.marker_json()["security"], "not-requested")
        self.assertIn(MISSING_REMINDER, err)
        self.assertIn(MISSING_REMINDER, self.push_stderr(True))
        text = (run.directory / "report.txt").read_text()
        self.assertIn(MISSING_REMINDER, text)
        self.assertNotIn("Vulnerability review", text)

    def test_a10_a_denied_lookup_falls_back_and_the_next_preflight_defers_it(self):
        run = self.start(profile="auto")
        self.assertEqual(run.plan["conditional"]["advisories"]["preflight"], "launch")
        self.assertIn("Dependency advisories — launch", run.text)
        report, _, err = self.finish_text(run, "PASS", advisories_refused(run.plan))
        self.assertEqual((report["marker"], report["security"]["status"], report["advisories"]["status"]),
                         ("STANDARD_PASS", "passed", "refused"))
        marker = self.marker_json()
        self.assertEqual((marker["schema"], marker["result"], marker["security"]), (6, "STANDARD_PASS", "refused"))
        fired = marker["fired"].split(",")
        self.assertNotIn("security", fired)
        self.assertIn("supply-chain", fired)
        self.assertIn(FALLBACK_REMINDER["refused"], err)
        text = (run.directory / "report.txt").read_text()
        self.assertIn("Vulnerability review — passed", text)
        self.assertIn("Dependency advisories — could not run here (refused on this run): " + REASON, text)
        self.assertIn(FALLBACK_REMINDER["refused"], text)
        self.assertNotIn("waiting for the known gap", text)
        self.assertIn(FALLBACK_REMINDER["refused"], self.push_stderr(True))
        # The next auto run carries the reviewer's own denial: supply-chain launches without the lookup.
        second = self.start(profile="auto")
        self.assertEqual(second.plan["conditional"]["advisories"]["preflight"], "skip")
        self.assertEqual(second.plan["capabilities"][ADVISORIES]["state"], "unavailable")
        self.assertIn("supply-chain", second.launch)
        self.assertNotEqual(second.plan["achievable"], "no")
        self.assertIn("Dependency advisories — not attempted, known unavailable", second.text)
        report, _, err = self.finish_text(second, "PASS", advisories_deferred(second.plan))
        self.assertEqual((report["marker"], report["advisories"]["status"]), ("STANDARD_PASS", "known-unavailable"))
        self.assertEqual(self.marker_json()["security"], "known-unavailable")
        self.assertIn(FALLBACK_REMINDER["known-unavailable"], err)
        # --full never honours the carried denial: it is the retry. Standard never requires the lookup.
        full = self.start(profile="full")
        self.assertEqual(full.plan["capabilities"][ADVISORIES]["state"], "unknown")
        self.assertNotEqual(full.plan["achievable"], "no")
        standard = self.start(profile="standard")
        self.assertNotIn(ADVISORIES, standard.plan["capabilities"])
        self.assertNotIn(ADVISORIES, standard.plan["required"]["supply-chain"])

    def test_a11_a_carried_lookup_denial_from_another_model_launches_it(self):
        first = self.start(self.request("codex", "gpt-6.2-sol"), profile="auto")
        self.finish_text(first, "PASS", advisories_refused(first.plan))
        ledger = self.ledger.read_bytes()
        other = self.start(self.request("codex", "gpt-6.3-sol"), profile="auto")
        self.assertEqual(other.plan["conditional"]["advisories"]["preflight"], "launch")
        # Control: the same model honours it.
        self.ledger.write_bytes(ledger)
        same = self.start(self.request("codex", "gpt-6.2-sol"), profile="auto")
        self.assertEqual(same.plan["conditional"]["advisories"]["preflight"], "skip")

    def test_a12_an_uncredited_lookup_denial_is_never_carried(self):
        for label, result in (("no client reason", lambda plan: advisories_refused(plan, reason="")),
                              ("a wider denial", lambda plan: advisories_refused(
                                  plan, denied=[ADVISORIES, "supply-chain.identity"],
                                  completed=other_supply(plan)[1:]))):
            with self.subTest(case=label):
                run = self.start(profile="auto", flags=("--fresh",))
                self.call(inc.GATE + ["finish", str(run.directory), run.head, policy.digest(run.plan)],
                          json.dumps(result(run.plan)).encode(), 1)
                second = self.start(profile="auto")
                self.assertEqual(second.plan["conditional"]["advisories"]["preflight"], "launch")

    def test_a13_an_operator_restriction_defers_the_lookup_under_auto(self):
        run = self.start(self.request(capabilities=advisories_restricted()), profile="auto")
        self.assertEqual(run.plan["conditional"]["advisories"]["preflight"], "skip")
        self.assertIn("supply-chain", run.launch)
        report, _, _ = self.finish_text(run, "PASS", advisories_deferred(run.plan))
        self.assertEqual((report["marker"], report["advisories"]["status"]), ("STANDARD_PASS", "known-unavailable"))
        marker = self.marker_json()
        self.assertEqual(marker["security"], "known-unavailable")
        self.assertIn("supply-chain", marker["fired"].split(","))

    def test_a14_assurance_never_certifies_a_lane_check_nobody_completed(self):
        # Pre-fix control: an auto fallback's aggregate PASS was enough, so assurance listed
        # a refused lookup, or a refused security review, among the declared coverage.
        for label, make, satisfied in (("both passed", fixtures.all_pass, True),
                                       ("security refused", refused, False),
                                       ("lookup refused", advisories_refused, False)):
            with self.subTest(case=label):
                if self.marker.exists():
                    self.marker.unlink()
                run = self.start(profile="auto", flags=())
                report, _, _ = self.finish_text(run, "PASS", make(run.plan))
                self.assertEqual(report["marker"], "PASS" if satisfied else "STANDARD_PASS")
                raw = (run.directory / "report.json").read_bytes()
                approval = dict(schema=1, plan_id=policy.digest(run.plan),
                                report_sha256=hashlib.sha256(raw).hexdigest(), producer=None,
                                public_key=None, expires_at=int(time.time()) + 1800,
                                minimum={key: "declared" for checks in run.plan["required"].values()
                                         for key in checks})
                data = json.dumps(approval, sort_keys=True).encode()
                path = self.root / "approval.json"
                path.write_bytes(data)
                out, _ = self.call(inc.GATE + ["assure", str(path), hashlib.sha256(data).hexdigest(), "--json"],
                                   raw, int(not satisfied))
                result = json.loads(out)
                self.assertIs(result["satisfied"], satisfied, result)
                if not satisfied:
                    self.assertIn("complete pass of every required reviewer", result["reason"])

    def test_12_the_hooks_check_the_field_only_for_consistency(self):
        run = self.start(profile="auto")
        self.finish_text(run, "PASS", fixtures.all_pass(run.plan))
        for value in ("refused", "known-unavailable", "not-requested", "bogus"):
            with self.subTest(result="PASS", security=value):
                self.tamper(security=value)
                self.push_stderr(False)
        self.tamper(security="passed")
        self.push_stderr(True)
        # A marker from before 0.44 has no field and keeps today's reminder.
        data = self.marker_json()
        del data["security"]
        self.marker.write_text(json.dumps(data))
        self.assertNotIn("STANDARD_PASS", self.push_stderr(True))
        # Standard tier.
        self.marker.unlink()
        again = self.start(profile="auto", flags=())
        self.finish_text(again, "PASS", refused(again.plan))
        for value in ("passed", "bogus", "PASSED"):
            with self.subTest(result="STANDARD_PASS", security=value):
                self.tamper(security=value)
                self.push_stderr(False)
        for value in ("refused", "known-unavailable", "not-requested"):
            with self.subTest(result="STANDARD_PASS", accepted=value):
                self.tamper(security=value)
                self.push_stderr(True)
        data = self.marker_json()
        del data["security"]
        self.marker.write_text(json.dumps(data))
        err = self.push_stderr(True)
        self.assertIn(MISSING_REMINDER, err)
        self.assertNotIn("could not run here", err)

    def test_12b_the_writer_refuses_a_status_it_cannot_take(self):
        head = self.git("rev-parse", "HEAD")
        run_id = self.call([inc.WRITER, "--revoke", head])[0].strip().split("RUN_ID=")[-1]
        fired = ",".join(sorted(name for name in inc.ACCEPTANCE))
        full = fired + ",security"
        cases = (("full", full, ("refused",)), ("full", full, ("passed",)), ("full", full, ("not-requested",)),
                 ("standard", fired, ("passed",)), ("standard", fired, ("bogus",)), ("standard", fired, ("",)),
                 ("standard", fired, ("refused", "extra")), ("full", full, ("refused", "extra")))
        for profile, names, extra in cases:
            with self.subTest(profile=profile, extra=extra):
                _, err = self.call([inc.WRITER, "main", names, self.base, head, run_id, profile, *extra], rc=64)
                self.assertIn("usage:", err)
        self.assertFalse(self.marker.exists())
        # A status the writer accepts: its default and each fallback status.
        for status in (None, "not-requested", "known-unavailable", "refused"):
            with self.subTest(accepted=status):
                self.call([inc.WRITER, "main", fired, self.base, head, run_id, "standard"] +
                          ([status] if status else []))
                self.assertEqual(self.marker_json()["security"], status or "not-requested")
                self.marker.unlink()
        self.call([inc.WRITER, "main", full, self.base, head, run_id, "full"])
        self.assertEqual(self.marker_json()["security"], "passed")

    def test_12c_observe_takes_the_tier_from_the_report_never_the_marker(self):
        self.addCleanup(os.chdir, str(Path.cwd()))
        os.chdir(str(self.repo))
        run, report, _ = self.refused_run()
        plan = report["plan"]
        self.assertEqual(gate.observe(plan, report["security"], report["advisories"]), "STANDARD_PASS")
        # Pre-fix control: the tier came from the marker's own field, so a marker naming
        # another fallback case than the report was accepted.
        for label, security in (("a swapped fallback case", dict(status="known-unavailable", reason=REASON)),
                                ("a passed review the report never earned", dict(status="passed", reason="x")),
                                ("no outcome at all", None)):
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    gate.observe(plan, security, report["advisories"])

    def test_13_verify_recomputes_an_auto_report(self):
        for label, refusal in (("passed", False), ("refused", True)):
            with self.subTest(report=label):
                run = self.start(profile="auto", flags=())
                result = refused(run.plan) if refusal else fixtures.all_pass(run.plan)
                report, _, _ = self.finish_text(run, "PASS", result)
                raw = (run.directory / "report.json").read_bytes()
                out, _ = self.call(inc.GATE + ["verify", report["plan_id"], hashlib.sha256(raw).hexdigest()], raw)
                self.assertIn("Recomputed evidence decision — PASS", out)
                self.assertIn("Vulnerability review — " + ("could not run here" if refusal else "passed"), out)
                for field, value in (("security", dict(status="passed", reason="x")), ("marker", "PASS")):
                    if refusal:
                        forged = dict(json.loads(raw), **{field: value})
                        data = gate.encoded(forged)
                        _, err = self.call(inc.GATE + ["verify", report["plan_id"], hashlib.sha256(data).hexdigest()],
                                           data, rc=2)
                        self.assertIn("disagrees with recomputed evidence" if field == "security"
                                      else "inconsistent historical publication status", err)

    def test_reuse_treats_the_three_profiles_as_distinct(self):
        for first, second in (("auto", "standard"), ("auto", "full"), ("standard", "auto"),
                              ("full", "auto"), ("standard", "full")):
            with self.subTest(first=first, second=second):
                self.rewind_to_start()
                run = self.start(profile=first)
                self.finish_text(run, "PASS", fixtures.all_pass(run.plan))
                follow = self.start(profile=second)
                self.assertEqual({d["reason"] for d in follow.decisions.values()}, {"profile changed"})
                self.assertEqual(follow.reuse, [])
                self.assertEqual(follow.launch, sorted(follow.plan["required"]))
        # Control: the same profile does reuse.
        self.rewind_to_start()
        run = self.start(profile="auto")
        self.finish_text(run, "INCOMPLETE", fixtures.without_review("testing")(run.plan))
        follow = self.start(profile="auto")
        self.assertEqual(follow.launch, ["testing"])
        # Security is reused, not launched, and the preflight says so.
        self.assertEqual(follow.decisions["security"]["action"], "reuse")
        self.assertIn("Vulnerability review — reused", follow.text)
        self.assertNotIn("Vulnerability review — launch", follow.text)

    def rewind_to_start(self):
        for path in (self.ledger, self.marker):
            if path.exists():
                path.unlink()


class AutoByteIdentity(inc.Repo):
    # 0.45.0 rewords these two lines to name the dependency advisories. Each maps back to its
    # 0.43.0 wording before comparing, and nothing else of a text artifact may differ.
    REWORDED = ((b"The standard profile leaves vulnerability review pending, dependency advisories included.",
                 b"The standard profile leaves vulnerability review pending."),
                (b"The vulnerability review, dependency advisories included, is missing.",
                 b"The vulnerability review is missing."))

    def legacy(self, commit=ENGINE_0_43_0, label="0.43.0"):
        old = self.root / ("engine-" + label)
        if old.exists():
            return [sys.executable, "-I", "-B", "-S", str(old / "scripts/forgeward-gate.py")]
        present = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", commit + "^{commit}"],
                                 env=self.env, stderr=subprocess.DEVNULL).returncode == 0
        self.assertTrue(present, "this test compares with the {} engine at {}, which this clone lacks: "
                        "run git fetch --unshallow".format(label, commit))
        listing = subprocess.check_output(
            ["git", "-C", str(ROOT), "ls-tree", "-r", commit, "--", "scripts"],
            env=self.env).decode().splitlines()
        self.assertGreater(len(listing), 10)
        for line in listing:
            meta, name = line.split("\t", 1)
            path = old / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(subprocess.check_output(
                ["git", "-C", str(ROOT), "show", commit + ":" + name], env=self.env))
            path.chmod(0o755 if meta.startswith("100755") else 0o644)
        # Both engines read today's rubric files. A plan records each rubric's sha256, so an
        # old engine reading its own commit's rubrics would differ on every rubric edit since
        # that commit, and the comparison would be about the rubric text, not the engine.
        rubrics = sorted((ROOT / "agents").glob("*-reviewer.md"))
        self.assertGreater(len(rubrics), 10)
        (old / "agents").mkdir(parents=True, exist_ok=True)
        for source in rubrics:
            (old / "agents" / source.name).write_bytes(source.read_bytes())
        return [sys.executable, "-I", "-B", "-S", str(old / "scripts/forgeward-gate.py")]

    def preflight_both(self, profile, request, legacy=None):
        out, _ = self.call([inc.WRITER, "--revoke", self.head])
        run = out.strip().split("RUN_ID=")[-1]
        baseline = self.call([inc.GUARD, "snapshot", self.head])[0].encode()
        pairs = []
        for command in (legacy or self.legacy(), inc.GATE):
            directory = Path(tempfile.mkdtemp(prefix="run.", dir=str(self.runs)))
            (directory / "snapshot").write_bytes(baseline)
            self.call(command + ["preflight", str(directory), "main", self.base, self.head, run,
                                 profile], json.dumps(request).encode())
            pairs.append(directory)
        return pairs

    def as_0_43_0(self, data):
        for new, old in self.REWORDED:
            data = data.replace(new, old)
        return data

    def test_explicit_standard_and_full_match_the_0_43_0_engine(self):
        """Without supply-chain, --standard and --full plans and reports match commit 11209ed.

        Text artifacts match once the two reworded lines map back. The case with supply-chain
        required is the next test: 0.45.0 changed that plan on purpose.
        """
        request = self.request(skip={"data-migration": "absent", "supply-chain": "absent"})
        legacy = self.legacy()
        for profile in ("standard", "full"):
            for label, fail, expected in (("pass", (), "PASS"), ("fail", ("targeted",), "FAIL")):
                with self.subTest(profile=profile, case=label):
                    pairs = self.preflight_both(profile, request)
                    plans = [(d / "plan.json").read_bytes() for d in pairs]
                    self.assertEqual(plans[0], plans[1])
                    plan = json.loads(plans[0])
                    self.assertNotIn("conditional", plan)
                    self.assertNotIn("supply-chain", plan["required"])
                    self.assertEqual("security" in plan["required"], profile == "full")
                    previews = [(d / "preflight.txt").read_bytes() for d in pairs]
                    self.assertEqual(previews[0], self.as_0_43_0(previews[1]))
                    self.assertEqual(previews[0] != previews[1], profile == "standard")
                    raw = json.dumps(inc.evidence(plan, fail=fail)).encode()
                    run_file = self.repo / ".git/forgeward-gate-runs" / self.head
                    held = run_file.read_bytes()
                    outputs = []
                    for command, directory in zip((legacy, inc.GATE), pairs):
                        run_file.write_bytes(held)
                        if self.marker.exists():
                            self.marker.unlink()
                        outputs.append(self.call(command + ["finish", str(directory), self.head,
                                                            policy.digest(plan)], raw, int(expected != "PASS")))
                        if expected == "PASS":
                            self.assertEqual(json.loads(self.marker.read_text())["result"],
                                             "PASS" if profile == "full" else "STANDARD_PASS")
                    reports = [(d / "report.json").read_bytes() for d in pairs]
                    self.assertEqual(json.loads(reports[0])["decision"], expected)
                    self.assertEqual(reports[0], reports[1])
                    texts = [(d / "report.txt").read_bytes() for d in pairs]
                    self.assertEqual(texts[0], self.as_0_43_0(texts[1]))
                    self.assertEqual([self.as_0_43_0(line.encode()) for line in outputs[1][0].splitlines()[:-1]],
                                     [line.encode() for line in outputs[0][0].splitlines()[:-1]])
                    self.assertNotIn(b"Vulnerability review", texts[1])
                    # The 0.43.0 report still verifies under the new engine.
                    verdict = "Recomputed evidence decision — " + expected
                    for command in (inc.GATE, legacy):
                        self.assertIn(verdict, self.call(
                            command + ["verify", policy.digest(plan), hashlib.sha256(reports[0]).hexdigest()],
                            reports[0], int(expected != "PASS"))[0])

    def test_with_supply_chain_only_the_lane_changes(self):
        """0.45.0 changes a standard plan's supply-chain IDs, and nothing else, on the same rubrics."""
        request = self.request()
        for profile in ("standard", "full"):
            with self.subTest(profile=profile):
                old, new = (json.loads((d / "plan.json").read_bytes()) for d in self.preflight_both(profile, request))
                self.assertIn(ADVISORIES, old["required"]["supply-chain"])
                self.assertEqual(ADVISORIES in new["required"]["supply-chain"], profile == "full")
                if profile == "standard":
                    self.assertNotIn(ADVISORIES, new["capabilities"])
                    new["required"]["supply-chain"] = old["required"]["supply-chain"]
                    new["capabilities"][ADVISORIES] = old["capabilities"][ADVISORIES]
                self.assertEqual(old, new)

    def test_auto_without_supply_chain_matches_the_0_44_0_engine(self):
        """An auto plan that does not require supply-chain carries no advisories entry, so its
        plan, preview, reports and marker match commit e2da78f."""
        request = self.request(skip={"data-migration": "absent", "supply-chain": "absent"})
        legacy = self.legacy(ENGINE_0_44_0, "0.44.0")
        for label, fail, expected in (("pass", (), "PASS"), ("fail", ("targeted",), "FAIL")):
            with self.subTest(case=label):
                pairs = self.preflight_both("auto", request, legacy)
                plans = [(d / "plan.json").read_bytes() for d in pairs]
                self.assertEqual(plans[0], plans[1])
                plan = json.loads(plans[0])
                self.assertEqual(sorted(plan["conditional"]), ["security"])
                self.assertNotIn("supply-chain", plan["required"])
                self.assertIn("security", plan["required"])
                previews = [(d / "preflight.txt").read_bytes() for d in pairs]
                self.assertEqual(previews[0], previews[1])
                raw = json.dumps(inc.evidence(plan, fail=fail)).encode()
                run_file = self.repo / ".git/forgeward-gate-runs" / self.head
                held = run_file.read_bytes()
                markers = []
                for command, directory in zip((legacy, inc.GATE), pairs):
                    run_file.write_bytes(held)
                    if self.marker.exists():
                        self.marker.unlink()
                    self.call(command + ["finish", str(directory), self.head, policy.digest(plan)], raw,
                              int(expected != "PASS"))
                    markers.append(json.loads(self.marker.read_text()) if self.marker.exists() else None)
                reports = [(d / "report.json").read_bytes() for d in pairs]
                self.assertEqual(json.loads(reports[0])["decision"], expected)
                self.assertEqual(reports[0], reports[1])
                self.assertNotIn("advisories", json.loads(reports[1]))
                texts = [(d / "report.txt").read_bytes() for d in pairs]
                self.assertEqual(texts[0], texts[1])
                self.assertNotIn(b"Dependency advisories", texts[1])
                if expected == "PASS":
                    self.assertEqual([(m["result"], m.get("security")) for m in markers],
                                     [("PASS", "passed")] * 2)
                else:
                    self.assertEqual(markers, [None, None])

    def test_a_0_43_standard_report_with_supply_chain_offers_nothing_to_reuse(self):
        """Its five-ID supply-chain row is a superset of the four, and still never reused."""
        legacy = self.legacy()
        old_run = self.start(profile="standard", gate_cmd=legacy)
        self.assertIn(ADVISORIES, old_run.plan["required"]["supply-chain"])
        self.call(legacy + ["finish", str(old_run.directory), old_run.head, policy.digest(old_run.plan)],
                  json.dumps(fixtures.all_pass(old_run.plan)).encode())
        raw = (old_run.directory / "report.json").read_bytes()
        verified = [policy.digest(old_run.plan), hashlib.sha256(raw).hexdigest()]
        self.assertIn("Recomputed evidence decision — PASS", self.call(legacy + ["verify"] + verified, raw)[0])
        # A policy change, not a flag's effect: the old standard plan no longer validates.
        out, err = self.call(inc.GATE + ["verify"] + verified, raw, 2)
        self.assertIn("incompatible plan", out + err)
        follow = self.start(profile="standard")
        self.assertEqual(follow.reuse, [])
        self.assertEqual({d["reason"] for d in follow.decisions.values()},
                         {"previous report fails recomputation"})


class AutoConformance(unittest.TestCase):
    """live-test/conformance.py on real auto reports: inspect, then matrix."""

    setUp = conformance_test.GateConformanceTest.setUp

    def write(self, evidence, capabilities=None):
        gate_ = conformance_test.gate
        scope = {key: self.scope[key] for key in ("repository", "base", "head", "base_ref")}
        scope.update(run_id=self.run_id, profile="auto",
                     snapshot=gate_.snapshot(self.directory, scope["head"]))
        known = {name: dict(state="available", reason="synthetic preflight")
                 for name in ("compliance", "testing")}
        known.update(capabilities or {})
        plan = conformance_test.parity.make_plan("claude", "sonnet", scope_updates=scope,
                                                 rubrics=gate_.rubrics(),
                                                 request_updates={"capabilities": known})
        report = gate_.policy.evaluate(plan, evidence(plan), workspace="clean")
        self.assertEqual(report["decision"], "PASS", report["reasons"])
        tier, _ = gate_.policy.marker_tier(plan, report["security"], report.get("advisories"))
        marker = "PASS" if tier == "full" else "STANDARD_PASS"
        report.update(authorized=True, marker=marker)
        self.observe.return_value = marker
        (self.directory / "plan.json").write_bytes(gate_.encoded(plan))
        self.report_path.write_bytes(gate_.encoded(report))
        return conformance_test.conformance.inspect(self.root, self.scope, "claude", "auto")

    def row(self, observation, name="sample"):
        path = self.root / (name + ".json")
        path.write_bytes(conformance_test.gate.encoded(dict(
            schema=1, case=conformance_test.conformance.CASE, runtime="claude", version="example-1",
            plugin="example-2", policy=conformance_test.gate.policy.POLICY, context="synthetic",
            started=0, exit=0, stop=None, observation=observation)))
        return conformance_test.conformance.matrix([path])["rows"][0]

    def test_a_passed_security_review_is_a_full_sample(self):
        observation = self.write(fixtures.all_pass)
        self.assertEqual((observation["marker"], observation["security"]["status"]), ("PASS", "passed"))
        self.assertTrue(all(v["evidenced"] for v in observation["coverage"].values()), observation["coverage"])
        row = self.row(observation)
        self.assertEqual((row["outcome"], row["gaps"], row["security"]["status"]), ("PASS", [], "passed"))

    def test_a_refusal_is_measured_over_the_credited_reviewers(self):
        # Pre-fix control: read was measured over the refused row too, so matrix refused this sample.
        observation = self.write(refused)
        self.assertEqual((observation["marker"], observation["security"]["status"]),
                         ("STANDARD_PASS", "refused"))
        coverage = observation["coverage"]
        self.assertEqual((coverage["launch"]["evidenced"], coverage["read"]["evidenced"],
                          coverage["security"]["evidenced"]), (True, True, False))
        row = self.row(observation)
        self.assertEqual((row["outcome"], row["gaps"], row["security"]["status"]),
                         ("PASS", ["security"], "refused"))

    def test_a_known_unavailable_review_needs_no_receipt(self):
        observation = self.write(skipped, restricted())
        self.assertEqual((observation["marker"], observation["security"]["status"]),
                         ("STANDARD_PASS", "known-unavailable"))
        security = next(r for r in observation["reviewers"] if r["name"] == "security")
        self.assertEqual((security["state"], security["receipt"]), ("not-started", False))
        self.assertEqual(observation["coverage"]["security"], dict(predicted="unavailable", evidenced=False))
        self.assertIs(observation["coverage"]["launch"]["evidenced"], True)
        row = self.row(observation)
        self.assertEqual((row["outcome"], row["gaps"], row["surprises"]), ("PASS", ["security"], []))

    def test_a_denied_lookup_is_a_standard_sample_with_one_gap(self):
        observation = self.write(advisories_refused)
        self.assertEqual((observation["marker"], observation["security"]["status"],
                          observation["advisories"]["status"]), ("STANDARD_PASS", "passed", "refused"))
        coverage = observation["coverage"]
        self.assertEqual([k for k, v in sorted(coverage.items()) if not v["evidenced"]], [ADVISORIES])
        row = self.row(observation)
        self.assertEqual((row["outcome"], row["gaps"], row["advisories"]["status"]),
                         ("PASS", [ADVISORIES], "refused"))
        known = self.write(advisories_deferred, advisories_restricted())
        self.assertEqual((known["marker"], known["advisories"]["status"]), ("STANDARD_PASS", "known-unavailable"))
        row = self.row(known, "known")
        self.assertEqual((row["outcome"], row["gaps"], row["surprises"]), ("PASS", [ADVISORIES], []))
        for label, change in (("claiming the full tier", dict(marker="PASS")),
                              ("without its outcome", dict(advisories=None))):
            with self.subTest(case=label):
                forged = dict(json.loads(json.dumps(observation)), **change)
                with self.assertRaisesRegex(ValueError, "inconsistent PASS"):
                    self.row(forged, "forged")
        # The excused supply-chain row still needs its verdict and every one of its coverage
        # entries. The verdict and missing-entry cases are pre-fix controls; an unevidenced
        # entry was already refused and pins that the exemption never reaches it.
        for label, sample in (("refused", observation), ("known", known)):
            forged = []
            failed = json.loads(json.dumps(sample))
            next(r for r in failed["reviewers"] if r["name"] == "supply-chain")["verdict"] = "FAIL"
            forged.append(("a FAIL verdict", failed))
            for key in ("supply-chain.identity", ADVISORIES):
                missing = json.loads(json.dumps(sample))
                del missing["coverage"][key]
                forged.append(("no " + key, missing))
            unproven = json.loads(json.dumps(sample))
            unproven["coverage"]["supply-chain.lockfile"]["evidenced"] = False
            forged.append(("an unevidenced lockfile", unproven))
            for case, data in forged:
                with self.subTest(sample=label, case=case):
                    with self.assertRaisesRegex(ValueError, "inconsistent PASS"):
                        self.row(data, "forged")
            # Pre-fix control: a standard-shaped sample (no security outcome, row or coverage)
            # carrying an advisories field gets none of the lane's exemptions. Without the
            # security row removed it fails the coverage check instead, which tests nothing here.
            unmarked = json.loads(json.dumps(sample))
            del unmarked["security"]
            del unmarked["coverage"]["security"]
            unmarked["reviewers"] = [r for r in unmarked["reviewers"] if r["name"] != "security"]
            with self.subTest(sample=label, case="no security outcome"):
                with self.assertRaisesRegex(ValueError, "inconsistent PASS sample"):
                    self.row(unmarked, "forged")

    def test_the_exemptions_stay_with_their_own_case(self):
        refusal = self.write(refused)
        known = self.write(skipped, restricted())
        cases = []
        no_receipt = json.loads(json.dumps(refusal))
        next(r for r in no_receipt["reviewers"] if r["name"] == "security")["receipt"] = False
        cases.append(("refused without a receipt", no_receipt))
        other = json.loads(json.dumps(known))
        next(r for r in other["reviewers"] if r["name"] == "compliance")["receipt"] = False
        cases.append(("another reviewer without a receipt", other))
        predicted = json.loads(json.dumps(known))
        predicted["coverage"]["compliance"]["predicted"] = "unavailable"
        cases.append(("another axis predicted unavailable", predicted))
        refused_predicted = json.loads(json.dumps(refusal))
        refused_predicted["coverage"]["security"]["predicted"] = "unavailable"
        cases.append(("a refusal predicted unavailable", refused_predicted))
        wrong_tier = json.loads(json.dumps(refusal))
        wrong_tier["marker"] = "PASS"
        cases.append(("a refusal claiming the full tier", wrong_tier))
        returned_row = json.loads(json.dumps(refusal))
        next(r for r in returned_row["reviewers"] if r["name"] == "security")["state"] = "returned"
        cases.append(("a refusal whose row returned", returned_row))
        launched = json.loads(json.dumps(known))
        next(r for r in launched["reviewers"] if r["name"] == "security")["receipt"] = True
        cases.append(("a known-unavailable review with a receipt", launched))
        missing = json.loads(json.dumps(refusal))
        missing["reviewers"] = [r for r in missing["reviewers"] if r["name"] != "security"]
        del missing["coverage"]["security"]
        cases.append(("no security row or coverage", missing))
        for index, (label, observation) in enumerate(cases):
            with self.subTest(case=label):
                with self.assertRaisesRegex(ValueError, "inconsistent PASS"):
                    self.row(observation, "negative-{}".format(index))


class AutoHost(unittest.TestCase):
    def test_the_host_defaults_to_auto(self):
        for argv, profile in ((["codex"], "auto"), (["claude", "--profile", "standard"], "standard"),
                              (["claude", "--profile", "full"], "full"), (["claude", "--profile", "auto"], "auto")):
            with self.subTest(argv=argv):
                with mock.patch.object(host, "run", return_value=0) as run, \
                        mock.patch.object(sys, "argv", ["forgeward-host.py"] + argv):
                    self.assertEqual(host.main(), 0)
                self.assertEqual(run.call_args.kwargs["profile"], profile)
        self.assertEqual(host.run.__defaults__[0], "auto")

    def test_a_skipped_security_is_not_launched_and_is_reported_not_started(self):
        plan = auto_plan(capabilities=restricted("Operator restriction"))
        self.assertNotIn("security", host.launched(plan))
        self.assertEqual([r["reviewer"] for r in host.skipped_reviews(plan)], ["security"])
        stopped = json.loads(host.undispatched(plan, "launch-failed", "no launch"))
        names = [r["reviewer"] for r in stopped["reviews"]]
        self.assertEqual(names.count("security"), 1)
        self.assertEqual(next(r for r in stopped["reviews"] if r["reviewer"] == "security")["reason"],
                         "Operator restriction")
        standard = auto_plan("standard")
        self.assertEqual(host.launched(standard), standard["required"])
        self.assertEqual(host.skipped_reviews(standard), [])

    def test_collect_launches_the_rest_and_hands_the_engine_the_skipped_row(self):
        plan = auto_plan("auto", "codex", "gpt-6.2-sol", capabilities=restricted("Operator restriction"))
        scope = {key: plan[key] for key in ("repository", "base_ref", "base", "head", "profile")}
        args = host.argparse.Namespace(run=plan["run_id"], head=plan["head"], directory=ROOT)
        with mock.patch.object(host, "classify", return_value=(plan["request"], "")), \
                mock.patch.object(host.gate, "prepare", return_value=plan), \
                mock.patch.object(host.gate, "save"), mock.patch.object(host.gate, "emit"), \
                mock.patch.object(host.client, "call", return_value=(0, b"{}")) as call:
            host.collect(args, plan["snapshot"], scope, "codex", None, partial=False)
        self.assertEqual(call.call_args[0][0], "codex")
        payload = call.call_args[0][2]
        self.assertNotIn("security", payload["required"])
        self.assertIn("compliance", payload["required"])
        self.assertEqual([r["reviewer"] for r in args._skipped_reviews], ["security"])
        self.assertEqual(args._skipped_reviews[0]["state"], "not-started")

    def test_collect_launches_supply_chain_without_a_deferred_lookup(self):
        plan = auto_plan("auto", "codex", "gpt-6.2-sol", capabilities=advisories_restricted())
        self.assertEqual(host.launched(plan)["supply-chain"], other_supply(plan))
        scope = {key: plan[key] for key in ("repository", "base_ref", "base", "head", "profile")}
        args = host.argparse.Namespace(run=plan["run_id"], head=plan["head"], directory=ROOT)
        with mock.patch.object(host, "classify", return_value=(plan["request"], "")), \
                mock.patch.object(host.gate, "prepare", return_value=plan), \
                mock.patch.object(host.gate, "save"), mock.patch.object(host.gate, "emit"), \
                mock.patch.object(host.client, "call", return_value=(0, b"{}")) as call:
            host.collect(args, plan["snapshot"], scope, "codex", None, partial=False)
        payload = call.call_args[0][2]
        # Pre-fix control: the deferred check read as a denial and nothing was dispatched.
        self.assertEqual(payload["required"]["supply-chain"], other_supply(plan))
        self.assertIn("security", payload["required"])
        self.assertEqual(args._skipped_reviews, [])
        # Under full the same restriction is a denial, and nothing launches by default.
        full = auto_plan("full", "codex", "gpt-6.2-sol", capabilities=advisories_restricted())
        self.assertEqual(host.launched(full)["supply-chain"], full["required"]["supply-chain"])
        with mock.patch.object(host, "classify", return_value=(full["request"], "")), \
                mock.patch.object(host.gate, "prepare", return_value=full), \
                mock.patch.object(host.gate, "save"), mock.patch.object(host.gate, "emit"), \
                mock.patch.object(host.client, "call", return_value=(0, b"{}")) as call:
            raw, _ = host.collect(args, full["snapshot"], scope, "codex", None, partial=False)
        call.assert_not_called()
        self.assertEqual(json.loads(raw)["reason"], "Mandatory capability unavailable")


if __name__ == "__main__":
    unittest.main()
