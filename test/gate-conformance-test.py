"""Offline checks for live conformance evidence and its explicit opt-in."""

import importlib.util
import io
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

    def version_process(self, data=b"0.177.4\n", status=0):
        process = mock.MagicMock()
        process.__enter__.return_value = process
        process.stdout = io.BytesIO(data)
        process.wait.return_value = status
        process.poll.return_value = status
        return mock.patch.object(conformance.subprocess, "Popen", return_value=process)

    def test_valid_observation_matches_the_plan_and_measured_evidence(self):
        report = self.write_report()
        plan = report["plan"]
        observation = self.inspect()
        self.observe.assert_called_once_with(plan, None, None)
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
            version.assert_called_once_with(
                ["claude", "--version"], cwd=scope["repository"], env=expected_env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.assertEqual(argv, [sys.executable, "-I", "-S", "-B",
                                   str(session / "plugin/scripts/forgeward-host.py"),
                                   "claude", "--profile", "standard"])
            self.assertEqual(kwargs, dict(cwd=scope["repository"], env=expected_env))
            return 0

        argv = [str(CONFORMANCE), "run", "claude", "--context", "synthetic", "--live", "--host"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                mock.patch.object(conformance.fixture, "create", return_value=scope), \
                mock.patch.object(conformance.fixture, "isolated_env", return_value=env), \
                self.version_process(b"2.1.348 (Claude Code)\n") as version, \
                mock.patch.object(conformance.subprocess, "call", side_effect=finish) as host, \
                mock.patch.object(conformance, "inspect", return_value=observation) as inspect, \
                mock.patch.object(gate, "emit"):
            self.assertEqual(conformance.main(), 0)
        host.assert_called_once()
        inspect.assert_called_once_with(session, scope, "claude")
        sample = gate.policy.parse((session / "sample.json").read_bytes())
        self.assertEqual(sample["mode"], "host")
        self.assertEqual(sample["version"], "2.1.348 (Claude Code)")
        self.assertEqual(sample["observation"], observation)
        self.assertEqual({p.name for p in session.iterdir()},
                         {"artifacts", "plugin", "sample.json", "work"})

    def test_direct_opens_no_client_session_or_transcript(self):
        self.write_report()
        observation = self.inspect()
        for runtime, metadata, response, status in (
            ("claude", b"2.1.348 (Claude Code)\n", b"0\n", 0),
            ("codex", b"codex-cli 0.177.4-alpha.1\r\n", b"255\r\n", 1),
        ):
            with self.subTest(runtime=runtime):
                session = self.root / runtime
                work = session / "work"
                work.mkdir(parents=True)
                scope = dict(self.scope, repository=str(work))
                env = conformance.fixture.isolated_env()
                with mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                        mock.patch.object(conformance.fixture, "create", return_value=scope), \
                        mock.patch.object(conformance.fixture, "isolated_env", return_value=env), \
                        self.version_process(metadata) as version, \
                        mock.patch.object(conformance.subprocess, "call") as cli, \
                        mock.patch.object(sys, "stdin", buffer=io.BytesIO(response)), \
                        mock.patch.object(conformance, "inspect", return_value=observation) as inspect, \
                        mock.patch.object(gate, "emit") as output:
                    self.assertEqual(conformance.run(runtime, "synthetic"), status)
                version.assert_called_once_with(
                    [runtime, "--version"], cwd=str(work), env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                cli.assert_not_called()
                inspect.assert_called_once_with(session, scope, runtime)
                prompt = output.call_args_list[1][0][0]
                for detail in (runtime, str(work), str(session / "artifacts"), scope["base"],
                               scope["head"], str(session / "plugin/skills/gate/SKILL.md"),
                               "No ship handoff", "existing authorized"):
                    self.assertIn(detail, prompt)
                sample_path = session / "sample.json"
                sample = gate.policy.parse(sample_path.read_bytes())
                self.assertEqual(sample["version"], metadata.decode().strip())
                self.assertEqual(sample["exit"], int(response))
                self.assertEqual(sample["observation"], observation)
                row = conformance.matrix([sample_path])["rows"][0]
                self.assertEqual(row["outcome"], "PASS" if status == 0 else "client-error")
                self.assertEqual({p.name for p in session.iterdir()},
                                 {"artifacts", "plugin", "sample.json", "work"})

    def test_process_exit_does_not_replace_a_report(self):
        for mode, status, options in (("direct", 0, {}), ("host", 1, {"host": True})):
            with self.subTest(mode=mode):
                session = self.root / mode
                (session / "work").mkdir(parents=True)
                scope = dict(self.scope, repository=(session / "work").as_posix())
                with mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                        mock.patch.object(conformance.fixture, "create", return_value=scope), \
                        self.version_process(), \
                        mock.patch.object(conformance.subprocess, "call", return_value=status) as cli, \
                        mock.patch.object(sys, "stdin", buffer=io.BytesIO(b"0\n")), \
                        mock.patch.object(gate, "emit"):
                    self.assertEqual(conformance.run("codex", "synthetic", **options), 1)
                if mode == "host":
                    cli.assert_called_once()
                else:
                    cli.assert_not_called()
                sample_path = session / "sample.json"
                sample = gate.policy.parse(sample_path.read_bytes())
                self.assertEqual(sample["mode"], mode)
                self.assertIsNone(sample["observation"])
                self.assertIn("found 0", sample["stop"])
                self.assertEqual(conformance.matrix([sample_path])["rows"][0]["outcome"], "unmeasured")

    def test_direct_stop_cancellation_and_untrusted_input_stay_unmeasured(self):
        for index, (response, reason) in enumerate((
            (b"", "operator response missing"),
            (b"0", "invalid operator response"),
            (b"256\n", "invalid operator response"),
            (b"CONFORMANCE_STOP permission\n", "operator reported permission"),
            (b"CONFORMANCE_STOP arbitrary transcript\n", "invalid operator response"),
            (b"arbitrary transcript" * 100, "invalid operator response"),
            (None, "operator interrupted client, reviewer stops unconfirmed"),
        )):
            with self.subTest(index=index):
                session = self.root / str(index)
                (session / "work").mkdir(parents=True)
                scope = dict(self.scope, repository=str(session / "work"))
                stream = mock.Mock(wraps=io.BytesIO(response or b""))
                if response is None:
                    stream.readline.side_effect = KeyboardInterrupt
                with mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                        mock.patch.object(conformance.fixture, "create", return_value=scope), \
                        self.version_process(), \
                        mock.patch.object(conformance.subprocess, "call") as cli, \
                        mock.patch.object(sys, "stdin", buffer=stream), \
                        mock.patch.object(conformance, "inspect") as inspect, \
                        mock.patch.object(gate, "emit") as output:
                    self.assertEqual(conformance.run("claude", "synthetic"), 1)
                stream.readline.assert_called_once_with(65)
                cli.assert_not_called()
                inspect.assert_not_called()
                raw = (session / "sample.json").read_bytes()
                sample = gate.policy.parse(raw)
                self.assertIsNone(sample["exit"])
                self.assertIsNone(sample["observation"])
                self.assertEqual(sample["stop"], reason)
                self.assertNotIn(b"arbitrary transcript", raw)
                self.assertNotIn("arbitrary transcript", str(output.mock_calls))

    def test_version_probe_rejects_unsuitable_metadata_without_exposing_it(self):
        for index, (data, status) in enumerate((
            (b"2.1.348 (Claude Code)\nprivate diagnostic\n", 0),
            (b"1." + b"2" * 126 + b".3\n", 0),
            (b"\x1bprivate diagnostic", 0),
            (b"private diagnostic", 0),
            (b"private diagnostic", 1),
            (b"2.1.348 (Claude Code)", 1),
        )):
            with self.subTest(index=index):
                session = self.root / str(index)
                (session / "work").mkdir(parents=True)
                scope = dict(self.scope, repository=str(session / "work"))
                with mock.patch.object(conformance.tempfile, "mkdtemp", return_value=str(session)), \
                        mock.patch.object(conformance.fixture, "create", return_value=scope), \
                        self.version_process(data, status), \
                        mock.patch.object(conformance.subprocess, "call") as cli, \
                        mock.patch.object(conformance, "handoff") as handoff, \
                        mock.patch.object(gate, "emit") as output:
                    self.assertEqual(conformance.run("claude", "synthetic"), 1)
                handoff.assert_not_called()
                cli.assert_not_called()
                raw = (session / "sample.json").read_bytes()
                self.assertIsNone(gate.policy.parse(raw)["version"])
                self.assertNotIn(b"private diagnostic", raw)
                self.assertNotIn("private diagnostic", str(output.mock_calls))

    def test_live_context_is_rejected_without_recording_user_input(self):
        for label in ("private token", "a" * 65, "a\nprivate token"):
            argv = [str(CONFORMANCE), "run", "claude", "--context", label, "--live"]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(conformance, "run") as run, \
                    mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as stopped:
                    conformance.main()
            self.assertEqual(stopped.exception.code, 2)
            run.assert_not_called()
            self.assertNotIn(label, stderr.getvalue())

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

    def test_launch_is_unconfirmed_without_recomputed_receipts(self):
        report = self.write_report(lambda plan: dict(parity.all_pass(plan), outcome="cancelled"))
        self.current.write_bytes(b"d" * 40 + b"\n")
        with mock.patch.object(gate, "recompute", return_value=dict(report, evidence=None)):
            observation = self.inspect()
        self.assertEqual(observation["decision"], "CANCELLED")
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
