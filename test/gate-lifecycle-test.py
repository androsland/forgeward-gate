"""Both launch adapters, real Git worktrees and helpers, synthetic responses only."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
SPEC = importlib.util.spec_from_file_location("fixtures", str(HERE / "gate-parity-test.py"))
fixtures = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixtures)
GATE = [sys.executable, "-I", "-B", "-S", str(SCRIPTS / "forgeward-gate.py")]
WRITER = str(SCRIPTS / "forgeward-write-marker.sh")
GUARD = str(SCRIPTS / "forgeward-workspace-guard.sh")


class Lifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gate evidence ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "work"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        if os.name == "nt" and not self.env.get("FORGEWARD_GIT_BASH"):
            self.env["FORGEWARD_GIT_BASH"] = subprocess.check_output(
                ["cygpath", "-am", "/usr/bin/bash.exe"]).decode().strip()
        self.git("init", "--template=", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.git("config", "forgeward.gate", "enabled")
        file = self.repo / "file"
        file.write_text("before")
        self.git("add", "file")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("branch", "boundary")
        file.write_text("after")
        self.git("commit", "-qam", "review")
        self.head = self.git("rev-parse", "HEAD")
        self.marker = self.repo / ".git/forgeward-gate-markers/main.json"
        self.run_file = self.repo / ".git/forgeward-gate-runs" / self.head

    def call(self, cmd, data=b"", rc=0):
        # Native Python cannot launch a .sh by its shebang. Use the same
        # Git Bash for the fixture setup and pre-push checks as the adapter.
        if os.name == "nt" and cmd[0].endswith(".sh"):
            cmd = [self.env["FORGEWARD_GIT_BASH"], "--noprofile", "--norc",
                   Path(cmd[0]).as_posix()] + cmd[1:]
        proc = subprocess.run(cmd, cwd=str(self.repo), env=self.env, input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, rc, (cmd, proc.stdout, proc.stderr))
        return proc.stdout.decode(), proc.stderr.decode()

    def git(self, *args):
        return self.call(["git"] + list(args))[0].strip()

    def start(self, runtime, model, profile="standard", capabilities=None, previous=None):
        out, _ = self.call([WRITER, "--revoke", self.head])
        run = out.strip().split("RUN_ID=")[-1]
        directory = self.root / run
        directory.mkdir()
        self.assertFalse(self.marker.exists())
        baseline = self.call([GUARD, "snapshot", self.head])[0]
        (directory / "snapshot").write_bytes(baseline.encode())
        request = fixtures.make_plan(runtime, model)["request"]
        request["capabilities"] = capabilities or {}
        args = ["preflight", str(directory), "boundary", self.base, self.head, run, profile]
        if previous:
            args += ["--previous", str(previous)]
        text, _ = self.call(GATE + args, json.dumps(request).encode())
        plan = json.loads((directory / "plan.json").read_text())
        self.assertIn("PLAN_ID=" + fixtures.policy.digest(plan), text)
        self.assertIn("ACHIEVABLE=" + plan["achievable"], text)
        self.assertIn(self.head, text)
        self.assertIn(profile, text)
        return directory, plan

    def finish(self, pair, expected, raw=None):
        directory, plan = pair
        if raw is None:
            raw = json.dumps(fixtures.all_pass(plan)).encode()
        text, err = self.call(GATE + ["finish", str(directory), self.head, fixtures.policy.digest(plan)],
                              raw, int(expected != "PASS"))
        report = json.loads((directory / "report.json").read_text())
        self.assertEqual(report["decision"], expected, (text, err))
        self.assertEqual(report["authorized"], expected == "PASS")
        self.assertIn((directory / "report.txt").read_text(encoding="utf-8").strip(), text)
        self.assertEqual(self.marker.exists(), expected == "PASS")
        if expected != "PASS":
            self.assertNotEqual(self.run_file.read_text().strip(), plan["run_id"])
            self.assertIsNone(report["marker"])
        return report, err

    def test_tiers_actual_hook_and_rerun_with_bad_input(self):
        for config in fixtures.LAUNCHES:
            for profile, result in (("standard", "STANDARD_PASS"), ("full", "PASS")):
                pair = self.start(*config, profile=profile)
                report, _ = self.finish(pair, "PASS")
                self.assertEqual(report["marker"], result)
                receipt = json.loads(self.marker.read_text())
                self.assertEqual(receipt["result"], result)
                self.assertEqual(receipt["run_id"], pair[1]["run_id"])
                self.assertEqual(receipt["fired"].split(","), sorted(pair[1]["required"]))
                self.env["FORGEWARD_SECRET_SCAN"] = "skip"
                ref = "refs/heads/main {} refs/heads/main {}\n".format(self.head, self.base).encode()
                hook = [str(SCRIPTS / "forgeward-pre-push.sh"), "origin", "example.invalid"]
                self.call(hook, ref)
                for bad, reason in [(b"", "malformed"), (b'{"schema":1,"schema":1}', "duplicate")]:
                    rerun = self.start(*config, profile="full")
                    failure, _ = self.finish(rerun, "INCOMPLETE", bad)
                    self.assertIn(reason, failure["reasons"][0])
                    self.assertIn("PUSH BLOCKED", self.call(hook, ref, 1)[1])

    def test_offline_verifier_requires_trusted_pins_and_cannot_reauthorize(self):
        for config in fixtures.LAUNCHES:
            pair = self.start(*config)
            report, _ = self.finish(pair, "PASS")
            raw = (pair[0] / "report.json").read_bytes()
            self.call([WRITER, "--revoke", self.head])
            original = self.run_file.read_bytes()
            cmd = GATE + ["verify", report["plan_id"], hashlib.sha256(raw).hexdigest()]
            text, _ = self.call(cmd, raw)
            self.assertIn("Offline verification only", text)
            self.assertIn("Historical report", text)
            self.assertIn("Marker result — STANDARD_PASS", text)
            bundle = {k: report[k] for k in ("schema", "plan", "plan_id", "evidence", "workspace")}
            payload = json.dumps(bundle).encode()
            offline = GATE + ["assess", report["plan_id"], hashlib.sha256(payload).hexdigest(), "--json"]
            assessment = json.loads(self.call(offline, payload)[0])
            self.assertEqual(assessment["decision"], "PASS")
            self.assertIsNone(assessment["marker"])
            self.assertFalse(assessment["authorized"])
            self.assertIn("digest mismatch", self.call(cmd, raw + b" ", 2)[1])
            self.assertIn("plan digest mismatch", self.call(cmd[:-2] + ["0" * 64, cmd[-1]], raw, 2)[1])
            contradiction = json.dumps(dict(report, reasons=["mandatory coverage missing"])).encode()
            self.assertIn("reasons disagree", self.call(
                cmd[:-1] + [hashlib.sha256(contradiction).hexdigest()], contradiction, 2)[1])
            report["evidence"]["reviews"] = []
            changed = json.dumps(report).encode()
            self.assertIn("disagrees", self.call(cmd[:-1] + [hashlib.sha256(changed).hexdigest()],
                                                changed, 2)[1])
            self.assertFalse(self.marker.exists())
            self.assertEqual(self.run_file.read_bytes(), original)

    def test_limits_are_visible_and_carried_without_positive_credit(self):
        for config in fixtures.LAUNCHES:
            limit = {"targeted.gate": dict(state="unavailable", reason="restricted here")}
            first = self.start(*config, capabilities=limit)
            self.assertIn("restricted here", (first[0] / "preflight.txt").read_text(encoding="utf-8"))
            self.assertEqual(first[1]["achievable"], "no")
            self.finish(first, "UNAVAILABLE")
            unknown = {"targeted.gate": dict(state="unknown", reason="No new information")}
            second = self.start(*config, capabilities=unknown, previous=first[0] / "report.json")
            self.assertEqual(second[1]["achievable"], "no")
            self.finish(second, "UNAVAILABLE")
            restored = self.start(*config, capabilities={"targeted.gate": dict(
                state="available", reason="explicit updated observation")}, previous=first[0] / "report.json")
            self.assertEqual(restored[1]["achievable"], "unknown")
            self.finish(restored, "INCOMPLETE", b"{}")

    def test_late_limitation_only_carries_missing_coverage(self):
        directory, plan = self.start(*fixtures.LAUNCHES[1])
        evidence = fixtures.all_pass(plan)
        name = "supply-chain"
        checks = plan["required"][name]
        fixtures.review(evidence, name).update(
            state="unavailable", reason="mandatory source unavailable",
            output=fixtures.returned_output(plan, name, verdict=None, completed=checks[:-1]))
        report, _ = self.finish((directory, plan), "UNAVAILABLE", json.dumps(evidence).encode())
        raw = (directory / "report.json").read_bytes()
        cmd = GATE + ["verify", report["plan_id"], hashlib.sha256(raw).hexdigest()]
        self.assertIn("Recomputed evidence decision — UNAVAILABLE", self.call(cmd, raw, 1)[0])
        again = self.start(*fixtures.LAUNCHES[1], previous=directory / "report.json")
        self.assertEqual([k for k, v in again[1]["capabilities"].items()
                          if v["state"] == "unavailable"], checks[-1:])
        self.finish(again, "UNAVAILABLE")

    def test_persisted_malformed_envelope_retains_only_safe_results(self):
        directory, plan = self.start(*fixtures.LAUNCHES[0])
        evidence = fixtures.all_pass(plan)
        forbidden = "-----BEGIN PRIVATE KEY-----"
        evidence["unexpected"] = forbidden
        fixtures.review(evidence, "testing")["output"] = fixtures.returned_output(
            plan, "testing", verdict="FAIL", findings=[fixtures.finding("High")])
        report, err = self.finish((directory, plan), "FAIL", json.dumps(evidence).encode())
        self.assertIn("invalid evidence fields", report["reasons"])
        self.assertIn("testing reported a Critical or High finding", report["reasons"])
        self.assertIsNone(report["evidence"])
        self.assertNotIn(forbidden, err)
        for name in ("report.json", "report.txt"):
            self.assertNotIn(forbidden.encode(), (directory / name).read_bytes())
        raw = (directory / "report.json").read_bytes()
        cmd = GATE + ["verify", report["plan_id"], hashlib.sha256(raw).hexdigest()]
        self.assertIn("report disagrees with recomputed evidence", self.call(cmd, raw, 2)[1])

    def test_workspace_and_supersession_fail_closed(self):
        for config in fixtures.LAUNCHES:
            pair = self.start(*config)
            (self.repo / "file").write_text("new " + config[0])
            report, _ = self.finish(pair, "ERROR")
            self.assertEqual(report["workspace"], "changed")
            earlier = self.start(*config)
            later = self.start(*config)
            self.assertNotEqual(earlier[1]["run_id"], later[1]["run_id"])
            self.assertEqual(self.finish(earlier, "ERROR")[0]["workspace"], "changed")
            # Deliberate existing semantics. The loser's terminal revoke supersedes both.
            self.assertEqual(self.finish(later, "ERROR")[0]["workspace"], "changed")

    def test_invalid_plan_snapshot_and_writer_refusal(self):
        pair = self.start(*fixtures.LAUNCHES[0])
        modified = dict(pair[1], policy="different")
        (pair[0] / "plan.json").write_text(json.dumps(modified))
        self.assertIn("incompatible policy", self.finish(pair, "ERROR")[0]["reasons"])
        pair = self.start(*fixtures.LAUNCHES[0])
        (pair[0] / "snapshot").write_bytes(b"truncated")
        evidence = fixtures.all_pass(pair[1])
        fixtures.review(evidence, "testing")["output"] = fixtures.returned_output(
            pair[1], "testing", verdict="FAIL", findings=[fixtures.finding("High")])
        failed, _ = self.finish(pair, "ERROR", json.dumps(evidence).encode())
        self.assertIn("snapshot", str(failed["reasons"]))
        self.assertIn("testing reported a Critical or High finding", failed["reasons"])
        pair = self.start(*fixtures.LAUNCHES[0])
        self.git("update-ref", "refs/heads/boundary", self.head)
        report, err = self.finish(pair, "ERROR")
        self.assertIn("marker writer refused this run", report["reasons"])
        self.assertIn("moved", err)
        raw = (pair[0] / "report.json").read_bytes()
        cmd = GATE + ["verify", report["plan_id"], hashlib.sha256(raw).hexdigest()]
        self.assertIn("marker writer refused", self.call(cmd, raw, 1)[0])


if __name__ == "__main__":
    unittest.main()
