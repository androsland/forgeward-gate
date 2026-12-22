"""Actual host lifecycle in isolated Git repositories. No provider processes."""
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


life = load("life", "test/gate-lifecycle-test.py")
host = load("host", "scripts/forgeward-host.py")
gate = host.gate
catalog = ("Available model overrides:\n"
           "- `gpt-6.2-sol`: Synthetic. Reasoning efforts: low, medium, high.\n")


class HostEvidence(unittest.TestCase):
    def partial_evidence(self):
        fixtures = life.fixtures
        plan = fixtures.make_plan("codex", "gpt-6.2-sol", request_updates=dict(
            capabilities={"testing": dict(state="unavailable", reason="session limitation")}))
        evidence = fixtures.all_pass(plan)
        del evidence["receipts"]["testing"]
        evidence["reviews"].remove(fixtures.review(evidence, "testing"))
        blocker = fixtures.finding("High")
        fixtures.review(evidence, "compliance")["output"] = fixtures.returned_output(
            plan, "compliance", verdict="FAIL", findings=[blocker])
        return plan, evidence, blocker

    def finalize_partial(self, plan, submitted):
        scope = {key: plan[key] for key in ("repository", "base_ref", "base", "head", "profile")}
        args = host.argparse.Namespace(run=plan["run_id"], head=plan["head"], directory=ROOT)
        with mock.patch.object(host, "classify", return_value=(plan["request"], "")), \
                mock.patch.object(gate, "prepare", return_value=plan), \
                mock.patch.object(gate, "save"), mock.patch.object(gate, "emit"), \
                mock.patch.object(host.client, "call", return_value=(0, submitted)), \
                mock.patch.object(gate, "helper", return_value=0), \
                mock.patch.object(gate, "helper_output", return_value=(0, b"")), \
                mock.patch.object(gate, "worktree", return_value=plan["repository"]), \
                mock.patch.object(gate, "load_plan", return_value=plan), \
                mock.patch.object(gate, "snapshot", return_value=plan["snapshot"]), \
                mock.patch.object(gate, "persist", return_value=("report", "digest")) as persist:
            raw, error = host.collect(args, plan["snapshot"], scope, "codex", None, partial=True)
            self.assertEqual(gate.finish(args, raw, error), 1)
        self.assertIsNone(error)
        persist.assert_called_once()
        return raw, persist.call_args[0][1]

    def test_partial_run_keeps_peer_blocker_when_reason_contains_surrogate(self):
        plan, evidence, blocker = self.partial_evidence()
        life.fixtures.review(evidence, "maintainability")["reason"] = "\ud800"
        submitted = gate.encoded(evidence)
        raw, report = self.finalize_partial(plan, submitted)
        self.assertEqual(raw, submitted)
        self.assertEqual(report["decision"], "FAIL")
        self.assertIsNone(report["evidence"])
        reviews = {row["reviewer"]: row for row in report["reviewers"]}
        self.assertEqual(reviews["compliance"]["findings"], [blocker])
        self.assertIn("invalid reviewer reason", reviews["maintainability"]["reasons"])
        self.assertEqual(reviews["testing"]["state"], "not-started")

    def test_partial_run_finalizes_exact_limit_and_rejects_larger_response(self):
        plan, evidence, blocker = self.partial_evidence()

        def compact_response():
            return (json.dumps(evidence, separators=(",", ":")) + "\n").encode("utf-8")

        reviews = evidence["reviews"]
        for row in reviews:
            row["output"] = "\n" + row["output"]
        remaining = host.client.RESPONSE_LIMIT - len(compact_response())
        width, extra = divmod(remaining, len(reviews))
        for index, row in enumerate(reviews):
            row["output"] = "x" * (width + (index < extra)) + row["output"]
        submitted = compact_response()
        self.assertEqual(len(submitted), 1024 * 1024)

        raw, report = self.finalize_partial(plan, submitted)
        self.assertEqual(report["decision"], "FAIL", report["reasons"])
        self.assertEqual(raw, submitted)
        self.assertIsNotNone(report["evidence"])
        accounted = {row["reviewer"]: row for row in report["reviewers"]}
        self.assertEqual(accounted["compliance"]["findings"], [blocker])
        self.assertEqual(accounted["testing"]["state"], "not-started")

        oversized = b" " + submitted
        raw, report = self.finalize_partial(plan, oversized)
        self.assertEqual(raw, oversized)
        self.assertIn("input exceeds 1 MiB", report["reasons"])
        self.assertIsNone(report["evidence"])
        self.assertFalse(any(row["findings"] for row in report["reviewers"]))


class Host(unittest.TestCase):
    call = life.Lifecycle.call
    git = life.Lifecycle.git

    def setUp(self):
        life.Lifecycle.setUp(self)
        self.git("branch", "-f", "boundary", self.base)
        self.git("checkout", "-qb", "sample")
        self.git("branch", "-f", "main", self.base)
        self.marker = self.repo / ".git/forgeward-gate-markers/sample.json"
        self.artifacts = self.root / "private"
        self.artifacts.mkdir()
        self.env["FORGEWARD_ARTIFACT_ROOT"] = str(self.artifacts)
        env = mock.patch.dict(os.environ, self.env, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.chdir, str(Path.cwd()))
        os.chdir(str(self.repo))
        self.observation = dict(code="yes", tests="no",
                                skip={name: "fixture" for name in gate.policy.CONDITIONAL},
                                targeted=[], notes="No routes", capabilities={})
        self.events = []
        self.reply = None
        self.fail_scope = False
        self.catalog = catalog
        for patch in (mock.patch.object(host.client, "call", side_effect=self.provider),
                      mock.patch.object(gate, "emit", side_effect=self.events.append)):
            patch.start()
            self.addCleanup(patch.stop)

    def provider(self, runtime, phase, payload):
        self.events.append(phase)
        self.assertTrue(self.run_file.exists())
        self.assertFalse(self.marker.exists())
        self.assertNotIn(str(self.artifacts), json.dumps(payload))
        self.assertNotIn("run_id", payload)
        self.assertEqual(payload["repository"], self.repo.resolve().as_posix())
        self.assertEqual(payload["base_ref"], "main")
        self.assertEqual((payload["base"], payload["head"]), (self.base, self.head))
        if phase == "scope":
            if self.fail_scope:
                return 1, b"private diagnostic"
            return 0, gate.encoded(dict(self.observation, catalog=self.catalog if runtime == "codex" else None))
        self.assertEqual(phase, "review")
        self.assertTrue(any(event.startswith("ACHIEVABLE=") for event in self.events))
        self.assertEqual(payload["requested"]["model"], "sonnet" if runtime == "claude" else "gpt-6.2-sol")
        self.assertEqual(payload["requested"]["effort"], "medium")
        directory = self.directory()
        plan = gate.policy.parse((directory / "plan.json").read_bytes())
        self.assertEqual(payload["plan_id"], gate.policy.digest(plan))
        evidence = life.fixtures.all_pass(plan)
        if self.reply:
            return self.reply(payload, evidence)
        return 0, gate.encoded(evidence)

    def directory(self):
        printed = [line for line in self.events if line.startswith("RUN_DIR=")]
        return Path(printed[-1].split("=", 1)[1])

    def invoke(self, expected, runtime="codex", **kwargs):
        self.events.clear()
        status = host.run(runtime, **kwargs)
        report = gate.policy.parse((self.directory() / "report.json").read_bytes())
        self.assertEqual(report["decision"], expected, report["reasons"])
        self.assertEqual(status, int(expected != "PASS"))
        self.assertIs(report["authorized"], expected == "PASS")
        self.assertEqual(self.marker.exists(), expected == "PASS")
        if report["plan"]:
            self.assertEqual(report["plan"]["run_id"] == gate.run_authority(self.run_file),
                             expected == "PASS")
        return report

    def test_both_runtimes_and_profiles_and_failure_after_success(self):
        for runtime, profile, tier in (("codex", "standard", "STANDARD_PASS"),
                                       ("claude", "full", "PASS")):
            self.reply = None
            report = self.invoke("PASS", runtime, profile=profile)
            self.assertEqual(report["marker"], tier)
            self.assertEqual(gate.observe(report["plan"]), tier)
            self.assertEqual("security" in report["plan"]["required"], profile == "full")
            self.assertIn("Scope disclosures — No routes", self.events)
            self.reply = lambda payload, evidence: (1, gate.encoded(evidence))
            # Fresh, because this commit already has its PASS and would not be reviewed again.
            report = self.invoke("ERROR", runtime, profile=profile, fresh=True)
            self.assertEqual(report["evidence_decision"], "PASS")
            self.assertIn("review exchange failed", str(report["reasons"]))
            gate.recompute(report, report["plan_id"])

    def test_unavailable_and_opt_in_partial(self):
        self.observation["capabilities"]["testing"] = dict(state="unavailable", reason="session limitation")
        report = self.invoke("UNAVAILABLE")
        self.assertNotIn("review", self.events)
        self.assertIn("session limitation", str(report["reasons"]))
        previous = self.directory() / "report.json"
        self.observation["capabilities"].clear()

        def permitted(payload, evidence):
            self.assertNotIn("testing", payload["required"])
            del evidence["receipts"]["testing"]
            evidence["reviews"] = [row for row in evidence["reviews"] if row["reviewer"] != "testing"]
            return 0, gate.encoded(evidence)

        self.reply = permitted
        report = self.invoke("UNAVAILABLE", partial=True, previous=previous)
        self.assertIn("testing", report["plan"]["required"])
        self.assertIn("review", self.events)
        skipped = next(r for r in report["reviewers"] if r["reviewer"] == "testing")
        self.assertEqual(skipped["state"], "not-started")
        self.assertIn("Unavailable", str(skipped["reasons"]))
        self.reply = lambda payload, evidence: (1, permitted(payload, evidence)[1])
        report = self.invoke("ERROR", partial=True, previous=previous)
        skipped = next(r for r in report["reviewers"] if r["reviewer"] == "testing")
        self.assertEqual(skipped["state"], "not-started")
        self.assertIn("review exchange failed", str(report["reasons"]))

    def test_invalid_or_cancelled_client(self):
        self.reply = lambda payload, evidence: (0, b"PASS")
        self.assertIn("malformed", str(self.invoke("INCOMPLETE")["reasons"]))

        def cancel(payload, evidence):
            raise KeyboardInterrupt

        self.reply = cancel
        report = self.invoke("CANCELLED")
        self.assertIn("unconfirmed", str(report["reasons"]))
        self.fail_scope = True
        report = self.invoke("ERROR")
        self.assertIn("scope exchange failed", str(report["reasons"]))
        self.assertNotIn("private diagnostic", str(report))
        self.assertNotIn("review", self.events)

    def test_partial_run_keeps_multibyte_results_below_input_limit(self):
        self.observation["capabilities"]["testing"] = dict(state="unavailable", reason="session limitation")

        def permitted(payload, evidence):
            self.assertNotIn("testing", payload["required"])
            del evidence["receipts"]["testing"]
            evidence["reviews"] = [row for row in evidence["reviews"] if row["reviewer"] != "testing"]
            self.assertEqual(len(evidence["reviews"]), 3)
            for row in evidence["reviews"]:
                row["output"] = "𐐀" * 30000 + "\n" + row["output"]
            raw = (json.dumps(evidence, ensure_ascii=False) + "\n").encode("utf-8")
            self.assertLess(len(raw), host.client.RESPONSE_LIMIT)
            self.assertGreater(len(gate.encoded(evidence)), host.client.RESPONSE_LIMIT)
            return 0, raw

        self.reply = permitted
        report = self.invoke("UNAVAILABLE", profile="full", partial=True)
        states = {row["reviewer"]: row["state"] for row in report["evidence"]["reviews"]}
        self.assertEqual(states, dict(compliance="returned", maintainability="returned",
                                      security="returned", testing="not-started"))

    def test_workspace_mutation_and_wrong_plan(self):
        def mutate(payload, evidence):
            (self.repo / "file").write_text("client edit")
            return 0, gate.encoded(evidence)
        self.reply = mutate
        self.assertEqual(self.invoke("ERROR")["workspace"], "changed")
        self.reply = lambda payload, evidence: (0, gate.encoded(dict(evidence, plan_id="d" * 64)))
        self.assertIn("wrong plan_id", str(self.invoke("INCOMPLETE")["reasons"]))

    def test_no_model_substitution_or_overriding_scope(self):
        report = self.invoke("ERROR", reviewers='{"model":"gpt-99.0-example"}')
        self.assertIn("no eligible", str(report["reasons"]))
        self.assertNotIn("review", self.events)
        self.observation["profile"] = "standard"
        report = self.invoke("ERROR", profile="full")
        self.assertEqual(report["plan"]["profile"], "full")
        self.assertIn("invalid client scope fields", str(report["reasons"]))
        self.assertNotIn("review", self.events)

    def test_rejects_replaced_baseline_before_dispatch(self):
        original = gate.snapshot
        with mock.patch.object(gate, "snapshot", side_effect=lambda *a: "0" * 64):
            report = self.invoke("ERROR")
        self.assertIn("changed workspace baseline", str(report["reasons"]))
        self.assertNotIn("review", self.events)
        self.assertNotEqual(original(self.directory(), self.head), "0" * 64)

    def test_malformed_scope_uses_conservative_plan(self):
        self.observation["code"] = "maybe"
        report = self.invoke("ERROR")
        self.assertIn("invalid code", str(report["reasons"]))
        self.assertEqual(report["plan"]["head"], self.head)
        self.assertTrue(all(row["state"] == "not-started" for row in report["reviewers"]))
        self.assertNotIn("review", self.events)

    def assert_rejected_text(self, text, diagnostic):
        report = self.invoke("ERROR")
        self.assertIn(diagnostic, str(report["reasons"]))
        self.assertNotIn("review", self.events)
        self.assertNotIn(text, "\n".join(self.events))
        for path in self.directory().iterdir():
            self.assertNotIn(text.encode("utf-8"), path.read_bytes())

    def test_scope_and_catalog_text_rejected_before_display_or_storage(self):
        key = "-----BEGIN PRIVATE KEY-----"
        self.observation["notes"] = key
        self.assert_rejected_text(key, "invalid scope notes")
        self.observation["notes"] = "oversized notes " + "é" * (8 * 1024)
        self.assert_rejected_text("oversized notes", "invalid scope notes")
        self.observation["notes"] = "No routes"
        self.catalog = catalog.replace("Synthetic", key)
        self.assert_rejected_text(key, "invalid live model catalog")
        self.catalog = catalog.replace("Synthetic", "oversized catalog " + "é" * (32 * 1024))
        self.assert_rejected_text("oversized catalog", "invalid live model catalog")

    def test_model_selection_diagnostic_rejected_before_display_or_storage(self):
        key = "-----BEGIN PRIVATE KEY-----"
        with mock.patch.object(gate.policy._codex, "resolve", side_effect=ValueError(key)):
            self.assert_rejected_text(key, "invalid model selection diagnostic")
        with mock.patch.object(gate.policy._codex, "resolve", side_effect=ValueError(
                "oversized selection " + "é" * (8 * 1024))):
            self.assert_rejected_text("oversized selection", "invalid model selection diagnostic")

    def test_unicode_branch_and_interrupted_reporting(self):
        self.git("branch", "-m", "café")
        self.marker = self.marker.with_name("café.json")
        self.invoke("PASS")
        self.invoke("PASS", fresh=True)

        def once(line):
            if line.startswith("REPORT_SHA256") and self.marker.exists():
                raise BrokenPipeError("diagnostic stream closed")
            self.events.append(line)

        with mock.patch.object(gate, "emit", side_effect=once):
            report = self.invoke("ERROR", fresh=True)
        self.assertIn("stream closed", str(report["reasons"]))

    def test_unrelated_json_is_not_retained(self):
        self.reply = lambda payload, evidence: (0, b'{"transcript":"private diagnostic"}')
        report = self.invoke("INCOMPLETE")
        self.assertIsNone(report["evidence"])
        self.assertNotIn("private diagnostic", str(report))

    def commit(self, path, text):
        (self.repo / path).write_text(text)
        self.git("add", path)
        self.git("commit", "-qm", "change " + path)
        self.head = self.git("rev-parse", "HEAD")
        self.run_file = self.run_file.with_name(self.head)

    def state(self):
        """Every byte of gate state in the repository and the artifact directory."""
        roots = sorted((self.repo / ".git").glob("forgeward*")) + [self.artifacts]
        return {str(p): p.read_bytes() for root in roots for p in sorted(root.rglob("*")) if p.is_file()}

    def covered(self, **kwargs):
        """Run the host, require that it started nothing and changed no gate state."""
        before = self.state()
        self.events.clear()
        self.assertEqual(host.run("codex", **kwargs), 0)
        self.assertEqual(self.state(), before)
        self.assertNotIn("scope", self.events)
        self.assertFalse([line for line in self.events if line.startswith("RUN_DIR=")])
        return self.events[-1]

    def test_a_covered_commit_starts_no_run(self):
        self.invoke("PASS", profile="full")
        reviewed = self.git("rev-parse", "HEAD")
        self.commit("TODOS.md", "later\n")
        for profile in ("auto", "standard", "full"):
            message = self.covered(profile=profile)
            self.assertIn("already covered. PASS was given to " + reviewed, message)
            self.assertIn("Use --fresh to review again.", message)
            self.assertNotIn("vulnerability review", message)

    def runs(self, **kwargs):
        """Whether the host reached the client, which it only does in a real run."""
        self.events.clear()
        self.fail_scope = True
        host.run("codex", **kwargs)
        self.fail_scope = False
        return "scope" in self.events

    def test_fresh_reviews_a_covered_commit(self):
        self.invoke("PASS", profile="full")
        self.covered(profile="full")
        self.assertTrue(self.runs(profile="full", fresh=True))

    def test_code_after_a_pass_is_reviewed(self):
        self.invoke("PASS", profile="full")
        self.commit("more.py", "x = 1\n")
        self.assertTrue(self.runs(profile="full"))

    def test_a_standard_pass_covers_only_an_explicit_standard_run(self):
        host.run("codex", profile="standard")
        self.assertTrue(self.marker.exists())
        self.assertIn("The vulnerability review, dependency advisories included, is missing.",
                      self.covered(profile="standard"))
        saved = self.marker.read_bytes()
        authority = self.run_file.read_bytes()
        for profile in ("auto", "full"):
            self.assertTrue(self.runs(profile=profile))
            self.marker.write_bytes(saved)
            self.run_file.write_bytes(authority)

    def test_backlog_notes_need_no_run(self):
        self.git("checkout", "-qb", "notes", "main")
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.commit("TODOS.md", "only notes\n")
        self.assertIn("only backlog notes changed. No gate is needed to push them.", self.covered())

    def test_an_answer_the_host_does_not_know_is_reviewed(self):
        for reply in ((0, b""), (0, b"COVERED=yes\n"), (0, b"COVERED=PASS REVIEWED_HEAD=main\n"),
                      (1, b"COVERED=NOTES\n"), (0, b"COVERED=NOTES\nCOVERED=no\n")):
            with mock.patch.object(gate, "helper_output", return_value=reply):
                self.assertIsNone(host.already_covered(dict(base_ref="main", head=self.head, profile="full")))
        for error in (OSError("cannot start"), ValueError("required local helper unavailable")):
            with mock.patch.object(gate, "helper_output", side_effect=error):
                self.assertIsNone(host.already_covered(dict(base_ref="main", head=self.head, profile="full")))

    def test_empty_diff_preserves_prior_run(self):
        self.git("branch", "-f", "main", self.head)
        self.run_file.parent.mkdir()
        self.run_file.write_bytes(b"earlier")
        with self.assertRaisesRegex(ValueError, "nothing to gate"):
            host.run("codex")
        self.assertEqual(self.run_file.read_bytes(), b"earlier")
        self.assertNotIn("scope", self.events)


if __name__ == "__main__":
    unittest.main()
