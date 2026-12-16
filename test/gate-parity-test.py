import importlib.util
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "forgeward_policy", str(ROOT / "scripts/forgeward_policy.py")
)
policy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(policy)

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
    receipts = {}
    reviews = []
    for reviewer in sorted(plan["required"]):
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
            self.assertEqual(len(plan["required"]["supply-chain"]), 5)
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
            item["output"] = "Forgeward gate review of `$example` and O'Brien.\n" + item["output"]
            payload = json.dumps(evidence)
            for char in ("`", "$", "'"):
                payload = payload.replace(char, "\\u%04x" % ord(char))
            recovered = policy.parse(payload.encode())
            self.assertEqual(evidence, recovered)
            return recovered

        self.assert_parity("PASS", evidence_for=transported)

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


if __name__ == "__main__":
    unittest.main()
