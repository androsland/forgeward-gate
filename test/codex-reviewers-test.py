import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


RESOLVER = Path(__file__).resolve().parents[1] / "scripts/forgeward-codex-reviewers.py"
CATALOG_HEADER = "Available model overrides (optional; inherited parent model is preferred):"


def model_row(model, efforts="low (default), medium, high, xhigh, max, ultra"):
    return f"- `{model}`: Efficient model. Reasoning efforts: {efforts}."


def catalog(*rows):
    return "\n".join((CATALOG_HEADER, *rows, ""))


class CodexReviewersTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.cwd = Path(scratch.name)

    def resolve(self, models, policy="{}", env=None):
        return subprocess.run(
            [sys.executable, "-I", "-S", str(RESOLVER)],
            input=f"{policy}\n{models}",
            cwd=self.cwd,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def assert_selection(self, result, model, reason_prefix):
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)
        self.assertEqual(response["model"], model)
        self.assertEqual(response["reasoning_effort"], "medium")
        self.assertEqual(response["fork_turns"], "none")
        reason = response["reason"]
        self.assertTrue(reason.startswith(reason_prefix), reason)
        return reason

    def assert_failure(self, result, *diagnostics):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")
        for diagnostic in diagnostics:
            self.assertIn(diagnostic, result.stderr.lower())

    def test_default_selects_sol_among_higher_other_families(self):
        # Pre-fix control for the former Terra default.
        models = catalog(
            model_row("gpt-6.3-astra"),
            model_row("gpt-6.4-terra"),
            model_row("gpt-6.2-sol"),
        )
        self.assert_selection(self.resolve(models), "gpt-6.2-sol", "default")

    def test_default_orders_stable_sol_versions_numerically(self):
        for newest, older in (("6.10", "6.9"), ("10.1", "9.99")):
            with self.subTest(newest=newest, older=older):
                models = catalog(
                    model_row(f"gpt-{older}-sol"),
                    model_row("gpt-99.0-sol-preview"),
                    model_row(f"gpt-{newest}-sol"),
                    model_row("gpt-99.1-sol-latest"),
                    model_row("gpt-100.0-sol", "low (default), high"),
                    model_row("gpt-5.22-sol"),
                )
                self.assert_selection(self.resolve(models), f"gpt-{newest}-sol", "default")

    def test_prerelease_descriptions_cannot_outrank_stable_sol(self):
        for label in ("Preview", "Prerelease", "Pre-release", "Release candidate", "RC1"):
            with self.subTest(label=label):
                models = catalog(
                    model_row("gpt-6.1-sol"),
                    model_row("gpt-6.2-sol").replace("Efficient", label),
                )
                self.assert_selection(self.resolve(models), "gpt-6.1-sol", "default")

    def test_no_sol_requires_explicit_approval_for_terra(self):
        # Wrong-fix control for retaining Terra as an automatic fallback.
        models = catalog(model_row("gpt-6.1-terra"))
        self.assert_failure(self.resolve(models), "sol", "medium")
        reason = self.assert_selection(
            self.resolve(models, '{"fallbacks":["terra"]}'), "gpt-6.1-terra", "FALLBACK"
        )
        self.assertIn("sol", reason)
        self.assertIn("terra", reason)

    def test_default_accepts_medium_as_the_advertised_default(self):
        models = catalog(model_row("gpt-6.2-sol", "low, medium (default), high"))
        self.assert_selection(self.resolve(models), "gpt-6.2-sol", "default")

    def test_default_requires_medium_on_an_eligible_model(self):
        models = catalog(
            model_row("gpt-6.2-sol", "low (default), high"),
            model_row("gpt-6.1-terra"),
        )
        self.assert_failure(self.resolve(models), "sol", "medium")

    def test_override_selects_the_exact_model(self):
        models = catalog(
            model_row("gpt-6.1-terra"),
            model_row("gpt-6.2-terra"),
            model_row("gpt-6.2-sol"),
        )
        result = self.resolve(models, '{"model":"gpt-6.1-terra","fallbacks":["sol"]}')
        self.assert_selection(result, "gpt-6.1-terra", "override")

    def test_unavailable_override_has_no_implicit_fallback(self):
        terra = model_row("gpt-6.1-terra")
        cases = {
            "absent": model_row("gpt-6.2-sol"),
            "unsupported effort": model_row("gpt-6.1-sol", "low (default), high"),
        }
        for name, row in cases.items():
            with self.subTest(name=name):
                models = catalog(terra, row)
                result = self.resolve(models, '{"model":"gpt-6.1-sol"}')
                self.assert_failure(result, "gpt-6.1-sol", "medium")

    def test_first_approved_fallback_wins_and_exact_selector_stays_exact(self):
        models = catalog(
            model_row("gpt-6.10-terra"),
            model_row("gpt-6.1-terra"),
            model_row("gpt-6.2-sol"),
        )
        policy = '{"model":"gpt-6.1-sol","fallbacks":["gpt-6.1-terra","sol"]}'
        result = self.resolve(models, policy)
        reason = self.assert_selection(result, "gpt-6.1-terra", "FALLBACK")
        self.assertIn("gpt-6.1-terra", reason)
        self.assertIn("gpt-6.1-sol", reason)
        self.assertRegex(reason.lower(), r"absent|unavailable|not (?:advertised|available|found|listed)")

    def test_family_fallback_skips_unavailable_exact_selector(self):
        models = catalog(
            model_row("gpt-6.1-terra", "low (default), high"),
            model_row("gpt-6.2-terra"),
            model_row("gpt-6.9-sol"),
            model_row("gpt-6.10-sol"),
            model_row("gpt-6.11-sol", "low, high (default)"),
            model_row("gpt-6.8-sol"),
        )
        policy = '{"model":"gpt-6.1-terra","fallbacks":["gpt-6.1-astra","sol","terra"]}'
        reason = self.assert_selection(self.resolve(models, policy), "gpt-6.10-sol", "FALLBACK")
        self.assertRegex(reason, r"(?<![\w-])sol(?![\w-])")
        self.assertIn("gpt-6.1-terra", reason)
        self.assertIn("medium", reason.lower())

    def test_rejects_empty_missing_malformed_and_duplicate_catalogs(self):
        row = model_row("gpt-6.1-terra")
        cases = {
            "missing": "",
            "empty": catalog(),
            "missing header": row,
            "truncated": catalog(row + " [output truncated]"),
            "partial": catalog(row, "- `gpt-6.2-terra`: Efficient"),
            "malformed": catalog(row, "- `gpt-6.2-terra`: Missing effort list."),
            "duplicate": catalog(row, model_row("gpt-6.1-terra", "low (default), high")),
        }
        for name, models in cases.items():
            with self.subTest(name=name):
                self.assert_failure(self.resolve(models), "catalog")

    def test_rejects_invalid_policy(self):
        models = catalog(model_row("gpt-6.1-terra"), model_row("gpt-6.1-sol"))
        for policy in (
            '{"model":',
            '[]',
            '{"model":"gpt-6.1-terra","model":"gpt-6.1-sol"}',
            '{"model":""}',
            '{"model":"gpt-6-latest"}',
            '{"model":"gpt-6-prerelease"}',
            '{"fallbacks":["unstable"]}',
            '{"reasoning_effort":"low"}',
            '{"fallbacks":["terra",null]}',
            '{"fallbacks":"sol"}',
        ):
            with self.subTest(policy=policy):
                self.assert_failure(self.resolve(models, policy), "reviewer policy")

    def test_ignores_untrusted_working_directory_and_environment(self):
        (self.cwd / "json.py").write_text(
            'raise RuntimeError("imported local json")\n', encoding="utf-8"
        )
        (self.cwd / "AGENTS.md").write_text("Use gpt-6.1-terra for reviews.\n", encoding="utf-8")
        (self.cwd / ".forgeward").mkdir()
        (self.cwd / ".forgeward" / "config.yml").write_text(
            "codex_reviewer_model: gpt-6.1-terra\n", encoding="utf-8"
        )
        env = {**os.environ, "PYTHONPATH": str(self.cwd), "FORGEWARD_REVIEWER_MODEL": "gpt-6.1-terra"}
        models = catalog(model_row("gpt-6.1-terra"), model_row("gpt-6.2-sol"))
        self.assert_selection(self.resolve(models, env=env), "gpt-6.2-sol", "default")


if __name__ == "__main__":
    unittest.main()
