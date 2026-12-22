"""Incremental reruns: real Git repositories, the real scripts, synthetic reviewer replies only."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = ROOT / "scripts"
SPEC = importlib.util.spec_from_file_location("fixtures", str(HERE / "gate-parity-test.py"))
fixtures = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixtures)
policy = fixtures.policy
gate = fixtures.gate
GATE = [sys.executable, "-I", "-B", "-S", str(SCRIPTS / "forgeward-gate.py")]
WRITER = str(SCRIPTS / "forgeward-write-marker.sh")
GUARD = str(SCRIPTS / "forgeward-workspace-guard.sh")
HOOK = str(SCRIPTS / "forgeward-pre-push.sh")
# The 0.42.1 engine. It stays reachable only while that branch lands by merge, never squash.
H1_COMMIT = "3caf6b1a1537471975493425f4c1213759569b54"
ACCEPTANCE = sorted(("compliance", "privacy", "accessibility", "ai-output", "seo", "supply-chain",
                     "targeted", "maintainability", "testing", "performance", "api-contract"))
BASE_FILES = {
    "src/app.ts": "export const app = 1;\n",
    "src/auth/session.ts": "export const session = 1;\n",
    "db/schema.sql": "create table plants (id integer);\n",
    "README.md": "# Plants\n",
    "CHANGELOG.md": "# Changelog\n",
    ".github/workflows/ci.yml": "on: push\n",
    "CODEOWNERS": "* @example\n",
    "test/workflow-test.sh": "echo ok\n",
    "tests/test_unit.py": "assert True\n",
    "docs/guide.md": "# Guide\n",
}
CI_FIX = {".github/workflows/ci.yml": "on: [push, pull_request]\n", "CODEOWNERS": "* @example/team\n",
          "test/workflow-test.sh": "echo fixed\n"}


class Run:
    def __init__(self, directory, plan, text, head):
        self.directory, self.plan, self.text, self.head = directory, plan, text, head
        lines = dict(line.split("=", 1) for line in text.splitlines()
                     if line.startswith(("LAUNCH=", "REUSE=")))
        self.launch = [name for name in lines["LAUNCH"].split(",") if name]
        self.reuse = [name for name in lines["REUSE"].split(",") if name]

    @property
    def decisions(self):
        return self.plan["reuse"]["decisions"]

    @property
    def refusal(self):
        return self.plan["reuse"]["inputs"]["refusal"]


# Runs the real engine, and a given command immediately before it saves a finished
# ledger entry: the latest moment a newer run can start on this commit unseen.
INTERLEAVE = """\
import importlib.util, json, os, subprocess, sys
spec = importlib.util.spec_from_file_location("forgeward_gate_interleaved", sys.argv[1])
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
written = gate.save


def save(path, data):
    if path.parent.name == gate.LEDGER and json.loads(data.decode())["state"] == "finished":
        subprocess.run(json.loads(os.environ["FORGEWARD_TEST_INTERLEAVE"]), check=True,
                       stdout=subprocess.DEVNULL)
    return written(path, data)


gate.save = save
sys.argv = sys.argv[1:]
sys.exit(gate.main())
"""

# Synthetic credential-shaped text: the output screen rejects the reply that carries it.
REJECTED = "api_key=synthetic-not-a-real-value"


def evidence(plan, fail=(), malformed=(), rejected=()):
    result = fixtures.all_pass(plan)
    for name in fail:
        fixtures.review(result, name)["output"] = fixtures.returned_output(
            plan, name, verdict="FAIL", findings=[fixtures.finding("High")])
    for name in malformed:
        fixtures.review(result, name)["output"] = fixtures.returned_output(plan, name, verdict=None)
    for name in rejected:
        fixtures.review(result, name)["output"] = "Checked " + REJECTED + "\n" + fixtures.returned_output(plan, name)
    return result


class Repo(unittest.TestCase):
    """A repository on branch feature, based on main, with one reviewed commit."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gate incremental ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "work"
        self.repo.mkdir()
        self.runs = self.root / "runs"
        self.runs.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", FORGEWARD_SECRET_SCAN="skip")
        if os.name == "nt" and not self.env.get("FORGEWARD_GIT_BASH"):
            self.env["FORGEWARD_GIT_BASH"] = subprocess.check_output(
                ["cygpath", "-am", "/usr/bin/bash.exe"]).decode().strip()
        self.git("init", "--template=", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.git("config", "forgeward.gate", "enabled")
        self.base = self.commit(BASE_FILES, "base")
        self.git("checkout", "-qb", "feature")
        self.head = self.commit({"src/app.ts": "export const app = 2;\n"}, "review")
        self.ledger = self.repo / ".git/forgeward-gate-ledger/feature.json"
        self.marker = self.repo / ".git/forgeward-gate-markers/feature.json"
        self.preflights = self.repo / ".git/forgeward-gate-preflights"

    def call(self, cmd, data=b"", rc=0, cwd=None):
        # Native Python cannot launch a .sh by its shebang. Use the adapter's Git Bash.
        if os.name == "nt" and cmd[0].endswith(".sh"):
            cmd = [self.env["FORGEWARD_GIT_BASH"], "--noprofile", "--norc",
                   Path(cmd[0]).as_posix()] + cmd[1:]
        proc = subprocess.run(cmd, cwd=str(cwd or self.repo), env=self.env, input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rc is not None:
            self.assertEqual(proc.returncode, rc, (cmd, proc.stdout, proc.stderr))
        return proc.stdout.decode(), proc.stderr.decode()

    def git(self, *args, cwd=None):
        return self.call(["git"] + list(args), cwd=cwd)[0].strip()

    def commit(self, changes, message="change"):
        for path, content in changes.items():
            file = self.repo / path
            if content is None:
                file.unlink()
            else:
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(content)
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def rewind(self, head, ledger):
        """Back to `head` and the branch ledger `ledger`, as if no run had happened since."""
        self.git("checkout", "-q", "-B", "feature", head)
        self.ledger.write_bytes(ledger)
        shutil.rmtree(str(self.preflights), ignore_errors=True)
        entry = json.loads(ledger)
        if entry["state"] == "finished":
            self.preflights.mkdir()
            (self.preflights / entry["head"]).write_text(entry["run_id"] + "\n")

    def request(self, runtime="claude", model="sonnet", skip=None):
        request = fixtures.make_plan(runtime, model)["request"]
        request["skip"] = {"data-migration": "absent"} if skip is None else skip
        return request

    def start(self, request=None, profile="standard", flags=("--previous", "last"), rc=0, cwd=None,
              gate_cmd=GATE):
        head = self.git("rev-parse", "HEAD", cwd=cwd)
        out, _ = self.call([WRITER, "--revoke", head], cwd=cwd)
        run = out.strip().split("RUN_ID=")[-1]
        directory = Path(tempfile.mkdtemp(prefix="run.", dir=str(self.runs)))
        baseline = self.call([GUARD, "snapshot", head], cwd=cwd)[0]
        (directory / "snapshot").write_bytes(baseline.encode())
        args = ["preflight", str(directory), "main", self.git("rev-parse", "main", cwd=cwd), head, run,
                profile] + list(flags)
        text, err = self.call(gate_cmd + args, json.dumps(request or self.request()).encode(), rc, cwd=cwd)
        if rc:
            return err
        plan = json.loads((directory / "plan.json").read_text())
        self.assertIn("PLAN_ID=" + policy.digest(plan), text)
        return Run(directory, plan, text, head)

    def finish(self, run, expected, result=None, raw=None, cwd=None, gate_cmd=GATE):
        if raw is None:
            raw = json.dumps(fixtures.all_pass(run.plan) if result is None else result).encode()
        text, err = self.call(gate_cmd + ["finish", str(run.directory), run.head, policy.digest(run.plan)],
                              raw, int(expected != "PASS"), cwd=cwd)
        report = json.loads((run.directory / "report.json").read_text())
        self.assertEqual(report["decision"], expected, (report["reasons"], err))
        self.assertEqual(report["authorized"], expected == "PASS")
        return report

    def push(self, head, allowed):
        ref = "refs/heads/feature {} refs/heads/feature {}\n".format(head, self.base).encode()
        _, err = self.call([HOOK, "origin", "example.invalid"], ref, 0 if allowed else 1)
        if not allowed:
            self.assertIn("PUSH BLOCKED", err)

    def assert_full(self, run, reason):
        """Every required reviewer launches and each states the same plan-wide refusal."""
        self.assertEqual(run.launch, sorted(run.plan["required"]))
        self.assertEqual(run.reuse, [])
        reasons = {d["reason"] for d in run.decisions.values()}
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn(reason, reasons.pop())
        self.assertEqual({d["action"] for d in run.decisions.values()}, {"run"})

    def failed_first_run(self, request=None):
        """Run 1: ten pass and targeted reports a High finding."""
        first = self.start(request)
        self.assertEqual(first.launch, ACCEPTANCE)
        report = self.finish(first, "FAIL", evidence(first.plan, fail=("targeted",)))
        return first, report

    def ledger_entry(self):
        return json.loads(self.ledger.read_text())


class Incremental(Repo):
    def test_01_acceptance_ci_fix_reuses_only_seo_and_accessibility(self):
        first, _ = self.failed_first_run()
        self.assertIn("Launch 11 of 11 required reviewers; reuse 0.", first.text)
        self.assertFalse(self.marker.exists())
        fix = self.commit(CI_FIX, "fix")
        second = self.start()
        # H2: exactly seo and accessibility are reused; every other required reviewer runs.
        self.assertEqual(second.reuse, ["accessibility", "seo"])
        self.assertEqual(second.launch, [n for n in ACCEPTANCE if n not in ("accessibility", "seo")])
        self.assertEqual(len(second.launch), 9)
        self.assertIn("Launch 9 of 11 required reviewers; reuse 2.", second.text)
        self.assertEqual(second.decisions["targeted"]["reason"], "previous result: FAIL")
        self.assertEqual(second.decisions["compliance"]["reason"],
                         "affected by ci-workflow: .github/workflows/ci.yml")
        self.assertEqual(second.decisions["seo"]["reason"], "unaffected by ci-workflow, codeowners, test")
        self.assertEqual((second.directory / "previous.json").read_bytes(),
                         (first.directory / "report.json").read_bytes())
        report = self.finish(second, "PASS")
        self.assertEqual(report["marker"], "STANDARD_PASS")
        rows = {row["reviewer"]: row for row in report["reviewers"]}
        for name in ACCEPTANCE:
            self.assertTrue(rows[name]["complete_pass"], name)
            self.assertEqual("reused" in rows[name], name in ("accessibility", "seo"))
        self.assertEqual(rows["seo"]["reused"]["plan_id"], policy.digest(first.plan))
        self.assertEqual(rows["seo"]["reused"]["head"], first.head)
        text = (second.directory / "report.txt").read_text(encoding="utf-8")
        self.assertIn("seo — returned, reused from run {} at {}, reviewed ".format(
            first.plan["run_id"], first.head[:12]), text)
        self.assertIn(", agent agent-seo", text)
        self.assertIn("Launched 9 of 11 required reviewers; reused 2.", text)
        entry = self.ledger_entry()
        self.assertEqual((entry["state"], entry["decision"], entry["head"]), ("finished", "PASS", fix))
        self.assertIsNone(entry["closing_run_id"])
        self.push(fix, allowed=True)

    def test_02_shared_auth_or_schema_change_is_a_full_rerun(self):
        self.finish(self.start(), "PASS")
        ledger = self.ledger.read_bytes()
        for path in ("src/auth/session.ts", "db/schema.sql"):
            with self.subTest(path=path):
                self.rewind(self.head, ledger)
                self.commit({path: "changed\n"})
                self.assert_full(self.start(), "uncertainty cannot be bounded: " + path)

    def test_02b_diff_relative_never_narrows_the_delta(self):
        # Pre-fix control: run from a subdirectory with diff.relative set, the delta held
        # only that directory's changes, so an auth change elsewhere reused every reviewer.
        self.finish(self.start(), "PASS")
        self.commit({"src/auth/session.ts": "changed\n"})
        self.git("config", "diff.relative", "true")
        self.assert_full(self.start(cwd=self.repo / "docs"), "uncertainty cannot be bounded: src/auth/session.ts")

    def test_03_root_docs_reuse_only_their_reviewers(self):
        request = self.request(skip={})
        first = self.start(request)
        self.assertIn("data-migration", first.plan["required"])
        self.finish(first, "PASS")
        self.commit({"README.md": "# Plants and herbs\n", "CHANGELOG.md": "# Changelog\n\n- docs\n"})
        second = self.start(request)
        # Testing reruns: a test can assert a root document's text.
        expected = sorted({"ai-output", "data-migration", "performance", "supply-chain"} &
                          set(second.plan["required"]))
        self.assertEqual(second.reuse, expected)
        self.assertEqual(len(expected), 4)
        self.assertEqual(second.decisions["testing"]["reason"], "affected by root-doc: CHANGELOG.md")
        self.assertEqual(second.decisions["api-contract"]["reason"], "affected by root-doc: CHANGELOG.md")
        self.finish(second, "PASS")
        self.commit({"docs/guide.md": "# Guide, revised\n"})
        self.assert_full(self.start(request), "uncertainty cannot be bounded: docs/guide.md")

    def test_04_newly_required_reviewer_runs(self):
        self.finish(self.start(self.request(skip={"data-migration": "absent", "seo": "no pages"})), "PASS")
        second = self.start()
        self.assertEqual(second.launch, ["seo"])
        self.assertEqual(second.decisions["seo"], dict(action="run", reason="newly required"))

    def malformed_first_run(self):
        """Run 1: privacy omits its verdict and ai-output carries screen-rejected text."""
        first = self.start()
        report = self.finish(first, "INCOMPLETE", evidence(first.plan, malformed=("privacy",),
                                                            rejected=("ai-output",)))
        # The malformed replies null the whole evidence. Reuse reads only "reusable".
        self.assertIsNone(report["evidence"])
        self.assertEqual(sorted(e["reviewer"] for e in report["reusable"]),
                         [n for n in ACCEPTANCE if n not in ("ai-output", "privacy")])
        return first, report

    def test_05_malformed_reply_on_unchanged_head_relaunches_only_that_reviewer(self):
        # Pre-fix control: fails when reuse reads "evidence", which one malformed reply nulls.
        first, report = self.malformed_first_run()
        second = self.start()
        self.assertEqual(second.launch, ["ai-output", "privacy"])
        self.assertEqual(second.decisions["privacy"]["reason"], "previous result: incomplete")
        self.assertEqual(second.decisions["ai-output"]["reason"], "previous result: incomplete")
        self.assertEqual(second.decisions["seo"]["reason"], "no changes since the previous review")
        self.assertIn("Launch 2 of 11 required reviewers; reuse 9.", second.text)
        final = self.finish(second, "PASS")
        for saved in (report, final):
            self.assertFalse(any(REJECTED in text for text in fixtures.decoded_strings(saved)))
        for directory in (first.directory, second.directory):
            for name in ("report.json", "report.txt"):
                self.assertNotIn(REJECTED.encode(), (directory / name).read_bytes())

    def test_05b_tampered_reusable_entry_is_refused(self):
        # Wrong-fix control: trusting stored entries without re-accounting each passes test 05
        # and fails here. The evidence is null, so only the per-entry check can refuse it.
        first, report = self.malformed_first_run()
        path = first.directory / "report.json"
        entry = self.ledger_entry()
        seo = next(e for e in report["reusable"] if e["reviewer"] == "seo")
        statement, verdict = seo["review"]["output"].splitlines()
        cases = (
            ("verdict", statement + "\n" + verdict.replace("PASS", "FAIL")),
            ("finding", fixtures.returned_output(first.plan, "seo", findings=[fixtures.finding("Low")])),
        )
        for label, output in cases:
            with self.subTest(edit=label):
                altered = json.loads(gate.encoded(report))
                next(e for e in altered["reusable"] if e["reviewer"] == "seo")["review"]["output"] = output
                raw = gate.encoded(altered)
                path.write_bytes(raw)
                self.ledger.write_bytes(gate.encoded(dict(entry, report_sha256=hashlib.sha256(raw).hexdigest())))
                self.assert_full(self.start(), "previous report fails recomputation")

    def test_06_altered_previous_report_is_a_full_rerun(self):
        first, _ = self.failed_first_run()
        self.commit(CI_FIX)
        ledger = self.ledger.read_bytes()
        path = first.directory / "report.json"
        original = path.read_bytes()
        report = json.loads(original)
        targeted = next(row for row in report["reviewers"] if row["reviewer"] == "targeted")
        targeted["complete_pass"] = True
        altered = gate.encoded(report)
        path.write_bytes(altered)
        self.assert_full(self.start(), "previous report untrusted — digest differs from the branch ledger")
        # The ledger rewritten to match the edit: the digest agrees, recomputation does not.
        entry = json.loads(ledger)
        entry["report_sha256"] = hashlib.sha256(altered).hexdigest()
        self.ledger.write_bytes(gate.encoded(entry))
        self.assert_full(self.start(), "previous report fails recomputation")

    def test_07_changed_base_is_a_full_rerun(self):
        self.failed_first_run()
        self.git("checkout", "-q", "main")
        self.commit({"src/other.ts": "export const other = 1;\n"}, "advance base")
        self.git("checkout", "-q", "feature")
        self.assert_full(self.start(), "base changed")

    def test_08_rewritten_history_is_a_full_rerun(self):
        self.failed_first_run()
        (self.repo / "src/app.ts").write_text("export const app = 3;\n")
        self.git("commit", "-q", "--amend", "-am", "amended")
        self.assert_full(self.start(), "history rewritten")

    def test_09_expired_or_future_results_are_a_full_rerun(self):
        self.failed_first_run()
        self.commit(CI_FIX)
        entry = self.ledger_entry()
        for offset, reason in ((-25 * 3600, "older than 24 hours"), (3600, "finished in the future")):
            with self.subTest(reason=reason):
                self.ledger.write_bytes(gate.encoded(dict(entry, finished_at=int(time.time()) + offset)))
                self.assert_full(self.start(), "previous result stale — " + reason)

    def test_09b_age_boundary_and_failed_merge_base_lookups(self):
        first, _ = self.failed_first_run()
        self.commit(CI_FIX)
        run = self.start()
        self.assertEqual(run.reuse, ["accessibility", "seo"])
        entry = self.ledger_entry()["superseded"]
        data = (first.directory / "report.json").read_bytes()
        scope = {k: run.plan[k] for k in "repository base_ref base head run_id profile snapshot".split()}
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(self.repo))

        def refusal(now):
            return gate.live_checks("last", scope, "claude", entry, data, now)[0]["refusal"]

        stale = "previous result stale — "
        at = entry["finished_at"] + policy.REUSE_TTL_SECONDS
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertIsNone(refusal(at))
            self.assertEqual(refusal(at + 1), stale + "older than 24 hours")
            self.assertEqual(refusal(entry["finished_at"] - 1), stale + "finished in the future")
            # Pre-fix control: two failed lookups compared equal and reuse went ahead.
            with mock.patch.object(gate, "merge_base", return_value=None):
                self.assertEqual(refusal(at), "base merged into the branch")
            # Pre-fix control: a delta Git could not produce failed preflight outright.
            with mock.patch.object(gate, "delta", side_effect=ValueError("could not read frozen Git scope")):
                self.assertEqual(refusal(at), "uncertainty cannot be bounded: the delta could not be read")

    def test_09c_evidence_that_expires_during_the_run_is_not_inserted(self):
        # Finish reads the clock again: eligible at preflight, at the boundary still fine,
        # one second past it refused. A failed verification inserts nothing (test 17).
        self.failed_first_run()
        self.commit(CI_FIX)
        run = self.start()
        self.assertEqual(run.reuse, ["accessibility", "seo"])
        at = self.ledger_entry()["superseded"]["finished_at"] + policy.REUSE_TTL_SECONDS
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(self.repo))
        with mock.patch.dict(os.environ, self.env, clear=True):
            with mock.patch.object(gate.time, "time", return_value=at):
                items = gate.verify_reuse(run.directory, run.plan)
            self.assertEqual(sorted(item["review"]["reviewer"] for item in items), ["accessibility", "seo"])
            with mock.patch.object(gate.time, "time", return_value=at + 1), \
                    self.assertRaisesRegex(ValueError, "previous result stale — older than 24 hours"):
                gate.verify_reuse(run.directory, run.plan)

    def test_11_changed_profile_is_a_full_rerun(self):
        self.failed_first_run()
        self.assert_full(self.start(profile="full"), "profile changed")

    def test_12_reuse_is_one_hop(self):
        self.failed_first_run()
        self.commit(CI_FIX)
        second = self.start()
        self.assertEqual(second.reuse, ["accessibility", "seo"])
        self.finish(second, "FAIL", evidence(second.plan, fail=("targeted",)))
        third = self.start()
        for name in ("accessibility", "seo"):
            self.assertEqual(third.decisions[name]["reason"], "previous result was reused; reuse is one hop")
        self.assertEqual(third.launch, ["accessibility", "seo", "targeted"])

    def test_13_workspace_drift(self):
        first = self.start()
        app = self.repo / "src/app.ts"
        original = app.read_bytes()
        app.write_text("written during the run\n")
        self.assertEqual(self.finish(first, "ERROR")["workspace"], "changed")
        ledger = self.ledger.read_bytes()
        self.assert_full(self.start(), "uncommitted changes")
        app.write_bytes(original)
        self.rewind(self.head, ledger)
        third = self.start()
        self.assert_full(third, "previous workspace changed")
        self.finish(third, "FAIL", evidence(third.plan, fail=("targeted",)))
        fourth = self.start()
        self.assertEqual(len(fourth.reuse), 10)
        (self.repo / "README.md").write_text("written during the run\n")
        report = self.finish(fourth, "ERROR")
        self.assertEqual(report["workspace"], "changed")
        self.assertIn("reuse verification failed — uncommitted changes", report["reasons"])
        self.assertFalse(self.marker.exists())

    def test_14_forged_or_stale_report_cannot_authorize_a_push(self):
        first, _ = self.failed_first_run()
        stale = self.start(flags=("--fresh",))
        self.finish(stale, "FAIL", evidence(stale.plan, fail=("targeted",)))
        fix = self.commit(CI_FIX)
        report = json.loads((first.directory / "report.json").read_text())
        for row in report["reviewers"]:
            row["complete_pass"] = True
        forged = self.root / "forged.json"
        forged.write_bytes(gate.encoded(report))
        for source in (forged, first.directory / "report.json"):
            with self.subTest(source=source.name):
                run = self.start(flags=("--previous", str(source)))
                self.assert_full(run, "previous report untrusted — digest differs from the branch ledger")
                # A client that trusted the report launches only nine reviewers.
                result = fixtures.all_pass(run.plan)
                for name in ("accessibility", "seo"):
                    result["reviews"].remove(fixtures.review(result, name))
                    del result["receipts"][name]
                report_after = self.finish(run, "INCOMPLETE", result)
                self.assertIn("accessibility — missing reviewer evidence", report_after["reasons"])
                # Pre-fix control: the report counted the plan's eleven, not the nine that ran.
                self.assertIn("Launched 9 of 11 required reviewers; reused 0.",
                              (run.directory / "report.txt").read_text(encoding="utf-8"))
                self.assertFalse(self.marker.exists())
                self.push(fix, allowed=False)

    def test_15_interrupted_run_is_a_full_rerun(self):
        first = self.start()
        self.assert_full(first, "no earlier gate run on this branch")
        self.finish(first, "PASS")
        self.start()
        self.assertEqual(self.ledger_entry()["state"], "started")
        self.assert_full(self.start(), "the last gate run on this branch did not finish")
        # Only a finished entry is kept, so interrupted runs never nest one inside another.
        self.assertIsNone(self.ledger_entry()["superseded"])

    def test_13b_a_run_in_a_dirty_checkout_never_backs_reuse(self):
        # Pre-fix control: an edit present at the snapshot and unchanged at finish read as a
        # clean workspace, so once it was discarded the next run reused the passes.
        app = self.repo / "src/app.ts"
        committed = app.read_text()
        app.write_text("export const app = 3;\n")
        self.finish(self.start(), "PASS")
        self.assertEqual(self.ledger_entry()["state"], "started")
        app.write_text(committed)
        self.assert_full(self.start(), "the last gate run on this branch did not finish")

    def test_13c_a_change_git_status_hides_still_counts(self):
        # Pre-fix control: an assume-unchanged edit is invisible to git status, so preflight
        # reused every pass and a run in that checkout backed reuse as if it were clean.
        self.finish(self.start(), "PASS")
        self.git("update-index", "--assume-unchanged", "src/app.ts")
        (self.repo / "src/app.ts").write_text("export const app = 3;\n")
        self.assert_full(self.start(), "uncommitted changes")
        self.finish(self.start(flags=("--fresh",)), "PASS")
        self.assertEqual(self.ledger_entry()["state"], "started")

    def test_16_client_evidence_for_reused_reviewer_is_malformed(self):
        self.failed_first_run()
        self.commit(CI_FIX)
        ledger = self.ledger.read_bytes()
        second = self.start()
        result = fixtures.all_pass(second.plan)
        result["reviews"].append(dict(reviewer="seo", agent_id="agent-client-seo", state="returned",
                                      reason="", output=fixtures.returned_output(second.plan, "seo")))
        result["receipts"]["seo"] = dict(agent_id="agent-client-seo", model=None, effort=None)
        report = self.finish(second, "INCOMPLETE", result)
        self.assertIn("client evidence for reused reviewer seo", report["reasons"])
        self.assertIn("launch receipt for a reused reviewer", report["reasons"])
        self.assertIsNone(report["evidence"])
        # Pre-fix control: the engine still inserted reused results beside the client's reply.
        self.assertFalse(any("reused" in row for row in report["reviewers"]))
        self.rewind(second.head, ledger)
        third = self.start()
        # Pre-fix control: the client's key voided the whole envelope, so a launched
        # reviewer's High finding vanished and the run read INCOMPLETE instead of FAIL.
        result = evidence(third.plan, fail=("targeted",))
        report = self.finish(third, "FAIL", dict(result, reused=[]))
        self.assertIn("client-supplied reused evidence", report["reasons"])
        targeted = next(row for row in report["reviewers"] if row["reviewer"] == "targeted")
        self.assertEqual([f["severity"] for f in targeted["findings"]], ["High"])
        self.assertFalse(any("reused" in row for row in report["reviewers"]))
        self.assertIsNone(report["evidence"])
        self.assertFalse(self.marker.exists())

    def test_16c_client_evidence_for_a_reused_reviewer_never_becomes_reusable(self):
        # Pre-fix control: with no reused result inserted, the client's own seo reply was a
        # complete pass, entered `reusable`, and the next run reused it.
        self.failed_first_run()
        fix = self.commit(CI_FIX)
        ledger = self.ledger.read_bytes()

        def client_key(run, result):
            return dict(result, reused=[])

        def copy_changed(run, result):
            (run.directory / "previous.json").write_bytes(b"{}")
            return result

        for tamper in (client_key, copy_changed):
            with self.subTest(tamper=tamper.__name__):
                self.rewind(fix, ledger)
                run = self.start()
                self.assertEqual(run.reuse, ["accessibility", "seo"])
                result = fixtures.all_pass(run.plan)
                result["reviews"].append(dict(reviewer="seo", agent_id="agent-client-seo", state="returned",
                                              reason="", output=fixtures.returned_output(run.plan, "seo")))
                result["receipts"]["seo"] = dict(agent_id="agent-client-seo", model=None, effort=None)
                report = self.finish(run, "INCOMPLETE", tamper(run, result))
                seo = next(row for row in report["reviewers"] if row["reviewer"] == "seo")
                self.assertEqual((seo["agent_id"], seo["verdict"]), ("agent-client-seo", "PASS"))
                self.assertFalse(seo["complete_pass"])
                self.assertNotIn("seo", [entry["reviewer"] for entry in report["reusable"]])
                again = self.start()
                self.assertIn("seo", again.launch)
                self.assertEqual(again.decisions["seo"]["action"], "run")

    def test_16d_a_malformed_reviewer_name_is_diagnosed_not_fatal(self):
        # Pre-fix control: a list as a reviewer name raised TypeError while the engine checked
        # for reused names, so finish wrote no report and the targeted finding was lost.
        self.failed_first_run()
        self.commit(CI_FIX)
        run = self.start()
        result = evidence(run.plan, fail=("targeted",))
        result["reviews"].append(dict(reviewer=["seo"], agent_id="agent-x", state="returned", reason="",
                                      output="x"))
        report = self.finish(run, "FAIL", result)
        self.assertIn("malformed reviewer evidence", report["reasons"])
        targeted = next(row for row in report["reviewers"] if row["reviewer"] == "targeted")
        self.assertEqual([f["severity"] for f in targeted["findings"]], ["High"])

    def test_17_tampering_during_the_run_fails_verification(self):
        self.failed_first_run()
        fix = self.commit(CI_FIX)
        ledger = self.ledger.read_bytes()

        def previous_copy(run):
            (run.directory / "previous.json").write_bytes(b"{}")

        def ledger_entry(run):
            entry = self.ledger_entry()
            entry["superseded"]["finished_at"] -= 1
            self.ledger.write_bytes(gate.encoded(entry))

        def report_path(run):
            # Pre-fix control: no reuse input carries this field, so the run passed.
            entry = self.ledger_entry()
            entry["superseded"]["report_path"] = (self.root / "elsewhere.json").as_posix()
            self.ledger.write_bytes(gate.encoded(entry))

        def base_moved(run):
            self.git("update-ref", "refs/heads/main", self.git("rev-parse", "feature~1"))

        def another_preflight(run):
            # Another run preflighted on this commit, from any branch, while this one ran.
            (self.preflights / run.head).write_text("f" * 40 + "\n")

        for tamper, why in ((previous_copy, "the previous report copy changed"),
                            (another_preflight, "previous run superseded"),
                            (ledger_entry, "the branch ledger no longer holds this run's started entry"),
                            (report_path, "the branch ledger no longer holds this run's started entry"),
                            (base_moved, "base moved since preflight")):
            with self.subTest(tamper=tamper.__name__):
                self.rewind(fix, ledger)
                self.git("update-ref", "refs/heads/main", self.base)
                run = self.start()
                self.assertEqual(run.reuse, ["accessibility", "seo"])
                tamper(run)
                report = self.finish(run, "INCOMPLETE")
                self.assertIn("reuse verification failed — " + why, report["reasons"])
                self.assertIn("seo — missing reviewer evidence", report["reasons"])
                self.assertNotIn("reused", report["evidence"])
                self.assertFalse(self.marker.exists())

    def test_17b_a_run_that_lost_its_ledger_entry_leaves_the_branch_unfinished(self):
        # Pre-fix control: an earlier run's finish landed between this run's preflight and
        # finish, so this run's FAIL went unrecorded and the next run reused the old PASS.
        self.finish(self.start(), "PASS")
        older = self.ledger.read_bytes()
        later = self.start(flags=("--fresh",))
        self.ledger.write_bytes(older)
        self.finish(later, "FAIL", evidence(later.plan, fail=("targeted",)))
        self.assertEqual(self.ledger_entry()["state"], "started")
        self.assert_full(self.start(), "the last gate run on this branch did not finish")

    def test_17c_a_newer_run_starting_inside_the_ledger_save_leaves_the_branch_unfinished(self):
        # Pre-fix control: a newer run on this commit recorded its run id just before this
        # run saved its finished entry, so that entry stood and the next run reused passes a
        # newer run had superseded. Wrong-fix control too: a run-file check made before the
        # save cannot see this ordering.
        wrapper = self.root / "interleave.py"
        wrapper.write_text(INTERLEAVE)
        revoke = [WRITER, "--revoke", self.head]
        if os.name == "nt":
            revoke = [self.env["FORGEWARD_GIT_BASH"], "--noprofile", "--norc", Path(WRITER).as_posix()] + revoke[1:]
        run = self.start()
        self.env["FORGEWARD_TEST_INTERLEAVE"] = json.dumps(revoke)
        try:
            self.finish(run, "PASS", gate_cmd=[sys.executable, "-I", "-B", "-S", str(wrapper),
                                               str(SCRIPTS / "forgeward-gate.py")])
        finally:
            del self.env["FORGEWARD_TEST_INTERLEAVE"]
        self.assertEqual(self.ledger_entry()["state"], "started")
        self.assert_full(self.start(), "the last gate run on this branch did not finish")

    def test_17d_a_run_finished_on_another_branch_leaves_that_branch_ledger_alone(self):
        # Pre-fix control: finish resolved the branch checked out at finish, so it replaced
        # that branch's finished entry with this run's unfinished one.
        self.git("checkout", "-qb", "other")
        self.finish(self.start(), "PASS")
        other = self.repo / ".git/forgeward-gate-ledger/other.json"
        kept = other.read_bytes()
        self.git("checkout", "-q", "feature")
        run = self.start()
        self.git("checkout", "-q", "other")
        self.call(GATE + ["finish", str(run.directory), run.head, policy.digest(run.plan)],
                  json.dumps(fixtures.all_pass(run.plan)).encode(), rc=None)
        self.assertEqual(other.read_bytes(), kept)
        self.assertEqual((self.ledger_entry()["state"], self.ledger_entry()["run_id"]),
                         ("finished", run.plan["run_id"]))

    def test_17e_a_run_directory_without_its_ledger_copy_never_writes_a_ledger(self):
        # Pre-fix control: finish resolved whatever branch its working directory was on, so a
        # run directory without the preflight copy (a unit test's /example-run) rewrote it.
        self.finish(self.start(), "PASS")
        run = self.start(flags=("--fresh",))
        held = self.ledger.read_bytes()
        self.assertIsNotNone(self.ledger_entry()["superseded"])
        (run.directory / "ledger.json").unlink()
        self.finish(run, "PASS")
        self.assertEqual(self.ledger.read_bytes(), held)

    def test_18_fresh_and_its_exclusivity(self):
        self.finish(self.start(), "PASS")
        self.assert_full(self.start(flags=("--fresh",)), "fresh run requested")
        err = self.start(flags=("--fresh", "--previous", "last"), rc=2)
        self.assertIn("not allowed with argument", err)
        err = self.start(flags=("--previous", "relative/report.json"), rc=2)
        self.assertIn("absolute report path", err)

    def test_19_engine_or_model_change_is_a_full_rerun(self):
        plugin = self.root / "plugin"
        shutil.copytree(str(SCRIPTS), str(plugin / "scripts"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for folder in ("rules", "agents"):
            shutil.copytree(str(ROOT / folder), str(plugin / folder))
        for name in ("skills/gate/SKILL.md", "docs/gate-evidence.md"):
            (plugin / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(ROOT / name), str(plugin / name))
        copied = [sys.executable, "-I", "-B", "-S", str(plugin / "scripts/forgeward-gate.py")]
        first = self.start(gate_cmd=copied)
        self.finish(first, "FAIL", evidence(first.plan, fail=("targeted",)), gate_cmd=copied)
        ledger = self.ledger.read_bytes()
        self.assertEqual(self.start(gate_cmd=copied).reuse, [n for n in ACCEPTANCE if n != "targeted"])
        with (plugin / "docs/gate-evidence.md").open("a") as out:
            out.write("\n")
        self.rewind(self.head, ledger)
        self.assert_full(self.start(gate_cmd=copied), "engine changed")
        # An absent listed file changes the digest and never fails preflight.
        (plugin / "docs/gate-evidence.md").unlink()
        self.rewind(self.head, ledger)
        self.assert_full(self.start(gate_cmd=copied), "engine changed")
        codex = self.request("codex", "gpt-6.2-sol")
        first = self.start(codex, flags=("--fresh",))
        self.finish(first, "FAIL", evidence(first.plan, fail=("targeted",)))
        self.assert_full(self.start(self.request("codex", "gpt-6.3-sol")), "launch settings changed")

    def test_20_detached_head_preflights_without_a_ledger(self):
        self.finish(self.start(), "PASS")
        ledger = self.ledger.read_bytes()
        self.git("checkout", "-q", "--detach")
        run = self.start()
        self.assert_full(run, "no branch ledger — detached HEAD")
        self.assertTrue((run.directory / "plan.json").is_file())
        self.assertNotIn("reuse", self.start(flags=()).plan)
        self.assertEqual(self.ledger.read_bytes(), ledger)
        self.assertEqual(sorted(p.name for p in self.ledger.parent.iterdir()), ["feature.json"])

    def test_21_superseded_previous_run_is_a_full_rerun(self):
        first, _ = self.failed_first_run()
        self.commit(CI_FIX)
        # Wrong-fix control: dropping check 7 would pass test 26 and fail here.
        # The revoke stands in for a later gate run started on that head from another branch.
        self.call([WRITER, "--revoke", first.head])
        self.assert_full(self.start(), "previous run superseded")

    def test_21b_a_later_run_on_the_same_commit_from_another_branch_supersedes_reuse(self):
        # Pre-fix control: the run file is checked only for a moved head, so a sibling
        # branch's FAIL on this commit left this branch's earlier passes reusable and the
        # rerun launched nobody.
        self.finish(self.start(), "PASS")
        self.git("checkout", "-qb", "sibling")
        sibling = self.start()
        self.finish(sibling, "FAIL", evidence(sibling.plan, fail=("seo",)))
        self.git("checkout", "-q", "feature")
        self.assert_full(self.start(), "previous run superseded")

    def test_21c_an_earlier_run_on_the_new_commit_from_another_branch_supersedes_reuse(self):
        # Pre-fix control: only the previous head was checked, so a sibling branch's FAIL on
        # the commit this branch moved to left the older passes reusable.
        self.finish(self.start(), "PASS")
        fix = self.commit(CI_FIX)
        self.git("checkout", "-qb", "sibling", fix)
        sibling = self.start()
        self.finish(sibling, "FAIL", evidence(sibling.plan, fail=("seo",)))
        self.git("checkout", "-q", "feature")
        self.assert_full(self.start(), "previous run superseded")

    def test_22_symlink_submodule_and_served_rename_are_full_reruns(self):
        self.finish(self.start(), "PASS")
        ledger = self.ledger.read_bytes()

        def link():
            os.symlink("README.md", str(self.repo / "link"))
            self.git("add", "link")

        def submodule():
            # An unpopulated submodule: its directory exists and is empty, so the tree stays clean.
            (self.repo / "vendor/lib").mkdir(parents=True, exist_ok=True)
            self.git("update-index", "--add", "--cacheinfo", "160000,{},vendor/lib".format(self.base))

        def rename():
            (self.repo / "public").mkdir(exist_ok=True)
            self.git("mv", "tests/test_unit.py", "public/test_unit.py")

        for path, change in (("link", link), ("vendor/lib", submodule), ("public/test_unit.py", rename)):
            with self.subTest(path=path):
                self.rewind(self.head, ledger)
                change()
                self.git("commit", "-qm", "case")
                self.assert_full(self.start(), "uncertainty cannot be bounded: " + path)

    def test_24_verify_accepts_a_report_with_reused_rows(self):
        first = self.start()
        result = fixtures.all_pass(first.plan)
        del result["receipts"]["privacy"]
        result["reviews"].remove(fixtures.review(result, "privacy"))
        self.finish(first, "INCOMPLETE", result)
        second = self.start()
        report = self.finish(second, "PASS")
        self.assertEqual(sum("reused" in row for row in report["reviewers"]), 10)
        raw = (second.directory / "report.json").read_bytes()
        text, _ = self.call(GATE + ["verify", report["plan_id"], hashlib.sha256(raw).hexdigest()], raw)
        self.assertIn("Recomputed evidence decision — PASS", text)

    def test_24b_independent_evidence_cannot_carry_reused_results(self):
        # Pre-fix control: without the guard, assess passes a bundle that copies the
        # earlier run's reused results, so "independent" evidence holds local verdicts.
        first = self.start()
        result = fixtures.all_pass(first.plan)
        del result["receipts"]["privacy"]
        result["reviews"].remove(fixtures.review(result, "privacy"))
        self.finish(first, "INCOMPLETE", result)
        second = self.start()
        report = self.finish(second, "PASS")
        self.assertIn("reused", report["evidence"])
        bundle = gate.encoded({k: report[k] for k in ("schema", "plan", "plan_id", "evidence", "workspace")})
        _, err = self.call(GATE + ["assess", report["plan_id"], hashlib.sha256(bundle).hexdigest()],
                           bundle, rc=2)
        self.assertIn("independent evidence cannot carry reused results", err)

    def test_25_h1_no_flag_plans_and_reports_match_the_0_42_1_engine(self):
        old = self.root / "engine-0.42.1"
        present = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", H1_COMMIT + "^{commit}"],
                                 env=self.env, stderr=subprocess.DEVNULL).returncode == 0
        self.assertTrue(present, "H1 compares with the 0.42.1 engine at {}, which this clone lacks: "
                        "run git fetch --unshallow".format(H1_COMMIT))
        listing = subprocess.check_output(
            ["git", "-C", str(ROOT), "ls-tree", "-r", H1_COMMIT, "--", "scripts"],
            env=self.env).decode().splitlines()
        self.assertGreater(len(listing), 10)
        for line in listing:
            meta, name = line.split("\t", 1)
            path = old / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(subprocess.check_output(
                ["git", "-C", str(ROOT), "show", H1_COMMIT + ":" + name], env=self.env))
            path.chmod(0o755 if meta.startswith("100755") else 0o644)
        # Both engines read today's rubric files, as in gate-auto-test.py's AutoByteIdentity.
        # A plan records each rubric's sha256, so an old engine reading its own commit's
        # rubrics would fail on every rubric edit, whatever the engines do.
        rubrics = sorted((ROOT / "agents").glob("*-reviewer.md"))
        self.assertGreater(len(rubrics), 10)
        (old / "agents").mkdir(parents=True, exist_ok=True)
        for source in rubrics:
            (old / "agents" / source.name).write_bytes(source.read_bytes())
        legacy = [sys.executable, "-I", "-B", "-S", str(old / "scripts/forgeward-gate.py")]
        # Compared where the policy agrees: 0.45.0 changed a standard plan that requires
        # supply-chain on purpose, and gate-auto-test.py's AutoByteIdentity pins that change.
        request = self.request(skip={"data-migration": "absent", "supply-chain": "absent"})
        for label, fail, expected in (("pass", (), "PASS"), ("fail", ("targeted",), "FAIL")):
            with self.subTest(case=label):
                out, _ = self.call([WRITER, "--revoke", self.head])
                run = out.strip().split("RUN_ID=")[-1]
                baseline = self.call([GUARD, "snapshot", self.head])[0].encode()
                pairs = []
                for command in (legacy, GATE):
                    directory = Path(tempfile.mkdtemp(prefix="run.", dir=str(self.runs)))
                    (directory / "snapshot").write_bytes(baseline)
                    self.call(command + ["preflight", str(directory), "main", self.base, self.head, run,
                                         "standard"], json.dumps(request).encode())
                    pairs.append(directory)
                plans = [(d / "plan.json").read_bytes() for d in pairs]
                self.assertEqual(plans[0], plans[1])
                plan = json.loads(plans[0])
                self.assertNotIn("supply-chain", plan["required"])
                self.assertGreater(len(plan["required"]), 3)
                raw = json.dumps(evidence(plan, fail=fail)).encode()
                run_file = self.repo / ".git/forgeward-gate-runs" / self.head
                held = run_file.read_bytes()
                for command, directory in zip((legacy, GATE), pairs):
                    # Both engines finish against the same checkout state the snapshot recorded.
                    run_file.write_bytes(held)
                    if self.marker.exists():
                        self.marker.unlink()
                    self.call(command + ["finish", str(directory), self.head, policy.digest(plan)], raw,
                              int(expected != "PASS"))
                reports = [(d / "report.json").read_bytes() for d in pairs]
                self.assertEqual(json.loads(reports[0])["decision"], expected)
                self.assertEqual(reports[0], reports[1])
                verdict = "Recomputed evidence decision — " + expected
                self.assertIn(verdict, self.call(GATE + ["verify", policy.digest(plan),
                                                         hashlib.sha256(reports[0]).hexdigest()],
                                                 reports[0], int(expected != "PASS"))[0])

    def test_25b_ledger_problems_stay_out_of_a_no_flag_report(self):
        # Pre-fix control: a replaced started entry added a reason, so a run with no
        # reuse flag wrote different report bytes from the 0.42.1 engine.
        run = self.start(flags=())
        self.ledger.write_bytes(gate.encoded(dict(self.ledger_entry(), plan_id="0" * 64)))
        raw = json.dumps(evidence(run.plan, fail=("targeted",))).encode()
        _, err = self.call(GATE + ["finish", str(run.directory), run.head, policy.digest(run.plan)], raw, 1)
        report = json.loads((run.directory / "report.json").read_text())
        self.assertEqual(report["decision"], "FAIL")
        self.assertFalse([r for r in report["reasons"] if "ledger" in r], report["reasons"])
        self.assertIn("Branch ledger not updated — the branch ledger no longer holds", err)
        # Pre-fix control: on a PASS the same problem went to stdout, after REPORT_SHA256=.
        run = self.start(flags=())
        self.ledger.write_bytes(gate.encoded(dict(self.ledger_entry(), plan_id="0" * 64)))
        out, err = self.call(GATE + ["finish", str(run.directory), run.head, policy.digest(run.plan)],
                             json.dumps(fixtures.all_pass(run.plan)).encode(), 0)
        self.assertTrue(out.rstrip("\n").splitlines()[-1].startswith("REPORT_SHA256="), out[-200:])
        self.assertIn("Branch ledger not updated — the branch ledger no longer holds", err)

    def test_26_failed_run_records_closing_run_id_and_is_not_superseded(self):
        first, _ = self.failed_first_run()
        entry = self.ledger_entry()
        run_file = self.repo / ".git/forgeward-gate-runs" / first.head
        holder = run_file.read_bytes().split(b"\n", 1)[0].decode()
        # Pre-fix control: fails against a check 7 that accepts only the previous run_id, because
        # the terminal revoke replaced it. The ledger records the replacement as closing_run_id.
        self.assertNotEqual(holder, first.plan["run_id"])
        self.assertEqual(entry["closing_run_id"], holder)
        self.commit(CI_FIX)
        second = self.start()
        self.assertIsNone(second.refusal)
        self.assertEqual(second.reuse, ["accessibility", "seo"])

    def test_27_unusable_ledger_entry_is_a_full_rerun(self):
        self.finish(self.start(), "PASS")
        entry = self.ledger_entry()
        for label, raw in (("unparseable", b"{"), ("wrong schema", gate.encoded(dict(entry, schema=2))),
                           ("wrong fields", gate.encoded(dict(entry, extra=1))),
                           ("another branch", gate.encoded(dict(entry, branch="other"))),
                           # Pre-fix control: a time no clock can show crashed the preflight table.
                           ("time out of range", gate.encoded(dict(entry, finished_at=2 ** 40)))):
            with self.subTest(case=label):
                self.ledger.write_bytes(raw)
                self.assert_full(self.start(), "previous report untrusted — branch ledger entry invalid")
        # Pre-fix control: a NUL in the recorded path raised ValueError out of preflight.
        self.ledger.write_bytes(gate.encoded(dict(entry, report_path="/tmp/report\u0000.json")))
        self.assert_full(self.start(), "previous report untrusted — report unreadable")

    def test_28_last_skips_a_report_from_another_runtime_or_repository(self):
        limit = {"targeted.gate": dict(state="unavailable", reason="restricted here")}
        first = self.start(dict(self.request(), capabilities=limit))
        self.finish(first, "UNAVAILABLE")
        ledger = self.ledger.read_bytes()
        # Wrong-fix control: a run that reached review still passes on its genuine denial.
        same = self.start()
        self.assertEqual(same.plan["capabilities"]["targeted.gate"]["state"], "unavailable")
        self.ledger.write_bytes(ledger)
        codex = self.start(self.request("codex", "gpt-6.2-sol"))
        self.assert_full(codex, "previous report is from another runtime")
        self.assertEqual(codex.plan["capabilities"]["targeted.gate"]["state"], "unknown")
        self.git("checkout", "-q", "-b", "elsewhere")
        other = self.root / "other"
        self.git("worktree", "add", "-q", str(other), "feature")
        self.ledger.write_bytes(ledger)
        moved = self.start(cwd=other)
        self.assert_full(moved, "previous report is from another repository")
        self.assertEqual(moved.plan["capabilities"]["targeted.gate"]["state"], "unknown")

    def test_28b_withheld_evidence_passes_on_no_denials(self):
        # Pre-fix control: a malformed reply withheld the evidence and with it the outcome,
        # so a cancelled run's denial was carried as if the run had reached review.
        limit = {"targeted.gate": dict(state="unavailable", reason="restricted here")}
        first = self.start(dict(self.request(), capabilities=limit))
        result = evidence(first.plan, malformed=("testing",))
        result.update(outcome="cancelled", reason="operator stop")
        report = self.finish(first, "CANCELLED", result)
        self.assertIsNone(report["evidence"])
        self.assertEqual(self.start().plan["capabilities"]["targeted.gate"]["state"], "unknown")

    def test_28c_an_oversized_carried_denial_never_breaks_the_next_preflight(self):
        # Pre-fix control: the "Previous run — " prefix pushed a denial at the size limit
        # over it, so every later preflight under the default last failed.
        first = self.start()
        result = fixtures.all_pass(first.plan)
        item = fixtures.review(result, "testing")
        item.update(state="unavailable", reason="d" * (policy.MAX_TEXT_BYTES - 64),
                    output=fixtures.returned_output(first.plan, "testing", verdict=None, completed=[]) + "\n\n")
        self.finish(first, "UNAVAILABLE", result)
        self.assertEqual(self.start().plan["capabilities"]["testing"]["state"], "unknown")

    def test_29_explicit_path_from_another_runtime_still_raises(self):
        first = self.start()
        self.finish(first, "PASS")
        err = self.start(self.request("codex", "gpt-6.2-sol"),
                         flags=("--previous", str(first.directory / "report.json")), rc=2)
        self.assertIn("unrelated previous report", err)


class Policy(unittest.TestCase):
    def plans(self, rubrics=None, targeted=None, retargeted=None):
        scope = dict(repository="/example", base_ref="main", base="a" * 40, head="b" * 40,
                     run_id="c" * 40, profile="standard", snapshot="d" * 64)
        request = fixtures.make_plan("claude", "sonnet")["request"]
        first = policy.make_plan(scope, dict(request, targeted=targeted or request["targeted"]),
                                 fixtures.RUBRICS)
        request = dict(request, targeted=retargeted or targeted or request["targeted"])
        report = policy.evaluate(first, fixtures.all_pass(first), workspace="clean")
        entry = dict(report_sha256="f" * 64, plan_id=policy.digest(first), run_id="c" * 40,
                     head="b" * 40, engine="e" * 64, finished_at=1)
        inputs = dict(mode="last", refusal=None, engine="e" * 64, previous=gate.summary(report, entry),
                      delta=[])
        second = policy.make_plan(dict(scope, run_id="9" * 40), request,
                                  fixtures.RUBRICS if rubrics is None else rubrics, inputs)
        return first, report, second

    def test_10_changed_rubric_reruns_only_that_reviewer(self):
        _, _, second = self.plans(dict(fixtures.RUBRICS, testing="f" * 64))
        decisions = second["reuse"]["decisions"]
        self.assertEqual(decisions["testing"], dict(action="run", reason="rubric changed"))
        self.assertEqual({n for n, d in decisions.items() if d["action"] == "run"}, {"testing"})
        self.assertEqual(policy.validate_plan(second, second["rubrics"]), second)

    def test_10b_reordered_targeted_classes_still_reuse(self):
        # Pre-fix control: the same classes in another order read as changed coverage.
        first, _, second = self.plans(targeted=["money", "gate"], retargeted=["gate", "money"])
        self.assertEqual(first["required"]["targeted"], ["targeted.money", "targeted.gate"])
        self.assertEqual(second["required"]["targeted"], ["targeted.gate", "targeted.money"])
        self.assertEqual(second["reuse"]["decisions"]["targeted"]["action"], "reuse")
        # Wrong-fix control: a genuinely different set still reruns.
        _, _, wider = self.plans(targeted=["gate"], retargeted=["gate", "money"])
        self.assertEqual(wider["reuse"]["decisions"]["targeted"],
                         dict(action="run", reason="coverage changed"))

    def test_10c_launch_count_counts_each_launched_reviewer_once(self):
        # Pre-fix control: rows alone counted a receipt with no reply as 0 and a
        # duplicate reply as 2, so the "actual" count disagreed with what ran.
        _, report, second = self.plans(dict(fixtures.RUBRICS, testing="f" * 64))
        prior = second["reuse"]["inputs"]["previous"]
        origin = dict(report_sha256=prior["report_sha256"], plan_id=prior["plan_id"], run_id=prior["run_id"],
                      head=prior["head"], reviewed_at=prior["finished_at"])
        old = report["evidence"]
        reused = [dict(origin=origin, receipt=old["receipts"][n],
                       review=next(r for r in old["reviews"] if r["reviewer"] == n))
                  for n in sorted(policy.reused_names(second))]
        total, again = len(second["required"]), len(reused)
        launched = fixtures.all_pass(second)
        self.assertEqual(sorted(launched["receipts"]), ["testing"])
        silent = dict(launched, reviews=[], reused=reused)
        twice = dict(launched, reviews=launched["reviews"] * 2, reused=reused)
        # A duplicate reply withholds the evidence, and with it the receipts: a lower bound.
        for label, envelope, bound in (("no reply", silent, ""), ("two replies", twice, "at least ")):
            with self.subTest(case=label):
                text = gate.display.render(policy.evaluate(second, envelope, workspace="clean"))
                self.assertIn("Launched {}1 of {} required reviewers; reused {}.".format(bound, total, again),
                              text)

    def test_10d_launch_count_is_a_lower_bound_once_evidence_is_withheld(self):
        # Pre-fix control: a malformed reply withheld the evidence, so the silent reviewer's
        # receipt went uncounted and the count read as exact.
        _, report, second = self.plans(dict(fixtures.RUBRICS, testing="f" * 64, maintainability="1" * 64))
        prior = second["reuse"]["inputs"]["previous"]
        origin = dict(report_sha256=prior["report_sha256"], plan_id=prior["plan_id"], run_id=prior["run_id"],
                      head=prior["head"], reviewed_at=prior["finished_at"])
        old = report["evidence"]
        reused = [dict(origin=origin, receipt=old["receipts"][n],
                       review=next(r for r in old["reviews"] if r["reviewer"] == n))
                  for n in sorted(policy.reused_names(second))]
        launched = fixtures.all_pass(second)
        self.assertEqual(sorted(launched["receipts"]), ["maintainability", "testing"])
        reply = fixtures.review(launched, "maintainability")
        reply["output"] = fixtures.returned_output(second, "maintainability", verdict=None)
        envelope = dict(launched, reviews=[reply], reused=reused)
        result = policy.evaluate(second, envelope, workspace="clean")
        self.assertIsNone(result["evidence"])
        text = gate.display.render(result)
        self.assertIn("Launched at least 1 of {} required reviewers; reused {}.".format(
            len(second["required"]), len(reused)), text)

    def test_16c_previous_finished_at_is_bounded_like_the_ledger(self):
        # Pre-fix control: offline validation took any nonnegative time, which the ledger
        # refuses and the report could not render.
        _, _, second = self.plans()
        for value, valid in ((2 ** 32 - 1, True), (2 ** 32, False)):
            with self.subTest(value=value):
                plan = json.loads(json.dumps(second))
                plan["reuse"]["inputs"]["previous"]["finished_at"] = value
                if valid:
                    policy.validate_plan(plan, plan["rubrics"])
                else:
                    with self.assertRaisesRegex(ValueError, "invalid previous finish time"):
                        policy.validate_plan(plan, plan["rubrics"])

    def test_16b_reused_evidence_is_accounted_against_its_own_plan(self):
        first, report, second = self.plans()
        prior = second["reuse"]["inputs"]["previous"]
        origin = dict(report_sha256=prior["report_sha256"], plan_id=prior["plan_id"], run_id=prior["run_id"],
                      head=prior["head"], reviewed_at=prior["finished_at"])
        old = report["evidence"]

        def item(name, **changes):
            review = next(r for r in old["reviews"] if r["reviewer"] == name)
            return dict(origin=dict(origin, **changes), receipt=old["receipts"][name], review=review)

        def envelope(items):
            return dict(fixtures.all_pass(second), reused=items)

        names = sorted(second["required"])
        passed = policy.evaluate(second, envelope([item(n) for n in names]), workspace="clean")
        self.assertEqual(passed["decision"], "PASS", passed["reasons"])
        self.assertTrue(all(row["reused"] == origin for row in passed["reviewers"]))
        for label, items, reason in (
            ("wrong origin", [item(n, plan_id="0" * 64) for n in names], "reused origin differs from the plan"),
            ("missing", [item(n) for n in names[1:]], names[0] + " — missing reviewer evidence"),
            ("duplicate", [item(n) for n in names] + [item(names[0])], "duplicate reviewer " + names[0]),
        ):
            with self.subTest(case=label):
                result = policy.evaluate(second, envelope(items), workspace="clean")
                self.assertNotEqual(result["decision"], "PASS")
                self.assertIn(reason, result["reasons"])
        # Without a reuse decision the engine-only key is a malformed envelope.
        plain = policy.evaluate(first, dict(fixtures.all_pass(first), reused=[]), workspace="clean")
        self.assertIn("invalid evidence fields", plain["reasons"])
        self.assertIsNone(plain["evidence"])

    def test_23_classifier_table(self):
        table = {
            "ci-workflow": (".github/workflows/ci.yml", ".github/workflows/deploy.yaml", ".gitlab-ci.yml",
                            ".circleci/config.yml"),
            "codeowners": ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS"),
            "test": ("test/workflow-test.sh", "tests/test_unit.py", "src/__tests__/app.test.ts",
                     "spec/models/user_spec.rb", "specs/a-spec.js", "tests/test-run.sh"),
            "root-doc": ("README.md", "readme", "CHANGELOG.md", "CONTRIBUTING.rst", "SECURITY.txt",
                         "HISTORY.markdown", "CODE_OF_CONDUCT.md", "SUPPORT.md", "TODOS.md", "DECISIONS.md"),
            "unknown": (".github/workflows/sub/x.yml", ".github/workflows/notes.txt", ".github/actions/x.yml",
                        "ci.yml", "src/CODEOWNERS", "codeowners", "docs/README.md", "README.html",
                        "README.en.md", "CLAUDE.md", "AGENTS.md", "GEMINI.md", "LICENSE", "LICENSE.md",
                        "NOTICE.txt", "COPYING", "src/foo.test.ts", "app/tests/test_x.py",
                        "tests/helpers.py", "tests/test_page.html", "tests/a.spec.md",
                        "public/tests/test_x.py", "docs/test/test_x.py", "Tests/test_x.py",
                        "tests/CLAUDE.md", "src/auth/session.ts", "db/schema.sql"),
        }
        self.assertEqual(set(table), set(policy.IMPACT))
        for kind, paths in table.items():
            self.assertTrue(paths, kind)
            for path in paths:
                with self.subTest(path=path):
                    self.assertEqual(policy.impact(path, "100644", "100644"), kind)
        for path in ("README.md", ".github/workflows/ci.yml", "tests/test_unit.py", "CODEOWNERS"):
            for modes in (("120000", "100644"), ("100644", "120000"), ("000000", "160000")):
                self.assertEqual(policy.impact(path, *modes), "unknown", (path, modes))
        everyone = set(policy.REVIEWERS)
        self.assertEqual(policy.CI_WORKFLOW, {"seo", "accessibility"})
        self.assertEqual(policy.TEST, {"seo", "accessibility"})
        # Testing reruns: a test can assert a root document's text.
        self.assertEqual(policy.ROOT_DOC, {"ai-output", "data-migration", "performance", "supply-chain"})
        self.assertEqual(everyone - policy.CODEOWNERS,
                         {"compliance", "security", "targeted", "maintainability", "privacy"})
        self.assertEqual(policy.UNKNOWN, set())
        self.assertEqual(policy.REUSE_TTL_SECONDS, 86400)


class HostReuse(Repo):
    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location("host", str(SCRIPTS / "forgeward-host.py"))
        self.host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.host)
        self.artifacts = self.root / "private"
        self.artifacts.mkdir()
        self.env["FORGEWARD_ARTIFACT_ROOT"] = str(self.artifacts)
        env = mock.patch.dict(os.environ, self.env, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.chdir, str(Path.cwd()))
        os.chdir(str(self.repo))
        self.events = []
        self.status = 0
        self.scope_status = 0
        self.dispatched = []
        self.drop = ()
        gate_module = self.host.gate
        for patch in (mock.patch.object(self.host.client, "call", side_effect=self.provider),
                      mock.patch.object(gate_module, "emit", side_effect=self.events.append)):
            patch.start()
            self.addCleanup(patch.stop)

    def provider(self, runtime, phase, payload):
        self.events.append(phase)
        if phase == "scope":
            return self.scope_status, self.host.gate.encoded(dict(
                code="yes", tests="no", skip={name: "fixture" for name in policy.CONDITIONAL},
                targeted=[], notes="No routes", capabilities={}, catalog=None))
        self.dispatched.append(sorted(payload["required"]))
        directory = Path([e for e in self.events if e.startswith("RUN_DIR=")][-1].split("=", 1)[1])
        plan = policy.parse((directory / "plan.json").read_bytes())
        result = fixtures.all_pass(plan)
        for name in self.drop:
            result["reviews"].remove(fixtures.review(result, name))
            del result["receipts"][name]
        return self.status, self.host.gate.encoded(result)

    def report(self):
        directory = Path([e for e in self.events if e.startswith("RUN_DIR=")][-1].split("=", 1)[1])
        return policy.parse((directory / "report.json").read_bytes())

    def test_30_host_launches_nobody_when_every_result_is_reused(self):
        self.status = 1
        self.assertEqual(self.host.run("claude", previous="last"), 1)
        first = self.report()
        self.assertEqual(first["decision"], "ERROR")
        self.assertTrue(all(row["complete_pass"] for row in first["reviewers"]))
        self.events.clear()
        self.status = 0
        self.assertEqual(self.host.run("claude", previous="last"), 0)
        report = self.report()
        self.assertEqual(report["decision"], "PASS", report["reasons"])
        self.assertNotIn("review", self.events)
        self.assertEqual(report["evidence"]["reviews"], [])
        self.assertEqual(report["evidence"]["receipts"], {})
        self.assertEqual(len(report["evidence"]["reused"]), len(report["plan"]["required"]))
        self.assertIn("LAUNCH=", self.events)
        self.assertTrue(self.marker.exists())

    def test_31_a_failed_scope_exchange_does_not_deny_later_launches(self):
        # Pre-fix control: under the default last, the next run carried the host's own
        # scope-failure launch denial as a known restriction and dispatched nobody again.
        self.scope_status = 1
        self.assertEqual(self.host.run("claude", previous="last"), 1)
        self.assertNotIn("review", self.events)
        self.events.clear()
        self.scope_status = 0
        status = self.host.run("claude", previous="last")
        report = self.report()
        self.assertEqual(report["plan"]["capabilities"]["launch"]["state"], "unknown")
        self.assertIn("review", self.events)
        self.assertEqual((status, report["decision"]), (0, "PASS"), report["reasons"])

    def test_32_host_dispatches_only_the_launch_line(self):
        # The reply is built from the plan, so only the recorded payload shows what was asked.
        self.drop = ("testing",)
        self.assertEqual(self.host.run("claude", previous="last"), 1)
        self.assertEqual(self.report()["decision"], "INCOMPLETE")
        first = self.dispatched[-1]
        self.assertIn("testing", first)
        self.events.clear()
        self.drop = ()
        self.assertEqual(self.host.run("claude", previous="last"), 0)
        self.assertEqual(self.dispatched[-1], ["testing"])
        report = self.report()
        self.assertEqual(report["decision"], "PASS", report["reasons"])
        self.assertEqual(sum("reused" in row for row in report["reviewers"]), len(first) - 1)


if __name__ == "__main__":
    unittest.main()
