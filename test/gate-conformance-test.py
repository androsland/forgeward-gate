"""Offline checks for live conformance evidence and its explicit opt-in."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CONFORMANCE = ROOT / "live-test" / "conformance.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


conformance = load("conformance", CONFORMANCE)
parity = load("gate_parity_test", ROOT / "test" / "gate-parity-test.py")
gate = conformance.gate


class GateConformanceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gate-conformance-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        work = self.root / "work"
        self.scope = dict(repository=work.as_posix(), base="a" * 40, head="b" * 40,
                          base_ref="main", branch="sample")
        self.run_id = "c" * 40
        self.current = work / ".git/forgeward-gate-runs" / self.scope["head"]
        self.current.parent.mkdir(parents=True)
        self.current.write_bytes((self.run_id + "\n").encode())
        self.directory = self.root / "artifacts/forgeward-artifacts/private/run.sample"
        self.directory.mkdir(parents=True)
        self.report_path = self.directory / "report.json"
        (self.directory / "snapshot").write_bytes(
            ("forgeward-workspace-guard v2 {}\nhead\t-\t{} refs/heads/sample\nend 1\n"
             .format(self.scope["head"], self.scope["head"])).encode("ascii")
        )
        self.git_scope = {
            ("rev-parse", "--abbrev-ref", "HEAD"): self.scope["branch"],
            ("rev-parse", "HEAD"): self.scope["head"],
            ("rev-parse", "main"): self.scope["base"],
            ("remote",): "",
            ("status", "--porcelain"): "",
        }
        git_patch = mock.patch.object(gate, "git", side_effect=lambda *args: self.git_scope[args])
        observe_patch = mock.patch.object(gate, "observe", return_value="STANDARD_PASS")
        self.addCleanup(git_patch.stop)
        self.addCleanup(observe_patch.stop)
        git_patch.start()
        self.observe = observe_patch.start()

    def write_report(self, evidence_for=parity.all_pass, scope_updates=None):
        scope = {key: self.scope[key] for key in ("repository", "base", "head", "base_ref")}
        scope.update(run_id=self.run_id, snapshot=gate.snapshot(self.directory, scope["head"]))
        scope.update(scope_updates or {})
        capabilities = {name: dict(state="available", reason="synthetic preflight")
                        for name in ("compliance", "testing")}
        plan = parity.make_plan("claude", "sonnet", scope_updates=scope, rubrics=gate.rubrics(),
                                request_updates={"capabilities": capabilities})
        report = gate.policy.evaluate(plan, evidence_for(plan), workspace="clean")
        if report["decision"] == "PASS":
            report.update(authorized=True, marker="STANDARD_PASS")
        (self.directory / "plan.json").write_bytes(gate.encoded(plan))
        self.report_path.write_bytes(gate.encoded(report))
        return report

    def inspect(self, runtime="claude"):
        return conformance.inspect(self.root, self.scope, runtime)

    def test_valid_observation_matches_the_plan_and_measured_evidence(self):
        report = self.write_report()
        plan = report["plan"]
        observation = self.inspect()
        self.observe.assert_called_once_with(plan)
        self.assertEqual(observation["decision"], "PASS")
        self.assertEqual(observation["marker"], "STANDARD_PASS")
        self.assertEqual(observation["model"], "sonnet")
        self.assertEqual(observation["plan_id"], gate.policy.digest(plan))
        self.assertEqual(observation["predicted"], "unknown")
        self.assertEqual(observation["coverage"], {
            key: dict(predicted=value["state"], evidenced=True)
            for key, value in plan["capabilities"].items()
        })
        self.assertEqual(observation["reviewers"], [
            dict(name=name, state="returned", receipt=True, verdict="PASS", complete_pass=True)
            for name in sorted(plan["required"])
        ])

    def test_mismatched_runtime_is_refused(self):
        self.write_report()
        with self.assertRaisesRegex(ValueError, "wrong fixture, profile or runtime"):
            self.inspect(runtime="codex")
        self.observe.assert_not_called()

    def test_missing_and_duplicate_reports_are_refused(self):
        with self.assertRaisesRegex(ValueError, "expected one final report, found 0"):
            self.inspect()
        self.write_report()
        duplicate = self.directory.parent / "run.duplicate"
        duplicate.mkdir()
        (duplicate / "report.json").write_bytes(self.report_path.read_bytes())
        with self.assertRaisesRegex(ValueError, "expected one final report, found 2"):
            self.inspect()
        self.observe.assert_not_called()

    def test_report_for_a_different_base_ref_is_refused(self):
        self.write_report(scope_updates={"base_ref": "other"})
        with self.assertRaisesRegex(ValueError, "wrong fixture, profile or runtime"):
            self.inspect()
        self.observe.assert_not_called()

    def test_changed_checkout_scope_is_refused(self):
        self.write_report()
        self.git_scope[("rev-parse", "HEAD")] = "d" * 40
        with self.assertRaisesRegex(ValueError, "fixture changed or remote added"):
            self.inspect()
        self.observe.assert_not_called()

    def test_tampered_historical_evidence_is_refused(self):
        report = self.write_report()
        report["evidence"] = parity.without_review("testing")(report["plan"])
        self.report_path.write_bytes(gate.encoded(report))
        with self.assertRaisesRegex(ValueError, "report disagrees with recomputed evidence"):
            self.inspect()
        self.observe.assert_not_called()

    def test_denied_report_requires_terminal_revocation(self):
        self.write_report(evidence_for=parity.without_review("testing"))
        with self.assertRaisesRegex(ValueError, "missing terminal revocation"):
            self.inspect()
        self.current.write_bytes(b"d" * 40 + b"\n")
        marker = self.current.parent.parent / "forgeward-gate-markers/sample.json"
        marker.parent.mkdir()
        marker.write_bytes(gate.encoded({"result": "STANDARD_PASS"}))
        with self.assertRaisesRegex(ValueError, "missing terminal revocation"):
            self.inspect()
        marker.unlink()
        observation = self.inspect()
        self.assertEqual(observation["decision"], "INCOMPLETE")
        self.assertIsNone(observation["marker"])
        self.observe.assert_not_called()

    def test_matrix_distinguishes_predictions_from_missing_results(self):
        self.write_report(evidence_for=parity.without_review("testing"))
        self.current.write_bytes(b"d" * 40 + b"\n")
        sample = dict(schema=1, case=conformance.CASE, runtime="claude", version="example-1",
                      plugin="example-2", policy=gate.policy.POLICY, context="synthetic",
                      started=0, exit=0, stop=None, observation=self.inspect())
        measured = self.root / "measured.json"
        measured.write_bytes(gate.encoded(sample))
        unmeasured = self.root / "unmeasured.json"
        unmeasured.write_bytes(gate.encoded(dict(
            sample, runtime="codex", exit=None, stop="synthetic setup stop", observation=None,
        )))
        matrix = conformance.matrix([measured, unmeasured])
        self.assertIs(matrix["historical_only"], True)
        first, second = matrix["rows"]
        self.assertEqual(first["runtime"], "claude")
        self.assertEqual(first["outcome"], "INCOMPLETE")
        self.assertEqual(first["predicted"], "unknown")
        self.assertEqual(first["gaps"], ["launch", "read", "testing"])
        self.assertEqual(first["surprises"], ["testing"])
        self.assertEqual(second["runtime"], "codex")
        self.assertEqual(second["outcome"], "unmeasured")
        self.assertEqual(second["stop"], "synthetic setup stop")
        self.assertIsNone(second["model"])
        self.assertNotIn("predicted", second)
        self.assertEqual(second["gaps"], [])
        self.assertEqual(second["surprises"], [])

    def test_matching_history_uses_the_selected_mode(self):
        sample = dict(schema=1, case=conformance.CASE, runtime="codex", version="cli-1",
                      plugin=gate.policy.parse((ROOT / "package.json").read_bytes())["version"],
                      policy=gate.policy.POLICY, context="synthetic", started=0, exit=None,
                      stop="legacy direct stop", observation=None)
        direct = self.root / "direct.json"
        direct.write_bytes(gate.encoded(sample))
        host = self.root / "host.json"
        host.write_bytes(gate.encoded(dict(sample, mode="host", stop="host stop")))
        match = ["codex", "cli-1", "synthetic"]
        result = conformance.matrix([direct, host], match)
        self.assertEqual([row["mode"] for row in result["rows"]], ["direct", "host"])
        self.assertEqual(result["matching_history"]["samples"], 1)
        self.assertEqual(result["matching_history"]["previous_stops"], ["legacy direct stop"])
        argv = [str(CONFORMANCE), "matrix", str(direct), str(host), "--match", *match, "--host"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(gate, "emit") as emit:
            self.assertEqual(conformance.main(), 0)
        emit.assert_called_once()
        result = gate.policy.parse(emit.call_args[0][0].encode())
        self.assertEqual(result["matching_history"]["samples"], 1)
        self.assertEqual(result["matching_history"]["previous_stops"], ["host stop"])

    def test_history_never_promotes_or_crosses_versions_and_contexts(self):
        sample = dict(schema=1, case=conformance.CASE, runtime="codex", version="cli-1",
                      plugin=gate.policy.parse((ROOT / "package.json").read_bytes())["version"],
                      policy=gate.policy.POLICY, context="synthetic", started=0, exit=0,
                      stop="no report", observation=None)
        path = self.root / "sample.json"
        path.write_bytes(gate.encoded(sample))
        for runtime, version, context, count in (("codex", "cli-1", "synthetic", 1),
                                                ("codex", "cli-2", "synthetic", 0),
                                                ("codex", "cli-1", "changed", 0),
                                                ("claude", "cli-1", "synthetic", 0)):
            history = conformance.matrix([path], [runtime, version, context])["matching_history"]
            self.assertEqual(history["samples"], count)
            self.assertEqual(history["current_availability"], "unknown")
            self.assertEqual(history["previous_stops"], ["no report"] * count)

    def test_matrix_has_separate_process_and_gate_outcomes(self):
        self.write_report()
        observation = self.inspect()
        sample = dict(schema=1, case=conformance.CASE, runtime="claude", version="example-1",
                      plugin="example-2", policy=gate.policy.POLICY, context="synthetic",
                      started=0, exit=7, stop="client error", observation=observation)
        path = self.root / "sample.json"
        path.write_bytes(gate.encoded(sample))
        row = conformance.matrix([path])["rows"][0]
        self.assertEqual(row["outcome"], "client-error")
        self.assertEqual(row["gate_decision"], "PASS")
        observation["reviewers"][0]["name"] = "testing"
        path.write_bytes(gate.encoded(sample))
        with self.assertRaisesRegex(ValueError, "inconsistent PASS coverage"):
            conformance.matrix([path])
        observation.update(marker=None, reviewers=[], coverage={})
        path.write_bytes(gate.encoded(sample))
        with self.assertRaisesRegex(ValueError, "inconsistent PASS"):
            conformance.matrix([path])

    def test_host_matrix_checks_exit_against_the_gate_decision(self):
        self.write_report()
        passed = self.inspect()
        self.write_report(evidence_for=parity.without_review("testing"))
        self.current.write_bytes(b"d" * 40 + b"\n")
        denied = self.inspect()
        sample = dict(schema=1, case=conformance.CASE, runtime="claude", version="example-1",
                      mode="host", plugin="example-2", policy=gate.policy.POLICY,
                      context="synthetic", started=0, stop=None)
        path = self.root / "sample.json"
        for mode, observation, status, expected in (
            ("host", passed, 0, "PASS"),
            ("host", passed, 1, "client-error"),
            ("host", denied, 0, "client-error"),
            ("host", denied, 1, "INCOMPLETE"),
            ("host", denied, 2, "client-error"),
            ("host", None, 1, "unmeasured"),
            ("direct", denied, 1, "client-error"),
        ):
            with self.subTest(mode=mode, decision=observation and observation["decision"], exit=status):
                path.write_bytes(gate.encoded(dict(sample, mode=mode, exit=status,
                                                   observation=observation)))
                row = conformance.matrix([path])["rows"][0]
                self.assertEqual(row["outcome"], expected)
                self.assertEqual(row["gate_decision"], observation and observation["decision"])

    def test_host_launches_in_the_fixture_after_checking_cli_version(self):
        session = self.root / "session"
        work = session / "work"
        work.mkdir(parents=True)
        scope = dict(self.scope, repository=work.as_posix())
        env = conformance.fixture.isolated_env()
        expected_env = dict(env, FORGEWARD_ARTIFACT_ROOT=str(session / "artifacts"))
        self.write_report()
        observation = self.inspect()

        def finish(argv, **kwargs):
            version.assert_called_once_with(["claude", "--version"], cwd=scope["repository"],
                                            env=expected_env, stderr=subprocess.DEVNULL)
            self.assertEqual(argv, [sys.executable, "-I", "-S", "-B",
                                   str(session / "plugin/scripts/forgeward-host.py"),
                                   "claude", "--profile", "standard"])
            self.assertEqual(kwargs["cwd"], scope["repository"])
            self.assertEqual(kwargs["env"], expected_env)
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            return 0

        argv = [str(CONFORMANCE), "run", "claude", "--context", "synthetic", "--live", "--host"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                mock.patch.object(conformance.fixture, "create", return_value=scope), \
                mock.patch.object(conformance.fixture, "isolated_env", return_value=env), \
                mock.patch.object(conformance.subprocess, "check_output", return_value=b"example") as version, \
                mock.patch.object(conformance.subprocess, "call", side_effect=finish) as host, \
                mock.patch.object(conformance, "inspect", return_value=observation) as inspect, \
                mock.patch.object(gate, "emit"):
            self.assertEqual(conformance.main(), 0)
        host.assert_called_once()
        inspect.assert_called_once_with(session, scope, "claude")
        sample = gate.policy.parse((session / "sample.json").read_bytes())
        self.assertEqual(sample["mode"], "host")
        self.assertEqual(sample["version"], "example")
        self.assertEqual(sample["observation"], observation)

    def test_process_exit_does_not_replace_a_report(self):
        for mode, status, options in (("direct", 0, {}), ("host", 1, {"host": True})):
            with self.subTest(mode=mode):
                session = self.root / mode
                (session / "work").mkdir(parents=True)
                scope = dict(self.scope, repository=(session / "work").as_posix())
                with mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                        mock.patch.object(conformance.fixture, "create", return_value=scope), \
                        mock.patch.object(conformance.subprocess, "check_output", return_value=b"example"), \
                        mock.patch.object(conformance.subprocess, "call", return_value=status) as cli, \
                        mock.patch.object(gate, "emit"):
                    self.assertEqual(conformance.run("codex", "synthetic", **options), 1)
                cli.assert_called_once()
                sample_path = session / "sample.json"
                sample = gate.policy.parse(sample_path.read_bytes())
                self.assertEqual(sample["mode"], mode)
                self.assertIsNone(sample["observation"])
                self.assertIn("found 0", sample["stop"])
                self.assertEqual(conformance.matrix([sample_path])["rows"][0]["outcome"], "unmeasured")
        self.assertEqual(conformance.stop_reason(b"CONFORMANCE_STOP permission\n"),
                         "client declared permission")
        self.assertEqual(conformance.stop_reason(b"Claude Code can't use your Claude subscription"),
                         "client reported subscription unavailable")
        self.assertIsNone(conformance.stop_reason(b"arbitrary transcript content"))

    def test_revocation_requires_valid_new_authority(self):
        self.write_report(evidence_for=parity.without_review("testing"))
        for raw in (b"", b"arbitrary", self.run_id.encode() + b"\nextra"):
            self.current.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "missing terminal revocation"):
                self.inspect()

    def test_launch_settings_conflict_is_unconfirmed(self):
        def conflicting(plan):
            evidence = parity.all_pass(plan)
            evidence["receipts"]["testing"]["model"] = "different-model"
            return evidence
        self.write_report(evidence_for=conflicting)
        self.current.write_bytes(b"d" * 40 + b"\n")
        observation = self.inspect()
        self.assertEqual(observation["decision"], "ERROR")
        self.assertFalse(observation["coverage"]["launch"]["evidenced"])

    def test_blocker_is_evidence_of_measurement(self):
        def blocked(plan):
            evidence = parity.all_pass(plan)
            parity.review(evidence, "testing")["output"] = parity.returned_output(
                plan, "testing", verdict="FAIL", findings=[parity.finding("High")])
            return evidence
        self.write_report(evidence_for=blocked)
        self.current.write_bytes(b"d" * 40 + b"\n")
        observation = self.inspect()
        self.assertEqual(observation["decision"], "FAIL")
        self.assertTrue(observation["coverage"]["testing"]["evidenced"])

    def test_run_requires_explicit_live_flag(self):
        # An empty PATH directory keeps an omitted-flag regression offline.
        env = {"PATH": str(self.root), "TMPDIR": str(self.root)}
        if os.name == "nt":
            # Windows Python needs SystemRoot to initialize its random source.
            env["SystemRoot"] = os.environ["SystemRoot"]
        for options in ([], ["--host"]):
            with self.subTest(options=options):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(CONFORMANCE),
                     "run", "claude", "--context", "synthetic", *options],
                    cwd=str(self.root), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"the following arguments are required: --live", result.stderr)
                self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    unittest.main()
