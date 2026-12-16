import importlib.util
from pathlib import Path
import unittest


REPORT_PATH = Path(__file__).resolve().parents[1] / "scripts/forgeward_report.py"
SPEC = importlib.util.spec_from_file_location("forgeward_report", str(REPORT_PATH))
REPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPORT)


def plan(profile="full", runtime="codex"):
    model = "gpt-6.2-sol" if runtime == "codex" else "sonnet"
    return {
        "schema": 1,
        "policy": "test-policy",
        "repository": "/fixtures/repository",
        "base_ref": "refs/heads/main",
        "base": "a" * 40,
        "head": "b" * 40,
        "run_id": "test-run",
        "profile": profile,
        "request": {
            "runtime": runtime,
            "model": model,
            "selection": "default",
            "code": "yes",
            "tests": "unknown",
            "skip": {},
            "targeted": ["money", "gate"],
            "capabilities": {},
        },
        "requested": {"model": model, "effort": "medium", "isolation": "fresh"},
        "required": {"compliance": ["compliance"], "targeted": ["targeted.money", "targeted.gate"]},
        "rubrics": {},
        "capabilities": {},
        "achievable": "yes",
    }


def report(frozen_plan, decision="INCOMPLETE"):
    return {
        "plan": frozen_plan,
        "plan_id": "test-plan" if frozen_plan is not None else None,
        "decision": decision,
        "workspace": "clean" if frozen_plan is not None else "unchecked",
        "reasons": [],
        "authorized": False,
        "marker": None,
        "reviewers": [],
    }


def reviewer(name, completed=None):
    return {
        "reviewer": name,
        "state": "recorded",
        "agent_id": "agent-" + name,
        "completed": completed or [],
        "limitations": [],
        "findings": [],
        "reasons": [],
    }


class GateReportTest(unittest.TestCase):
    def test_preflight_has_frozen_scope_and_launch_settings_for_both_clients(self):
        for runtime, model in (("codex", "gpt-6.2-sol"), ("claude", "sonnet")):
            with self.subTest(runtime=runtime):
                frozen_plan = plan(runtime=runtime)
                rendered = REPORT.preflight(frozen_plan, "test-plan")
                for expected in (
                    "test-plan", "test-run", "/fixtures/repository", "refs/heads/main",
                    frozen_plan["base"], frozen_plan["head"], "Profile — full", runtime, model,
                    "Selection — default", "Effort — medium", "Isolation — fresh",
                    "Test changes — unknown", "compliance — compliance",
                    "Targeted classes — money, gate", "targeted — targeted.money, targeted.gate",
                    "Mandatory coverage achievable — yes", "2 reviewers",
                ):
                    self.assertIn(expected, rendered)
                self.assertNotIn("vulnerability review", rendered)

    def test_preflight_discloses_known_and_unknown_gaps_and_skips(self):
        frozen_plan = plan(profile="standard")
        frozen_plan["achievable"] = "no"
        frozen_plan["requested"]["model"] = None
        frozen_plan["request"]["skip"] = {"privacy": "policy does not apply to these changes"}
        frozen_plan["capabilities"] = {
            "filesystem": {"state": "available", "reason": "filesystem readable"},
            "scanner": {"state": "unavailable", "reason": "runtime restriction"},
            "rendering": {"state": "unknown", "reason": "capability unconfirmed"},
        }
        rendered = REPORT.preflight(frozen_plan, "test-plan")
        for expected in (
            "Model — unspecified", "privacy — policy does not apply to these changes",
            "scanner — unavailable (runtime restriction)",
            "rendering — unknown (capability unconfirmed)",
            "Mandatory coverage achievable — no", "known gap to change before rerunning",
            "The standard profile leaves vulnerability review pending, dependency advisories included.",
        ):
            self.assertIn(expected, rendered)
        self.assertNotIn("filesystem readable", rendered)
        self.assertNotIn("ASAP", rendered)

        frozen_plan["achievable"] = "unknown"
        rendered = REPORT.preflight(frozen_plan, "test-plan")
        self.assertIn("Mandatory coverage achievable — unknown", rendered)
        self.assertIn("Reviewer calls may leave mandatory coverage missing", rendered)

    def test_preflight_displays_all_targets_from_the_conservative_plan(self):
        frozen_plan = plan()
        frozen_plan["request"]["targeted"] = []
        frozen_plan["required"]["targeted"] = [
            "targeted.money", "targeted.gate", "targeted.auth", "targeted.secret",
        ]
        self.assertIn("Targeted classes — money, gate, auth, secret",
                      REPORT.preflight(frozen_plan, "test-plan"))

    def test_render_omits_checkout_path_from_frozen_scope(self):
        frozen_plan = plan()
        rendered = REPORT.render(report(frozen_plan))
        # The old renderer exposes the checkout path in the final report.
        self.assertNotIn(frozen_plan["repository"], rendered)
        for expected in (
            "Plan — test-plan", "Run — test-run",
            f"Base — refs/heads/main at {frozen_plan['base']}",
            f"Head — {frozen_plan['head']}", "Profile — full",
        ):
            self.assertIn(expected, rendered)
        # Removing the field from both renderers would hide it from local preflight.
        self.assertIn(f"Repository — {frozen_plan['repository']}",
                      REPORT.preflight(frozen_plan, "test-plan"))

    def test_render_preserves_blockers_and_gaps_when_error_takes_precedence(self):
        result = report(plan(), decision="ERROR")
        result["workspace"] = "unchecked"
        result["reasons"] = ["Workspace could not be checked"]
        compliance = reviewer("compliance", ["compliance"])
        compliance["verdict"] = "FAIL"
        compliance["findings"] = [
            {"severity": severity, "location": "src/example.py:2", "issue": issue, "fix": fix}
            for severity, issue, fix in (
                ("Critical", "critical issue", "critical fix"),
                ("High", "high issue", "high fix"),
                ("Medium", "medium issue", "medium fix"),
                ("Low", "low issue", "low fix"),
                ("Informational", "informational issue", "informational fix"),
            )
        ]
        targeted = reviewer("targeted", ["targeted.money"])
        targeted["limitations"] = ["Runtime values unmeasured"]
        targeted["reasons"] = ["Gate coverage omitted"]
        result["reviewers"] = [compliance, targeted]

        rendered = REPORT.render(result)
        for expected in (
            "Forgeward gate — ERROR", "Workspace could not be checked",
            "Workspace check — unchecked", "Runtime — codex", "Model — gpt-6.2-sol",
            "Publication authorization at finalization — withheld", "Marker result — none",
            "Reviewer verdict — FAIL", "Measured coverage — compliance",
            "Measured coverage — targeted.money", "Missing mandatory coverage — targeted.gate",
            "Runtime values unmeasured", "Gate coverage omitted",
        ):
            self.assertIn(expected, rendered)
        blocker_section = rendered.split("\nBlockers\n")[1].split("\n\n")[0]
        other_section = rendered.split("\nOther findings\n")[1]
        for severity in ("Critical", "High"):
            self.assertIn(f"{severity} — compliance at src/example.py:2", blocker_section)
            self.assertIn(severity.lower() + " issue", blocker_section)
            self.assertIn(severity.lower() + " fix", blocker_section)
        for severity in ("Medium", "Low", "Informational"):
            self.assertIn(f"{severity} — compliance at src/example.py:2", other_section)
            self.assertIn(severity.lower() + " issue", other_section)
            self.assertIn(severity.lower() + " fix", other_section)
            self.assertNotIn(severity, blocker_section)

    def test_render_accounts_for_absent_reviewer_and_absent_plan(self):
        frozen_plan = plan()
        frozen_plan["required"] = {f"reviewer-{index}": ["check"] for index in range(10)}
        result = report(frozen_plan)
        result["reviewers"] = [dict(reviewer(f"reviewer-{index}", ["check"]),
                                    verdict="PASS", state="returned", complete_pass=True) for index in range(8)]
        rendered = REPORT.render(result)
        self.assertIn("Passing reviews — 8 of 10", rendered)
        self.assertIn("Without a complete pass — reviewer-8, reviewer-9", rendered)
        self.assertEqual(rendered.count("Measured coverage — check"), 8)
        self.assertEqual(rendered.count("Missing mandatory coverage — check"), 2)
        for name in ("reviewer-8", "reviewer-9"):
            self.assertIn(f"{name} — no reviewer result", rendered)
        self.assertIn("No Critical or High findings recorded.", rendered)

        rendered = REPORT.render(report(None, decision="CANCELLED"))
        self.assertIn("Forgeward gate — CANCELLED", rendered)
        self.assertIn("Frozen scope unavailable", rendered)
        self.assertIn("Mandatory coverage unavailable in this report", rendered)
        self.assertIn("No reviewer results recorded", rendered)

    def test_render_distinguishes_a_pass_from_publication_authorization(self):
        for profile, marker in (("standard", "STANDARD_PASS"), ("full", "PASS")):
            with self.subTest(profile=profile):
                frozen_plan = plan(profile=profile)
                result = report(frozen_plan, decision="PASS")
                result["reviewers"] = [
                    reviewer(name, checks) for name, checks in frozen_plan["required"].items()
                ]
                rendered = REPORT.render(result)
                self.assertIn("Publication authorization at finalization — withheld", rendered)
                self.assertIn("Marker result — none", rendered)
                self.assertNotIn("ASAP", rendered)

                result.update(authorized=True, marker=marker)
                rendered = REPORT.render(result)
                self.assertIn("Publication authorization at finalization — granted", rendered)
                self.assertIn(f"Marker result — {marker}", rendered)
                self.assertEqual("vulnerability review, dependency advisories included, is missing" in rendered,
                                 profile == "standard")

    def test_render_recommends_waiting_for_a_known_gap_even_with_another_decision(self):
        unavailable = report(plan(), decision="UNAVAILABLE")
        self.assertIn("known gap to change before rerunning", REPORT.render(unavailable))

        failed = report(plan(), decision="FAIL")
        failed["plan"]["capabilities"] = {"read": {"state": "unavailable", "reason": "denied"}}
        self.assertIn("known gap to change before rerunning", REPORT.render(failed))

        errored = report(plan(), decision="ERROR")
        row = reviewer("compliance")
        row["state"] = "unavailable"
        errored["reviewers"] = [row]
        self.assertIn("known gap to change before rerunning", REPORT.render(errored))

    def test_renderers_escape_controls_bidi_and_literal_backslashes(self):
        control = "résumé\n\r\t\x1b[2J\x7f\x9b\u061c\u200e\u202e\u2028\u2066\ud800\\n"
        escaped = r"résumé\n\r\t\x1b[2J\x7f\x9b\u061c\u200e\u202e\u2028\u2066\ud800\\n"
        frozen_plan = plan()
        frozen_plan["repository"] = control
        frozen_plan["request"]["skip"] = {"targeted": control}
        frozen_plan["capabilities"] = {"scanner": {"state": "unknown", "reason": control}}
        self.assertEqual(REPORT.preflight(frozen_plan, control).count(escaped), 4)

        result = report(frozen_plan, decision="UNAVAILABLE")
        result["reasons"] = [control]
        targeted = reviewer("targeted")
        targeted["agent_id"] = control
        targeted["limitations"] = [control]
        targeted["findings"] = [
            {"severity": "High", "location": control, "issue": control, "fix": control},
        ]
        result["reviewers"] = [targeted]
        rendered = REPORT.render(result)
        self.assertEqual(rendered.count(escaped), 6)
        self.assertTrue(all(char == "\n" or char.isprintable() for char in rendered))


if __name__ == "__main__":
    unittest.main()
