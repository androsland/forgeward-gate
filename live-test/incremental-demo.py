"""Demonstrate an incremental gate rerun in a disposable repository.

Drives the real host-free engine flow: revoke, workspace snapshot, preflight, finish and
the pre-push hook. The reviewer replies are SYNTHETIC: no model is called, and the text
each "reviewer" returns is built here. Exits non-zero if any expectation fails.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(HERE))
import fixture

GATE = [sys.executable, "-I", "-B", "-S", str(SCRIPTS / "forgeward-gate.py")]
EXPECTED = ["accessibility", "ai-output", "api-contract", "compliance", "maintainability", "performance",
            "privacy", "seo", "supply-chain", "targeted", "testing"]
FAILURES = []


def check(condition, label):
    print("  [{}] {}".format("ok" if condition else "FAILED", label))
    if not condition:
        FAILURES.append(label)


class Demo:
    def __init__(self, parent):
        self.parent = parent
        self.repo = parent / "work"
        self.repo.mkdir()
        self.env = fixture.isolated_env()
        self.env.update(GIT_AUTHOR_NAME="Forgeward Demo", GIT_AUTHOR_EMAIL="demo@example.invalid",
                        GIT_COMMITTER_NAME="Forgeward Demo", GIT_COMMITTER_EMAIL="demo@example.invalid",
                        FORGEWARD_SECRET_SCAN="skip")

    def call(self, cmd, data=b""):
        if os.name == "nt" and cmd[0].endswith(".sh"):
            cmd = [self.env["FORGEWARD_GIT_BASH"], "--noprofile", "--norc", Path(cmd[0]).as_posix()] + cmd[1:]
        proc = subprocess.run(cmd, cwd=str(self.repo), env=self.env, input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")

    def git(self, *args):
        status, out, err = self.call(["git", "-c", "commit.gpgSign=false"] + list(args))
        if status:
            raise SystemExit("git {} failed: {}".format(args[0], err.strip()))
        return out.strip()

    def commit(self, files, message):
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def preflight(self, title, flags):
        head = self.git("rev-parse", "HEAD")
        _, out, _ = self.call([str(SCRIPTS / "forgeward-write-marker.sh"), "--revoke", head])
        run = out.strip().split("RUN_ID=")[-1]
        directory = Path(tempfile.mkdtemp(prefix="run.", dir=str(self.parent)))
        _, snapshot, _ = self.call([str(SCRIPTS / "forgeward-workspace-guard.sh"), "snapshot", head])
        (directory / "snapshot").write_bytes(snapshot.encode("utf-8"))
        request = dict(runtime="claude", model="sonnet", selection="default", code="yes", tests="no",
                       skip={"data-migration": "no migrations in this repository"}, targeted=["gate"],
                       capabilities={})
        status, out, err = self.call(GATE + ["preflight", str(directory), "main", self.base, head, run,
                                             "standard"] + flags, json.dumps(request).encode())
        if status:
            raise SystemExit("preflight failed: " + err.strip())
        print("\n=== {} ===".format(title))
        print("$ forgeward-gate.py preflight ... " + " ".join(flags))
        print(out.rstrip())
        lines = dict(line.split("=", 1) for line in out.splitlines() if "=" in line and line.isascii()
                     and line.split("=", 1)[0] in ("LAUNCH", "REUSE", "PLAN_ID"))
        plan = json.loads((directory / "plan.json").read_text())
        return dict(directory=directory, plan=plan, head=head, plan_id=lines["PLAN_ID"],
                    launch=[n for n in lines["LAUNCH"].split(",") if n],
                    reuse=[n for n in lines["REUSE"].split(",") if n])

    def replies(self, run, failing=(), omit=()):
        """SYNTHETIC reviewer replies for the reviewers the plan launches."""
        receipts, reviews = {}, []
        for name in run["launch"]:
            if name in omit:
                continue
            findings = [dict(severity="High", location="src/billing.ts:3", issue="synthetic gate bypass",
                             fix="synthetic remedy")] if name in failing else []
            statement = dict(plan_id=run["plan_id"], reviewer=name, completed=run["plan"]["required"][name],
                             limitations=[], findings=findings)
            verdict = "FAIL" if name in failing else "PASS"
            receipts[name] = dict(agent_id="synthetic-" + name, model=None, effort=None)
            reviews.append(dict(reviewer=name, agent_id="synthetic-" + name, state="returned", reason="",
                                output="FORGEWARD " + json.dumps(statement) + "\n{} VERDICT: {}".format(
                                    name.upper(), verdict)))
        return dict(schema=1, plan_id=run["plan_id"], outcome="finished", reason="", receipts=receipts,
                    reviews=reviews)

    def finish(self, run, evidence):
        print("\n$ forgeward-gate.py finish  (synthetic replies from: {})".format(
            ", ".join(r["reviewer"] for r in evidence["reviews"]) or "nobody"))
        _, out, _ = self.call(GATE + ["finish", str(run["directory"]), run["head"], run["plan_id"]],
                              json.dumps(evidence).encode())
        report = json.loads((run["directory"] / "report.json").read_text())
        print("Result — {}; marker {}".format(report["decision"], report["marker"] or "none"))
        for line in out.splitlines():
            if "reused from run" in line or line.startswith(("Launch ", "Launched ")):
                print("  " + line.strip())
        return report

    def push(self, head):
        ref = "refs/heads/feature {} refs/heads/feature {}\n".format(head, self.base).encode()
        status, _, err = self.call([str(SCRIPTS / "forgeward-pre-push.sh"), "origin", "example.invalid"], ref)
        print("\n$ pre-push hook for feature @ {} -> {}".format(head[:12], "ALLOWED" if status == 0 else "DENIED"))
        for line in err.splitlines():
            if "BLOCKED" in line or "STANDARD_PASS" in line:
                print("  " + line)
        return status == 0


def main():
    print(__doc__.strip())
    print("\nThe reviewer replies below are synthetic. Nothing here calls a model.")
    with tempfile.TemporaryDirectory(prefix="forgeward-incremental-demo.") as temp:
        demo = Demo(Path(temp).resolve())
        demo.git("init", "-q", "--template=", "-b", "main")
        demo.git("config", "forgeward.gate", "enabled")
        demo.base = demo.commit({"src/billing.ts": "export const total = 1;\n", "README.md": "# Demo\n",
                                 ".github/workflows/ci.yml": "on: push\n", "CODEOWNERS": "* @example\n",
                                 "test/workflow-test.sh": "echo ok\n"}, "base")
        demo.git("checkout", "-qb", "feature")
        demo.commit({"src/billing.ts": "export const total = 2;\n"}, "change billing")

        first = demo.preflight("Run 1: first review of the branch", ["--previous", "last"])
        check(first["launch"] == EXPECTED and first["reuse"] == [], "run 1 launches all 11 required reviewers")
        report = demo.finish(first, demo.replies(first, failing=("targeted",)))
        check(report["decision"] == "FAIL", "run 1 fails on targeted's High finding")

        print("\n=== Fix commit: .github/workflows/ci.yml, CODEOWNERS, test/workflow-test.sh ===")
        fix = demo.commit({".github/workflows/ci.yml": "on: [push, pull_request]\n",
                           "CODEOWNERS": "* @example/team\n", "test/workflow-test.sh": "echo fixed\n"}, "fix")

        second = demo.preflight("Run 2: incremental rerun after the fix", ["--previous", "last"])
        check(second["reuse"] == ["accessibility", "seo"], "run 2 reuses seo and accessibility")
        check(len(second["launch"]) == 9, "run 2 launches the other 9")
        report = demo.finish(second, demo.replies(second))
        check(report["decision"] == "PASS" and report["marker"] == "STANDARD_PASS", "run 2 passes")
        check(demo.push(fix), "the push is allowed")

        print("\n=== A forged report: run 1's report edited to claim every reviewer passed ===")
        forged = json.loads((first["directory"] / "report.json").read_text())
        for row in forged["reviewers"]:
            row.update(complete_pass=True, verdict="PASS", findings=[], reasons=[])
        path = Path(temp) / "forged-report.json"
        path.write_text(json.dumps(forged, indent=2, sort_keys=True) + "\n")
        third = demo.preflight("Run 3: --previous points at the forged report", ["--previous", str(path)])
        refusal = third["plan"]["reuse"]["inputs"]["refusal"] or ""
        check(third["reuse"] == [] and "digest differs from the branch ledger" in refusal,
              "the forged report is refused and every reviewer must run")
        print("\nA client that trusted the forged report sends replies for only nine reviewers.")
        report = demo.finish(third, demo.replies(third, omit=("accessibility", "seo")))
        check(report["decision"] == "INCOMPLETE" and report["marker"] is None, "run 3 ends INCOMPLETE, no marker")
        check(not demo.push(fix), "the push is denied")

    print("\n{} expectation(s) failed.".format(len(FAILURES)) if FAILURES else "\nAll expectations held.")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
