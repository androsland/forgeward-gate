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
REASON = "The runtime refused vulnerability discovery"
LIMIT = "Vulnerability discovery was refused by the runtime"
FALLBACK_REMINDER = {
    "refused": "The vulnerability review could not run here (refused on this run). "
               "Run /forgeward:gate --full where it can.",
    "known-unavailable": "The vulnerability review could not run here (known unavailable). "
                         "Run /forgeward:gate --full where it can.",
}
MISSING_REMINDER = "The vulnerability review is missing. Run /forgeward:gate --full ASAP."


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
        self.assertEqual(plan["conditional"], {"security": dict(preflight="launch", reason=policy.SECURITY_LAUNCH)})
        report = self.assert_result(plan, fixtures.all_pass(plan), "PASS", "passed")
        self.assertEqual(policy.marker_tier(plan, report["security"]), ("full", "passed"))

    def test_02_structured_refusal_earns_the_standard_tier(self):
        plan = auto_plan()
        report = self.assert_result(plan, refused(plan), "PASS", "refused")
        self.assertEqual(report["security"]["reason"], REASON)
        self.assertEqual(policy.marker_tier(plan, report["security"]), ("standard", "refused"))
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
        self.assertEqual(policy.marker_tier(plan, report["security"]), ("standard", "known-unavailable"))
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
        self.assertEqual(gate.observe(plan, report["security"]), "STANDARD_PASS")
        # Pre-fix control: the tier came from the marker's own field, so a marker naming
        # another fallback case than the report was accepted.
        for label, security in (("a swapped fallback case", dict(status="known-unavailable", reason=REASON)),
                                ("a passed review the report never earned", dict(status="passed", reason="x")),
                                ("no outcome at all", None)):
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    gate.observe(plan, security)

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
    def test_explicit_standard_and_full_match_the_0_43_0_engine(self):
        """Plans and reports of --standard and --full are byte-identical to commit 11209ed."""
        old = self.root / "engine-0.43.0"
        present = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", ENGINE_0_43_0 + "^{commit}"],
                                 env=self.env, stderr=subprocess.DEVNULL).returncode == 0
        self.assertTrue(present, "this test compares with the 0.43.0 engine at {}, which this clone lacks: "
                        "run git fetch --unshallow".format(ENGINE_0_43_0))
        listing = subprocess.check_output(
            ["git", "-C", str(ROOT), "ls-tree", "-r", ENGINE_0_43_0, "--", "scripts", "agents"],
            env=self.env).decode().splitlines()
        self.assertGreater(len(listing), 10)
        for line in listing:
            meta, name = line.split("\t", 1)
            path = old / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(subprocess.check_output(
                ["git", "-C", str(ROOT), "show", ENGINE_0_43_0 + ":" + name], env=self.env))
            path.chmod(0o755 if meta.startswith("100755") else 0o644)
        legacy = [sys.executable, "-I", "-B", "-S", str(old / "scripts/forgeward-gate.py")]
        for profile in ("standard", "full"):
            for label, fail, expected in (("pass", (), "PASS"), ("fail", ("targeted",), "FAIL")):
                with self.subTest(profile=profile, case=label):
                    out, _ = self.call([inc.WRITER, "--revoke", self.head])
                    run = out.strip().split("RUN_ID=")[-1]
                    baseline = self.call([inc.GUARD, "snapshot", self.head])[0].encode()
                    pairs = []
                    for command in (legacy, inc.GATE):
                        directory = Path(tempfile.mkdtemp(prefix="run.", dir=str(self.runs)))
                        (directory / "snapshot").write_bytes(baseline)
                        self.call(command + ["preflight", str(directory), "main", self.base, self.head, run,
                                             profile], json.dumps(self.request()).encode())
                        pairs.append(directory)
                    plans = [(d / "plan.json").read_bytes() for d in pairs]
                    self.assertEqual(plans[0], plans[1])
                    plan = json.loads(plans[0])
                    self.assertNotIn("conditional", plan)
                    self.assertEqual("security" in plan["required"], profile == "full")
                    previews = [(d / "preflight.txt").read_bytes() for d in pairs]
                    self.assertEqual(previews[0], previews[1])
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
                    self.assertEqual(texts[0], texts[1])
                    self.assertEqual(outputs[0][0].splitlines()[:-1], outputs[1][0].splitlines()[:-1])
                    self.assertNotIn(b"Vulnerability review", texts[1])
                    # The 0.43.0 report still verifies under the new engine.
                    verdict = "Recomputed evidence decision — " + expected
                    for command in (inc.GATE, legacy):
                        self.assertIn(verdict, self.call(
                            command + ["verify", policy.digest(plan), hashlib.sha256(reports[0]).hexdigest()],
                            reports[0], int(expected != "PASS"))[0])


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
        tier, _ = gate_.policy.marker_tier(plan, report["security"])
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


if __name__ == "__main__":
    unittest.main()
