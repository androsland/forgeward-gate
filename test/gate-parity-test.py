from argparse import Namespace
import importlib.util
import json
import re
from pathlib import Path
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "forgeward_policy", str(ROOT / "scripts/forgeward_policy.py")
)
policy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(policy)
GATE_SPEC = importlib.util.spec_from_file_location(
    "forgeward_gate", str(ROOT / "scripts/forgeward-gate.py")
)
gate = importlib.util.module_from_spec(GATE_SPEC)
GATE_SPEC.loader.exec_module(gate)

LAUNCHES = (("claude", "sonnet"), ("codex", "gpt-6.2-sol"))
RUBRICS = {
    path.stem[:-len("-reviewer")]: "e" * 64
    for path in sorted((ROOT / "agents").glob("*-reviewer.md"))
}
STANDARD_REVIEWERS = set(RUBRICS) - {"api-contract", "data-migration", "security"}


def make_plan(runtime, model, scope_updates=None, request_updates=None, rubrics=None):
    scope = dict(
        repository="/example", base_ref="main", base="a" * 40, head="b" * 40,
        run_id="c" * 40, profile="standard", snapshot="d" * 64,
    )
    request = dict(
        runtime=runtime, model=model, selection="default", code="yes", tests="no",
        skip={"api-contract": "absent", "data-migration": "absent"},
        targeted=["gate"], capabilities={},
    )
    scope.update(scope_updates or {})
    request.update(request_updates or {})
    return policy.make_plan(scope, request, RUBRICS if rubrics is None else rubrics)


def decoded_strings(value):
    # Every decoded string in a report. A search of its JSON text cannot see a
    # control character, because json.dumps escapes it.
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from decoded_strings(key)
            yield from decoded_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from decoded_strings(item)


def returned_output(plan, reviewer, verdict="PASS", **updates):
    report = dict(
        plan_id=policy.digest(plan), reviewer=reviewer,
        completed=plan["required"][reviewer], limitations=[], findings=[],
    )
    report.update(updates)
    output = "FORGEWARD " + json.dumps(report)
    if verdict is not None:
        output += "\n{} VERDICT: {}".format(reviewer.upper(), verdict)
    return output


def all_pass(plan):
    # A client launches only the reviewers the plan runs; the engine inserts reused results.
    reused = policy.reused_names(plan)
    receipts = {}
    reviews = []
    for reviewer in sorted(set(plan["required"]) - reused):
        agent_id = "agent-" + reviewer
        receipts[reviewer] = dict(agent_id=agent_id, model=None, effort=None)
        reviews.append(dict(
            reviewer=reviewer, agent_id=agent_id, state="returned", reason="",
            output=returned_output(plan, reviewer),
        ))
    return dict(schema=1, plan_id=policy.digest(plan), outcome="finished", reason="",
                receipts=receipts, reviews=reviews)


def review(evidence, reviewer):
    return next(row for row in evidence["reviews"] if row["reviewer"] == reviewer)


def without_review(reviewer):
    def evidence_for(plan):
        evidence = all_pass(plan)
        evidence["reviews"].remove(review(evidence, reviewer))
        return evidence
    return evidence_for


def finding(severity):
    return dict(severity=severity, location="f:1", issue="example", fix="repair")


CREDENTIAL_SHAPED = "credential-shaped text"
FOREIGN_EMAIL = "email address outside the reserved domains"
CONTROL = "control or direction character"
# Ordinary reviewer sentences the screen rejects. DECISIONS.md ("the reviewer-output
# screen stays strict") accepts these false positives: every narrowing rule considered
# also let a real credential through.
KNOWN_FALSE_POSITIVES = (
    ("money and secret: not touched by the diff", CREDENTIAL_SHAPED),
    ("CSRF token: missing on the form", CREDENTIAL_SHAPED),
    ("password: never logged", CREDENTIAL_SHAPED),
    ("OAuth bearer tokens are not read here", CREDENTIAL_SHAPED),
    ("The fixture user parent@test.local signs in", FOREIGN_EMAIL),
    ("apiKey: omitted from the request", CREDENTIAL_SHAPED),
    ("API-key: omitted from the request", CREDENTIAL_SHAPED),
    ("**Secret: assessed, no finding.**", CREDENTIAL_SHAPED),
    ("**Secret = assessed, no finding.**", CREDENTIAL_SHAPED),
)
# The same content, written the way the verdict-format instruction asks.
SCREEN_SAFE = (
    "Classes: money (named), secret (found)",
    "secret class: not touched",
    "**Secret class: assessed, no finding.**",
    "The CSRF token is missing on the form.",
    "Passwords are never logged.",
    "A fixture address in the test.local domain signs in.",
)


class GateParityTest(unittest.TestCase):
    def assert_parity(self, decision, reason_patterns=(), evidence_for=all_pass,
                      workspace="clean", **plan_options):
        plans = [make_plan(runtime, model, **plan_options) for runtime, model in LAUNCHES]
        self.assertEqual(plans[0]["required"], plans[1]["required"])
        self.assertNotEqual(policy.digest(plans[0]), policy.digest(plans[1]))
        results = []
        for (runtime, _), plan in zip(LAUNCHES, plans):
            result = policy.evaluate(plan, evidence_for(plan), workspace=workspace)
            results.append(result)
            with self.subTest(runtime=runtime):
                self.assertEqual(result["decision"], decision, result["reasons"])
                reasons = "\n".join(result["reasons"]).lower()
                for pattern in reason_patterns:
                    self.assertRegex(reasons, pattern)
                self.assertIsNone(result["marker"])
                self.assertIs(result["authorized"], False)
        self.assertEqual(results[0]["decision"], results[1]["decision"])
        self.assertEqual(results[0]["reasons"], results[1]["reasons"])
        return results

    def test_complete_evidence_is_eligible_for_its_profile(self):
        self.assertEqual(len(STANDARD_REVIEWERS), 10)
        for profile, expected in (
            ("standard", STANDARD_REVIEWERS),
            ("full", STANDARD_REVIEWERS | {"security"}),
        ):
            with self.subTest(profile=profile):
                for runtime, model in LAUNCHES:
                    plan = make_plan(runtime, model, scope_updates={"profile": profile})
                    self.assertEqual(set(plan["required"]), expected)
                    for reviewer, coverage in plan["required"].items():
                        self.assertTrue(coverage, reviewer)
                self.assert_parity("PASS", ("complete coverage",), scope_updates={"profile": profile})

    def test_full_review_with_no_security_result_cannot_fall_back_to_standard(self):
        self.assert_parity(
            "INCOMPLETE", (r"security.*missing|missing.*security",),
            without_review("security"), scope_updates={"profile": "full"},
        )

    def test_eight_passes_and_two_missing_verdicts(self):
        def incident(plan):
            evidence = all_pass(plan)
            for reviewer in ("supply-chain", "targeted"):
                review(evidence, reviewer)["output"] = returned_output(
                    plan, reviewer, verdict=None, completed=[],
                    limitations=["mandatory check could not be measured"],
                )
            self.assertEqual(len(evidence["reviews"]), 10)
            self.assertEqual(sum(" VERDICT: PASS" in row["output"]
                                 for row in evidence["reviews"]), 8)
            return evidence

        results = self.assert_parity(
            "INCOMPLETE", ("supply-chain.*coverage", "supply-chain.*verdict",
                           "targeted.*coverage", "targeted.*verdict"), incident,
        )
        for result in results:
            self.assertEqual(sum(r["complete_pass"] for r in result["reviewers"]), 8)
            self.assertEqual({r["reviewer"] for r in result["reviewers"] if not r["complete_pass"]},
                             {"targeted", "supply-chain"})

    def test_a_passing_verdict_requires_full_coverage(self):
        def partial(plan):
            evidence = all_pass(plan)
            review(evidence, "supply-chain")["output"] = returned_output(
                plan, "supply-chain", completed=plan["required"]["supply-chain"][:-1],
            )
            return evidence

        self.assert_parity("INCOMPLETE", ("supply-chain", "coverage"), partial)

    def test_returned_output_requires_one_valid_report_and_verdict(self):
        cases = (
            ("missing report", lambda report, verdict: verdict, "report|forgeward"),
            ("invalid JSON", lambda report, verdict: "FORGEWARD {\n" + verdict,
             "report|json|forgeward"),
            ("duplicate JSON key", lambda report, verdict: (
                'FORGEWARD {"reviewer":"testing",' + report[len("FORGEWARD {"):] + "\n" + verdict
            ), "duplicate|report|json"),
            ("duplicate report", lambda report, verdict: "\n".join((report, report, verdict)),
             "report|forgeward"),
            ("indented duplicate", lambda report, verdict: "\n".join((report, "  " + report, verdict)),
             "duplicate"),
            ("misplaced statement", lambda report, verdict: "\n".join((report, "prose", verdict)),
             "verdict"),
            ("indented statement", lambda report, verdict: "  " + report + "\n" + verdict,
             "forgeward"),
            ("duplicate verdict", lambda report, verdict: "\n".join((report, verdict, verdict)),
             "verdict"),
            ("conflicting verdicts", lambda report, verdict: "\n".join((
                report, verdict, verdict.replace("PASS", "FAIL"),
            )), "verdict"),
            ("wrong verdict axis", lambda report, verdict: report + "\nCOMPLIANCE VERDICT: PASS",
             "verdict"),
        )
        for name, output_for, reason in cases:
            def malformed(plan):
                evidence = all_pass(plan)
                row = review(evidence, "testing")
                report, verdict = row["output"].splitlines()
                row["output"] = output_for(report, verdict)
                return evidence

            with self.subTest(case=name):
                self.assert_parity("INCOMPLETE", ("testing", reason), malformed)

    def test_review_and_receipt_accounting(self):
        def duplicate_review(evidence):
            evidence["reviews"].append(dict(review(evidence, "testing")))

        def missing_receipt(evidence):
            del evidence["receipts"]["testing"]

        def wrong_agent(evidence):
            review(evidence, "testing")["agent_id"] = evidence["receipts"]["compliance"]["agent_id"]

        for change, reason in (
            (duplicate_review, "duplicate"), (missing_receipt, "receipt"),
            (wrong_agent, "agent|receipt"),
        ):
            def altered(plan):
                evidence = all_pass(plan)
                change(evidence)
                return evidence

            with self.subTest(case=change.__name__):
                self.assert_parity("INCOMPLETE", ("testing", reason), altered)

    def test_unmeasured_fail_is_incomplete(self):
        def unreadable(plan):
            evidence = all_pass(plan)
            review(evidence, "testing")["output"] = returned_output(
                plan, "testing", verdict="FAIL", completed=[],
            )
            return evidence

        self.assert_parity("INCOMPLETE", ("testing", "coverage|verdict|block"), unreadable)

    def test_blockers_override_passing_verdict_and_missing_coverage(self):
        for severity in ("High", "Critical"):
            def conflicting(plan):
                evidence = without_review("testing")(plan)
                review(evidence, "maintainability")["output"] = returned_output(
                    plan, "maintainability", findings=[finding(severity)],
                )
                return evidence

            with self.subTest(severity=severity):
                self.assert_parity(
                    "FAIL", ("maintainability.*finding", "maintainability.*verdict", "testing.*missing"),
                    conflicting,
                )

    def test_medium_and_low_findings_with_optional_limit_are_eligible(self):
        limitations = ["rendered contrast was not measured"]
        findings = [finding("Medium"), finding("Low")]

        def nonblocking(plan):
            evidence = all_pass(plan)
            review(evidence, "accessibility")["output"] = returned_output(
                plan, "accessibility", limitations=limitations, findings=findings,
            )
            return evidence

        for result in self.assert_parity("PASS", evidence_for=nonblocking):
            row = next(row for row in result["reviewers"] if row["reviewer"] == "accessibility")
            self.assertEqual(row["findings"], findings)
            self.assertEqual(row["limitations"], limitations)

    def test_replay_under_changed_head_base_run_profile_or_rubrics(self):
        changed_rubrics = dict(RUBRICS, testing="f" * 64)
        cases = (
            ("head", {"scope_updates": {"head": "1" * 40}}),
            ("base", {"scope_updates": {"base": "2" * 40}}),
            ("run", {"scope_updates": {"run_id": "3" * 40}}),
            ("profile", {"scope_updates": {"profile": "full"}}),
            ("rubrics", {"rubrics": changed_rubrics}),
        )
        for name, plan_options in cases:
            results = []
            for runtime, model in LAUNCHES:
                original = make_plan(runtime, model)
                changed = make_plan(runtime, model, **plan_options)
                self.assertNotEqual(policy.digest(original), policy.digest(changed))
                evidence = all_pass(original)
                result = policy.evaluate(changed, evidence, workspace="clean")
                results.append((result["decision"], result["reasons"]))
                with self.subTest(change=name, runtime=runtime):
                    self.assertEqual(result["decision"], "INCOMPLETE", result["reasons"])
                    self.assertRegex("\n".join(result["reasons"]).lower(), "plan|digest")
                    self.assertIsNone(result["marker"])
                    self.assertIs(result["authorized"], False)
            self.assertEqual(*results)

    def test_correct_envelope_does_not_make_a_stale_report_current(self):
        def stale_report(plan):
            evidence = all_pass(plan)
            review(evidence, "testing")["output"] = returned_output(
                plan, "testing", plan_id="f" * 64,
            )
            return evidence

        self.assert_parity("INCOMPLETE", ("testing", "plan|digest"), stale_report)

    def test_blockers_survive_unrelated_errors_and_ambiguous_results(self):
        for defect in ("extra receipt", "duplicate review", "bad finding", "conflict", "bad reason"):
            def example(plan):
                evidence = all_pass(plan)
                name = "testing"
                if defect == "bad reason":
                    evidence["reason"] = None
                if defect == "extra receipt":
                    evidence["receipts"]["unknown"] = {}
                if defect == "duplicate review":
                    evidence["reviews"].append(dict(review(evidence, name)))
                if defect == "conflict":
                    evidence["receipts"][name]["effort"] = "low"
                items = [{}] if defect == "bad finding" else []
                items.append(finding("High"))
                review(evidence, name)["output"] = returned_output(
                    plan, name, verdict="FAIL", findings=items)
                evidence["reviews"].reverse()
                return evidence

            with self.subTest(defect=defect):
                results = self.assert_parity("ERROR" if defect == "conflict" else "FAIL",
                                             ("testing.*high",), example)
                for result in results:
                    self.assertIn(finding("High"), [f for row in result["reviewers"]
                                                   for f in row["findings"]])

    def test_profile_and_coverage_requirements_cannot_be_waived(self):
        for runtime, model in LAUNCHES:
            for name in ("compliance", "testing", "maintainability", "security", "unlisted"):
                with self.assertRaisesRegex(ValueError, "skip"):
                    make_plan(runtime, model, request_updates={"skip": {name: "absent"}})
            plan = make_plan(runtime, model, request_updates={
                "code": "unknown", "tests": "no", "targeted": [],
            })
            self.assertEqual(len(plan["required"]["targeted"]), 4)
            # Standard defers the advisory lookup with the vulnerability review; the rest stay mandatory.
            self.assertEqual(plan["required"]["supply-chain"], ["supply-chain." + c for c in
                                                                 ("identity", "licensing", "install", "lockfile")])
            for profile in ("full", "auto"):
                self.assertEqual(make_plan(runtime, model, scope_updates={"profile": profile})[
                    "required"]["supply-chain"], ["supply-chain." + c for c in policy.SUPPLY])
            self.assertIn("testing", plan["required"])
            self.assertIn("maintainability", plan["required"])
            self.assertEqual(plan["achievable"], "unknown")
            positive = {key: dict(state="available", reason="observed")
                        for key in plan["capabilities"]}
            self.assertEqual(make_plan(runtime, model, request_updates={
                "capabilities": positive, "targeted": []})["achievable"], "yes")

    def test_no_default_clean_workspace_or_user_selected_quorum(self):
        for config in LAUNCHES:
            plan = make_plan(*config)
            result = policy.evaluate(plan, all_pass(plan))
            self.assertEqual(result["decision"], "ERROR")
            self.assertIn("workspace unchecked", result["reasons"])
            del plan["required"]["testing"]
            with self.assertRaisesRegex(ValueError, "incompatible plan"):
                policy.evaluate(plan, all_pass(plan), workspace="clean")

    def test_resolution_failure_cannot_be_overridden_by_positive_observations(self):
        plan = make_plan("codex", None, request_updates={
            "selection": "missing catalog",
            "capabilities": {"launch": {"state": "available", "reason": "launch tool exists"}},
        })
        self.assertEqual(plan["achievable"], "no")
        self.assertEqual(plan["capabilities"]["launch"]["reason"], "missing catalog")
        result = policy.evaluate(plan, all_pass(plan), workspace="clean")
        self.assertEqual(result["decision"], "UNAVAILABLE")
        self.assertIn("missing catalog", " ".join(result["reasons"]))

    def test_inline_transport_preserves_quoted_markdown_and_all_verdict_lines(self):
        def transported(plan):
            evidence = all_pass(plan)
            item = review(evidence, "testing")
            original = item["output"].replace("\n", "\r\n") + "\r\n"
            item["output"] = "Forgeward gate review of `$example` and O'Brien.\n" + original
            payload = json.dumps(evidence)
            for char in ("`", "$", "'"):
                payload = payload.replace(char, "\\u%04x" % ord(char))
            recovered = policy.parse(payload.encode())
            self.assertEqual(evidence, recovered)
            report = policy.evaluate(plan, recovered, workspace="clean")
            self.assertEqual(review(report["evidence"], "testing")["output"], original)
            self.assertEqual(policy.evaluate(plan, report["evidence"], workspace="clean"), report)
            return recovered

        self.assert_parity("PASS", evidence_for=transported)

    def test_rejected_fields_are_not_retained_and_peer_blockers_survive(self):
        private = "-----BEGIN PRIVATE KEY-----"
        for defect, diagnostic in (
            ("envelope", "invalid evidence fields"),
            ("receipt", "invalid launch receipt"),
            ("row", "invalid result fields"),
            ("statement", "invalid review fields"),
            ("finding", "invalid issue"),
            ("limitation", "invalid limitation"),
            ("reason", "invalid run reason"),
            ("oversize", "invalid output"),
        ):
            def contaminated(plan):
                evidence = all_pass(plan)
                item = review(evidence, "testing")
                if defect == "envelope":
                    evidence["unexpected"] = private
                elif defect == "receipt":
                    evidence["receipts"]["testing"]["unexpected"] = private
                elif defect == "row":
                    item["unexpected"] = private
                elif defect == "statement":
                    item["output"] = returned_output(plan, "testing", unexpected=private).replace(
                        private, r"\u002d" + private[1:])
                elif defect in ("finding", "limitation"):
                    bad = "password=synthetic-fixture-private"
                    updates = (dict(findings=[dict(finding("Medium"), issue=bad)]) if defect == "finding"
                               else dict(limitations=[bad]))
                    item["output"] = returned_output(plan, "testing", **updates).replace(
                        bad, r"\u0070" + bad[1:])
                elif defect == "reason":
                    evidence["reason"] = private
                else:
                    item["output"] = "oversize-preamble" + "é" * (policy.MAX_TEXT_BYTES // 2) + item["output"]
                review(evidence, "maintainability")["output"] = returned_output(
                    plan, "maintainability", verdict="FAIL", findings=[finding("High")])
                return evidence

            with self.subTest(defect=defect):
                for result in self.assert_parity("FAIL", (diagnostic, "maintainability.*high"), contaminated):
                    self.assertIsNone(result["evidence"])
                    retained = json.dumps(result)
                    for rejected in (private, "synthetic-fixture-private", "oversize-preamble"):
                        self.assertNotIn(rejected, retained)
                    self.assertIn(finding("High"), [f for row in result["reviewers"] for f in row["findings"]])

    def test_safe_scope_text_and_prohibited_data(self):
        safe = (
            "/tmp/Forgeward gate café/src/token:42",
            r"C:\Windows Worktree\auth\passwords.txt",
            "References @scope/package and fixture@example.invalid.\r\n\t",
        )
        for path in safe:
            self.assertTrue(policy.safe_text(path))
            self.assert_parity("PASS", scope_updates={"repository": path})
        for rejected in (
            "nested\x1b[31m",
            "misleading\u202e",
            "-----BEGIN OPENSSH PRIVATE KEY-----",
            "Authorization: Bearer synthetic-fixture-token",
            'API_TOKEN = "synthetic-fixture-token"',
            "owner@personal.examplecorp.com",
            "é" * (policy.MAX_TEXT_BYTES // 2 + 1),
        ):
            with self.subTest(rejected=rejected[:50]):
                self.assertFalse(policy.safe_text(rejected))
                with self.assertRaisesRegex(ValueError, "invalid repository"):
                    make_plan(*LAUNCHES[0], scope_updates={"repository": rejected})
                with self.assertRaisesRegex(ValueError, "invalid capability reason"):
                    make_plan(*LAUNCHES[0], request_updates={"capabilities": {
                        "read": dict(state="unavailable", reason=rejected)}})

    def test_unsafe_preamble_or_sibling_finding_preserves_safe_blockers(self):
        leaked = "password=synthetic-fixture-private"
        for preamble in (True, False):
            def contaminated(plan):
                evidence = all_pass(plan)
                findings = [finding("High")]
                if not preamble:
                    findings.insert(0, dict(finding("Medium"), issue=leaked))
                output = returned_output(plan, "testing", verdict="FAIL", findings=findings)
                review(evidence, "testing")["output"] = leaked + "\n" + output if preamble else output
                return evidence

            with self.subTest(preamble=preamble):
                for report in self.assert_parity("FAIL", ("testing.*high", "invalid output"), contaminated):
                    self.assertIsNone(report["evidence"])
                    self.assertNotIn(leaked, json.dumps(report))
                    testing = next(row for row in report["reviewers"] if row["reviewer"] == "testing")
                    self.assertEqual(testing["findings"], [finding("High")])

    def test_malformed_statement_preserves_only_bound_findings(self):
        private = "-----BEGIN PRIVATE KEY-----"
        for field, value, bound in (
            ("unexpected", private, True),
            ("completed", None, True),
            ("limitations", None, True),
            ("reviewer", None, False),
            ("plan_id", "f" * 64, False),
        ):
            def contaminated(plan):
                evidence = all_pass(plan)
                statement, verdict = returned_output(
                    plan, "testing", verdict="FAIL", findings=[finding("High")]).splitlines()
                record = json.loads(statement[len("FORGEWARD "):])
                if value is None:
                    del record[field]
                else:
                    record[field] = value
                review(evidence, "testing")["output"] = "FORGEWARD " + json.dumps(record) + "\n" + verdict
                return evidence

            with self.subTest(field=field):
                decision = "FAIL" if bound else "INCOMPLETE"
                diagnostic = "invalid review fields" if bound else "wrong reviewer or plan_id"
                for report in self.assert_parity(decision, (diagnostic,), contaminated):
                    self.assertIsNone(report["evidence"])
                    self.assertNotIn(private, json.dumps(report))
                    testing = next(row for row in report["reviewers"] if row["reviewer"] == "testing")
                    self.assertEqual(testing["findings"], [finding("High")] if bound else [])
                    self.assertFalse(testing["complete_pass"])

    def test_malformed_receipt_preserves_only_bound_findings(self):
        private = "-----BEGIN PRIVATE KEY-----"
        for defect, decision, bound, diagnostic in (
            ("extra", "FAIL", True, "invalid launch receipt"),
            ("missing model", "FAIL", True, "invalid launch receipt"),
            ("extra with conflict", "ERROR", True, "conflicting launch effort"),
            ("missing agent", "INCOMPLETE", False, "invalid launch receipt"),
            ("mismatched agent", "INCOMPLETE", False, "wrong agent id"),
        ):
            def contaminated(plan):
                evidence = all_pass(plan)
                receipt = evidence["receipts"]["testing"]
                if defect != "missing model":
                    receipt["unexpected"] = private
                if defect == "missing model":
                    del receipt["model"]
                elif defect == "extra with conflict":
                    receipt["effort"] = "low"
                elif defect == "missing agent":
                    del receipt["agent_id"]
                elif defect == "mismatched agent":
                    receipt["agent_id"] = "different-agent"
                review(evidence, "testing")["output"] = returned_output(
                    plan, "testing", verdict="FAIL", findings=[finding("High")])
                return evidence

            with self.subTest(defect=defect):
                for report in self.assert_parity(decision, ("invalid launch receipt", diagnostic), contaminated):
                    self.assertIsNone(report["evidence"])
                    self.assertNotIn(private, json.dumps(report))
                    testing = next(row for row in report["reviewers"] if row["reviewer"] == "testing")
                    self.assertEqual(testing["findings"], [finding("High")] if bound else [])
                    self.assertFalse(testing["complete_pass"])

    def test_finish_input_size_limit_still_checks_workspace_and_revokes(self):
        plan = make_plan(*LAUNCHES[0])
        args = Namespace(directory=Path("/example-run"), head=plan["head"], plan_id=policy.digest(plan))
        valid = gate.encoded(all_pass(plan))
        over_limit = valid + b" " * (gate.MAX_INPUT_BYTES + 1 - len(valid))
        for from_stdin in (True, False):
            with self.subTest(from_stdin=from_stdin):
                stream = mock.Mock()
                stream.buffer.read.return_value = over_limit
                with mock.patch.object(gate.sys, "stdin", stream), \
                        mock.patch.object(gate, "load_plan", return_value=plan), \
                        mock.patch.object(gate, "worktree", return_value=plan["repository"]), \
                        mock.patch.object(gate, "snapshot", return_value=plan["snapshot"]), \
                        mock.patch.object(gate, "helper", side_effect=[0]) as helper, \
                        mock.patch.object(gate, "helper_output", side_effect=[(0, b"")]) as revoke, \
                        mock.patch.object(gate, "persist", return_value=("report", "digest")) as persist, \
                        mock.patch.object(gate, "emit"):
                    self.assertEqual(gate.finish(args, None if from_stdin else over_limit), 1)
                self.assertEqual(helper.call_args_list, [
                    mock.call("workspace-guard", "check", (args.directory / "snapshot").as_posix()),
                ])
                self.assertEqual(revoke.call_args_list, [mock.call("write-marker", "--revoke", args.head)])
                report = persist.call_args[0][1]
                self.assertIn("input exceeds 1 MiB", report["reasons"])
                self.assertIsNone(report["evidence"])
                self.assertFalse(report["authorized"])
                if from_stdin:
                    stream.buffer.read.assert_called_once_with(gate.MAX_INPUT_BYTES + 1)
                else:
                    stream.buffer.read.assert_not_called()
        with self.assertRaisesRegex(ValueError, "input exceeds 1 MiB"):
            gate.prepare(None, over_limit)

    def test_finish_distinguishes_input_failure_from_empty_input_and_cancelled_evidence(self):
        plan = make_plan(*LAUNCHES[0])
        args = Namespace(directory=Path("/example-run"), head=plan["head"], plan_id=policy.digest(plan))
        cancelled = dict(all_pass(plan), outcome="cancelled", reason="Operator cancelled")
        detail = "client detail that must not appear"
        cases = (
            (OSError(detail), 0, "ERROR", "INCOMPLETE", "Could not read evidence input"),
            (OSError(detail), 1, "ERROR", "ERROR", "Could not read evidence input"),
            (KeyboardInterrupt(detail), 0, "ERROR", "INCOMPLETE", "Evidence input interrupted"),
            (KeyboardInterrupt(detail), 1, "ERROR", "ERROR", "Evidence input interrupted"),
            (b"", 0, "INCOMPLETE", "INCOMPLETE", "malformed JSON evidence"),
            (gate.encoded(cancelled), 0, "CANCELLED", "CANCELLED", "cancelled — Operator cancelled"),
        )
        for data, guard_status, decision, evidence_decision, diagnostic in cases:
            with self.subTest(data=type(data).__name__, guard_status=guard_status, decision=decision):
                stream = mock.Mock()
                if isinstance(data, BaseException):
                    stream.buffer.read.side_effect = data
                else:
                    stream.buffer.read.return_value = data
                with mock.patch.object(gate.sys, "stdin", stream), \
                        mock.patch.object(gate, "load_plan", return_value=plan), \
                        mock.patch.object(gate, "worktree", return_value=plan["repository"]), \
                        mock.patch.object(gate, "snapshot", return_value=plan["snapshot"]), \
                        mock.patch.object(gate, "helper", side_effect=[guard_status]) as helper, \
                        mock.patch.object(gate, "helper_output", side_effect=[(0, b"")]) as revoke, \
                        mock.patch.object(gate, "persist", return_value=("report", "digest")) as persist, \
                        mock.patch.object(gate, "emit"):
                    self.assertEqual(gate.finish(args), 1)
                self.assertEqual(helper.call_args_list, [
                    mock.call("workspace-guard", "check", (args.directory / "snapshot").as_posix()),
                ])
                self.assertEqual(revoke.call_args_list, [mock.call("write-marker", "--revoke", args.head)])
                report = persist.call_args[0][1]
                self.assertIn(diagnostic, report["reasons"])
                self.assertNotIn(detail, json.dumps(report))
                self.assertEqual(report["workspace"], "changed" if guard_status else "clean")
                self.assertEqual(report["decision"], decision)
                self.assertEqual(report["evidence_decision"], evidence_decision)
                self.assertEqual(report["evidence"], cancelled if decision == "CANCELLED" else None)
                self.assertIsNone(report["marker"])
                self.assertFalse(report["authorized"])

    def test_failed_terminal_revoke_reports_earlier_pass_risk(self):
        plan = make_plan(*LAUNCHES[0])
        args = Namespace(directory=Path("/example-run"), head=plan["head"], plan_id=policy.digest(plan))
        raw = gate.encoded(without_review("testing")(plan))
        with mock.patch.object(gate, "load_plan", return_value=plan), \
                mock.patch.object(gate, "worktree", return_value=plan["repository"]), \
                mock.patch.object(gate, "snapshot", return_value=plan["snapshot"]), \
                mock.patch.object(gate, "helper", side_effect=[0]), \
                mock.patch.object(gate, "helper_output", side_effect=OSError()) as helper, \
                mock.patch.object(gate, "persist", return_value=("report", "digest")) as persist, \
                mock.patch.object(gate, "emit"), mock.patch.object(gate.sys, "stderr") as stderr:
            self.assertEqual(gate.finish(args, raw), 1)
        helper.assert_called_with("write-marker", "--revoke", args.head)
        report = persist.call_args[0][1]
        self.assertEqual(report["decision"], "ERROR")
        self.assertEqual(report["evidence_decision"], "INCOMPLETE")
        self.assertIsNone(report["marker"])
        self.assertFalse(report["authorized"])
        warning = "Revocation failed. An earlier PASS may still authorize a push."
        self.assertIn(warning, report["reasons"])
        stderr.write.assert_any_call(warning)

    def test_codex_matches_the_stable_model_resolver(self):
        for model in ("gpt-6-preview", "gpt-6-beta", "gpt-latest", "gpt-6-sol-preview"):
            with self.assertRaisesRegex(ValueError, "selected model"):
                make_plan("codex", model)

    def test_incompatible_policy_version_cannot_supply_current_evidence(self):
        def old_policy_evidence(plan):
            previous = dict(plan, policy="forgeward/0")
            self.assertEqual(policy.validate_plan(plan, RUBRICS), plan)
            with self.assertRaisesRegex(ValueError, "policy"):
                policy.validate_plan(previous, RUBRICS)
            return all_pass(previous)

        self.assert_parity("INCOMPLETE", ("plan_id",), old_policy_evidence)

    def test_non_returned_review_states(self):
        for state, expected in (
            ("not-started", "INCOMPLETE"), ("stopped", "INCOMPLETE"),
            ("unconfirmed", "INCOMPLETE"), ("errored", "ERROR"),
        ):
            def unfinished(plan):
                evidence = all_pass(plan)
                row = review(evidence, "testing")
                row.update(state=state, reason="synthetic teardown", output="")
                if state == "not-started":
                    del evidence["receipts"]["testing"]
                    row["agent_id"] = None
                return evidence

            with self.subTest(state=state):
                self.assert_parity(expected, ("testing.*" + state,), unfinished)

    def test_known_unavailability_precedes_incomplete_evidence(self):
        plan = make_plan(*LAUNCHES[0])
        coverage = plan["required"]["testing"][0]
        request = {"capabilities": {coverage: dict(state="unavailable", reason="client limitation")}}
        self.assert_parity(
            "UNAVAILABLE", (coverage + ".*unavailable.*client limitation", "testing.*missing"),
            without_review("testing"), request_updates=request,
        )

    def test_workspace_and_terminal_outcomes_precede_findings(self):
        cases = (
            ("clean", "finished", "FAIL", "block|high"),
            ("clean", "cancelled", "CANCELLED", "cancel"),
            ("clean", "launch-failed", "ERROR", "launch"),
            ("changed", "cancelled", "ERROR", "workspace"),
            ("unchecked", "finished", "ERROR", "workspace"),
        )
        for workspace, outcome, expected, reason in cases:
            def terminal(plan):
                evidence = all_pass(plan)
                review(evidence, "maintainability")["output"] = returned_output(
                    plan, "maintainability", verdict="FAIL", findings=[finding("Critical")],
                )
                evidence["outcome"] = outcome
                if outcome != "finished":
                    evidence["reason"] = "synthetic " + outcome
                return evidence

            with self.subTest(workspace=workspace, outcome=outcome):
                results = self.assert_parity(expected, (reason,), terminal, workspace=workspace)
                for result in results:
                    row = next(row for row in result["reviewers"] if row["reviewer"] == "maintainability")
                    self.assertEqual(row["findings"], [finding("Critical")])

    # Pre-fix control: at 86ce684 every one of these read the bare "invalid output".
    def test_screen_rejection_names_the_check_and_line_never_the_text(self):
        cases = KNOWN_FALSE_POSITIVES + (
            ("A misleading\u202e direction override", CONTROL),
            ("An embedded\x1b[31m escape", CONTROL),
        )
        for text, check in cases:
            for preamble, newline in ((0, "\n"), (2, "\n"), (3, "\r\n")):
                def contaminated(plan):
                    evidence = all_pass(plan)
                    item = review(evidence, "testing")
                    lines = ["Synthetic preamble."] * preamble + [text]
                    item["output"] = newline.join(lines) + newline + item["output"]
                    return evidence

                reason = "testing — invalid output: {} on line {}".format(check, preamble + 1)
                with self.subTest(text=text, preamble=preamble, newline=newline):
                    for result in self.assert_parity("INCOMPLETE", (), contaminated):
                        self.assertIn(reason, result["reasons"])
                        self.assertNotIn("invalid output", [r.split(" — ", 1)[1]
                                                            for r in result["reasons"] if " — " in r])
                        self.assertTrue(policy.safe_text(reason))
                        match = (policy.UNSAFE_CHAR.search(text) or policy.CREDENTIAL.search(text) or
                                 policy.EMAIL.search(text))
                        for retained in decoded_strings(result):
                            self.assertNotIn(text, retained)
                            self.assertNotIn(match[0], retained)

    # Pre-fix control: the oversize path also read the bare "invalid output".
    def test_oversize_output_names_the_size_check(self):
        def oversize(plan):
            evidence = all_pass(plan)
            item = review(evidence, "testing")
            item["output"] = "é" * (policy.MAX_TEXT_BYTES // 2) + item["output"]
            return evidence

        for result in self.assert_parity("INCOMPLETE", (), oversize):
            self.assertIn("testing — invalid output: over 128 KiB", result["reasons"])

    # Pre-fix control: statement fields read "invalid issue" with no check or line.
    def test_statement_field_rejection_names_the_check_and_its_line_in_the_field(self):
        hidden = "password=synthetic-fixture-private"
        for field, label, updates in (
            ("issue", "issue", lambda bad: dict(findings=[dict(finding("Medium"), issue=bad)])),
            ("limitation", "limitation", lambda bad: dict(limitations=[bad])),
        ):
            def escaped(plan):
                evidence = all_pass(plan)
                # The JSON escape keeps the raw reply clean, so only the decoded field trips.
                bad = "First line of the field.\n" + hidden
                review(evidence, "testing")["output"] = returned_output(
                    plan, "testing", **updates(bad)).replace(hidden, r"\u0070" + hidden[1:])
                return evidence

            reason = "testing — invalid {}: {} on line 2 of the field".format(label, CREDENTIAL_SHAPED)
            with self.subTest(field=field):
                for result in self.assert_parity("INCOMPLETE", (), escaped):
                    self.assertIn(reason, result["reasons"])
                    self.assertNotIn("synthetic-fixture-private", json.dumps(result))

    def test_screen_helper_reports_check_and_line_and_agrees_with_safe_text(self):
        for text, expected in (
            ("clean\ntext", None),
            ("one\ntwo\npassword: never logged", (CREDENTIAL_SHAPED, 3)),
            ("one\r\ntwo\rthree parent@test.local", (FOREIGN_EMAIL, 3)),
            ("fine\nbad\x07", (CONTROL, 2)),
            ("é" * (policy.MAX_TEXT_BYTES // 2 + 1), ("over 128 KiB", None)),
            (None, ("not a string", None)),
        ):
            with self.subTest(text=repr(text)[:40]):
                self.assertEqual(policy.screen(text), expected)
                self.assertIs(policy.safe_text(text), expected is None)

    # Pins, not pre-fix controls: these are green at 86ce684 by construction. They hold
    # decision 1 in place: the screen stays exactly as strict, false positives included.
    def test_known_false_positives_stay_rejected_and_rewritten_sentences_stay_safe(self):
        for text, check in KNOWN_FALSE_POSITIVES:
            with self.subTest(rejected=text):
                self.assertFalse(policy.safe_text(text))
        for text in SCREEN_SAFE:
            def prose(plan):
                evidence = all_pass(plan)
                item = review(evidence, "testing")
                item["output"] = text + "\n" + item["output"]
                return evidence

            with self.subTest(safe=text):
                self.assertTrue(policy.safe_text(text))
                self.assert_parity("PASS", evidence_for=prose)

    # Pin, not a pre-fix control: green at 9a64f07. A targeted reply headed with a
    # class label voided the whole review, and the label it is told to use does not.
    def test_targeted_class_label_with_a_colon_voids_the_reply_and_the_class_word_does_not(self):
        def headed(label):
            def evidence_for(plan):
                evidence = all_pass(plan)
                item = review(evidence, "targeted")
                item["output"] = "Classes: gate (named), secret (found)\n\n{}\n{}".format(
                    label, item["output"])
                return evidence
            return evidence_for

        label = "**Secret: assessed, no finding.**"
        for result in self.assert_parity("INCOMPLETE", (), headed(label)):
            self.assertIn("targeted — invalid output: {} on line 3".format(CREDENTIAL_SHAPED),
                          result["reasons"])
            for retained in decoded_strings(result):
                self.assertNotIn(label, retained)
        self.assert_parity("PASS", evidence_for=headed("**Secret class: assessed, no finding.**"))

    # Pre-fix control: at 9a64f07 the rubric covered only a class ruled out and gave no
    # bold example. The examples are read from the rubric, never copied, so an edit
    # that makes one unsafe reddens here.
    def test_targeted_rubric_class_label_examples_are_safe_and_cover_assessed_classes(self):
        text = (ROOT / "agents/targeted-reviewer.md").read_text(encoding="utf-8")
        section = text.split("\n## Output format\n", 1)[1].split("\n## ", 1)[0]
        paragraph = next(block for block in section.split("\n\n")
                         if block.startswith("Open with one line"))
        prose = " ".join(paragraph.split())
        for phrase in ("Never write a class name followed by a colon or an equals sign",
                       "assessed", "ruled it out", "a heading", "a bold label", "a list label"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prose)
        # Every quoted span is screened, not only the class examples: a reviewer may
        # echo any of them, the illustrative `secret:` included. Spans are read from the
        # joined prose, so one the rubric wraps across lines is still screened.
        spans = re.findall(r"`([^`]+)`", prose)
        examples = [span for span in spans if "class" in span.lower()]
        self.assertGreaterEqual(len(examples), 3)
        self.assertTrue(any(span.startswith("**") and span.endswith("**") for span in examples))
        for span in spans:
            def opened(plan):
                evidence = all_pass(plan)
                item = review(evidence, "targeted")
                item["output"] = span + "\n" + item["output"]
                return evidence

            with self.subTest(example=span):
                self.assertTrue(policy.safe_text(span))
                self.assert_parity("PASS", evidence_for=opened)

    def returned_row(self, state="returned"):
        return dict(reviewer="testing", state=state, completed=[], limitations=[],
                    findings=[], reasons=[], verdict=None)

    # Pre-fix control: at 86ce684 each of these was "expected FORGEWARD before final verdict".
    def test_blank_lines_around_the_final_pair_are_ignored_and_not_retained(self):
        for name, layout in (
            ("blank between", "{s}\n\n{v}"),
            ("whitespace between and after", "{s}\n \t\n\n{v}\n\n  \n"),
            ("blank after only", "{s}\n{v}\n\n"),
            ("crlf", "Preamble.\r\n{s}\r\n\r\n{v}\r\n\r\n"),
        ):
            def spaced(plan):
                evidence = all_pass(plan)
                item = review(evidence, "testing")
                statement, verdict = item["output"].splitlines()
                item["output"] = layout.format(s=statement, v=verdict)
                return evidence

            with self.subTest(layout=name):
                for result in self.assert_parity("PASS", evidence_for=spaced):
                    plan = result["plan"]
                    statement, verdict = returned_output(plan, "testing").splitlines()
                    newline = "\r\n" if name == "crlf" else "\n"
                    tail = statement + newline + verdict + (newline if layout.endswith("\n") else "")
                    self.assertEqual(review(result["evidence"], "testing")["output"], tail)
                    # The retained tail replays to the same report offline.
                    self.assertEqual(policy.evaluate(plan, result["evidence"], workspace="clean"), result)

    def test_content_between_or_after_the_final_pair_still_fails(self):
        for name, layout, diagnostic in (
            ("prose between", "{s}\n\nprose\n\n{v}", "expected FORGEWARD before final verdict"),
            ("prose after", "{s}\n{v}\n\nprose", "expected FORGEWARD before final verdict"),
            ("zero-width space after", "{s}\n{v}\n\u200b", "expected FORGEWARD before final verdict"),
        ):
            def crowded(plan):
                evidence = all_pass(plan)
                item = review(evidence, "testing")
                statement, verdict = item["output"].splitlines()
                item["output"] = layout.format(s=statement, v=verdict)
                return evidence

            with self.subTest(layout=name):
                for result in self.assert_parity("INCOMPLETE", (), crowded):
                    self.assertIn("testing — " + diagnostic, result["reasons"])

    # Pre-fix control for the no-verdict branch: trailing blanks read
    # "expected final FORGEWARD evidence" at 86ce684.
    def test_no_verdict_branch_ignores_trailing_blank_lines_only(self):
        plan = make_plan(*LAUNCHES[0])
        checks = plan["required"]["testing"]
        statement = returned_output(plan, "testing", verdict=None, completed=[])
        for output, tail in (
            (statement + "\n\n \t\n", statement + "\n"),
            ("Preamble.\n" + statement + "\r\n\r\n", statement + "\r\n"),
        ):
            with self.subTest(output=output[-12:]):
                row = self.returned_row("unavailable")
                self.assertEqual(policy.returned(row, output, policy.digest(plan), checks), tail)
        with self.assertRaisesRegex(ValueError, "expected final FORGEWARD evidence"):
            policy.returned(self.returned_row("unavailable"), statement + "\n\nprose\n",
                            policy.digest(plan), checks)

        def unavailable(plan):
            evidence = all_pass(plan)
            item = review(evidence, "testing")
            item.update(state="unavailable", reason="synthetic denial",
                        output=returned_output(plan, "testing", verdict=None, completed=[]) + "\n\n")
            return evidence

        for result in self.assert_parity("UNAVAILABLE", ("testing.*synthetic denial",), unavailable):
            self.assertNotIn("testing — expected final FORGEWARD evidence", result["reasons"])
            plan = result["plan"]
            statement = returned_output(plan, "testing", verdict=None, completed=[])
            self.assertEqual(review(result["evidence"], "testing")["output"], statement + "\n")
            self.assertEqual(policy.evaluate(plan, result["evidence"], workspace="clean"), result)


if __name__ == "__main__":
    unittest.main()
