"""Supplemental verification against actual markers and disposable synthetic signatures."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("lifecycle", str(Path(__file__).with_name("gate-lifecycle-test.py")))
life = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(life)


def encode(value):
    return json.dumps(value, sort_keys=True).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Assurance(unittest.TestCase):
    setUp = life.Lifecycle.setUp
    git = life.Lifecycle.git
    call = life.Lifecycle.call
    start = life.Lifecycle.start
    finish = life.Lifecycle.finish

    def prepare(self, config, profile="standard"):
        directory, self.plan = pair = self.start(*config, profile=profile)
        result, _ = self.finish(pair, "PASS")
        self.raw = (directory / "report.json").read_bytes()
        self.now = int(time.time())
        self.approval = dict(schema=1, plan_id=result["plan_id"], report_sha256=sha(self.raw),
                             producer=None, public_key=None, expires_at=self.now + 1800,
                             minimum={key: "declared" for checks in self.plan["required"].values()
                                      for key in checks})
        self.extra = []
        self.original = self.marker.read_bytes()
        self.run = self.run_file.read_bytes()

    def check(self, reason=None, pin=None):
        data = encode(self.approval)
        approval = self.root / "approval.json"
        approval.write_bytes(data)
        before = self.marker.read_bytes() if self.marker.exists() else None
        run = self.run_file.read_bytes()
        args = life.GATE + ["assure", str(approval), pin or sha(data), "--json"] + self.extra
        text, _ = self.call(args, self.raw, int(reason is not None))
        result = json.loads(text)
        self.assertIs(result["marker_issued"], False)
        self.assertEqual(self.marker.read_bytes() if self.marker.exists() else None, before)
        self.assertEqual(self.run_file.read_bytes(), run)
        if reason:
            self.assertFalse(result["satisfied"])
            self.assertIn(reason, result["reason"])
        else:
            self.assertTrue(result["satisfied"])
            self.assertEqual(result["observed"]["head"], self.head)
            self.assertEqual(result["declared"], sorted(self.approval["minimum"]))
        return result

    def test_exact_approval_and_marker(self):
        for config in life.fixtures.LAUNCHES:
            self.prepare(config)
            self.assertEqual(self.check()["observed"]["marker"], "STANDARD_PASS")
            for invalid in (b"\n" + self.run, self.run.rstrip() + b" \n"):
                self.run_file.write_bytes(invalid)
                self.check("superseded")
            self.run_file.write_bytes(self.run + b"extra\n")
            self.check()
            self.run_file.write_bytes(self.run)
            self.check("approval digest mismatch", "f" * 64)
            self.raw += b" "
            self.check("report digest mismatch")
            self.raw = self.raw[:-1]
            self.approval["plan_id"] = "a" * 64
            self.check("plan digest mismatch")
            self.approval["plan_id"] = life.fixtures.policy.digest(self.plan)
            self.approval["minimum"]["testing"] = "observed"
            self.check("declared or attested")
            del self.approval["minimum"]["testing"]
            self.check("every required")
            self.approval["minimum"]["testing"] = "declared"
            self.approval["expires_at"] = self.now - 1
            self.check("approval expired")
            self.approval["expires_at"] += 1800
            marker = json.loads(self.original)
            self.marker.write_bytes(encode(dict(marker, result="PASS")))
            self.check("marker differs")
            self.marker.write_bytes(encode(dict(marker, diff_hash="0" * 64)))
            self.check("marker diff mismatch")
            self.marker.write_bytes(self.original)
            self.call([life.WRITER, "--revoke", self.head])
            self.check("superseded")

    def test_denied_locally_even_with_new_pin(self):
        pair = self.start(*life.fixtures.LAUNCHES[0])
        self.finish(pair, "INCOMPLETE", b"{}")
        self.raw = (pair[0] / "report.json").read_bytes()
        self.approval = dict(plan_id=life.fixtures.policy.digest(pair[1]), report_sha256=sha(self.raw))
        self.extra = []
        self.check("local gate did not authorize")

    def test_changes_during_hash_are_refused(self):
        self.prepare(life.fixtures.LAUNCHES[1])
        spec = importlib.util.spec_from_file_location("gate", str(life.SCRIPTS / "forgeward-gate.py"))
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        scope = {("--show-toplevel",): self.repo.as_posix(), ("--git-common-dir",): str(self.repo / ".git"),
                 ("--abbrev-ref", "HEAD"): "main", ("--verify", "HEAD^{commit}"): self.head,
                 ("--verify", "boundary^{commit}"): self.base}
        digest = json.loads(self.original)["diff_hash"].encode()
        # The real shell was already exercised by prepare().
        shell_patch = mock.patch.object(gate, "command_for", return_value=["fixture-helper"])
        shell_patch.start()
        self.addCleanup(shell_patch.stop)

        def move(*args, **kwargs):
            scope[("--verify", "HEAD^{commit}")] = "0" * 40
            return digest

        def replace(*args, **kwargs):
            self.marker.write_bytes(self.original + b" ")
            return digest

        with mock.patch.object(gate, "git", side_effect=lambda *args: scope[args[1:]]), \
                mock.patch.object(gate.subprocess, "check_output") as read_hash:
            read_hash.return_value = digest
            self.assertEqual(gate.observe(self.plan), "STANDARD_PASS")
            read_hash.side_effect = move
            with self.assertRaisesRegex(ValueError, "checkout changed"):
                gate.observe(self.plan)
            scope[("--verify", "HEAD^{commit}")] = self.head
            read_hash.side_effect = replace
            with self.assertRaisesRegex(ValueError, "marker changed"):
                gate.observe(self.plan)

    def test_changed_scope(self):
        self.prepare(life.fixtures.LAUNCHES[1])
        self.git("update-ref", "refs/heads/boundary", self.head)
        self.check("base moved")
        self.git("update-ref", "refs/heads/boundary", self.base)
        self.git("commit", "-qm", "later", "--allow-empty")
        self.check("HEAD moved")

    def sign(self):
        self.document.write_bytes(encode(self.attestation))
        self.signature.write_bytes(subprocess.check_output(
            ["ssh-keygen", "-Y", "sign", "-n", "forgeward-evidence-v1", "-f", str(self.key)],
            input=self.document.read_bytes(), stderr=subprocess.PIPE))

    @unittest.skipUnless(shutil.which("ssh-keygen"), "no OpenSSH signing tools installed")
    def test_independent_attestation(self):
        self.key = self.root / "disposable"
        subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)])
        public = " ".join(self.key.with_suffix(".pub").read_text().split()[:2])
        self.document = self.root / "statement.json"
        self.signature = self.root / "statement.sig"
        for config in life.fixtures.LAUNCHES:
            self.prepare(config, profile="full")
            self.approval.update(producer="test-runner", public_key=public)
            self.approval["minimum"]["testing"] = "attested"
            self.check("expected exactly")
            self.extra = ["--attestation", str(self.document), "--signature", str(self.signature)]
            evidence = life.fixtures.all_pass(self.plan)
            bundle = dict(schema=1, plan=self.plan, plan_id=self.approval["plan_id"],
                          evidence=evidence, workspace="clean")
            self.attestation = dict(schema=1, producer="test-runner", issued_at=self.now,
                                    expires_at=self.now + 600, bundle=bundle)
            self.sign()
            self.check("reused local receipt")
            for row in evidence["reviews"]:
                row["agent_id"] = "independent-" + row["reviewer"]
                evidence["receipts"][row["reviewer"]]["agent_id"] = row["agent_id"]
            self.sign()
            result = self.check()
            self.assertEqual(result["attested"], ["testing"])
            self.assertEqual(result["observed"]["marker"], "PASS")
            self.document.write_bytes(encode(self.attestation) + b" ")
            self.check("signature could not be verified")
            self.attestation["producer"] = "someone-else"
            self.sign()
            self.check("wrong attestation")
            self.attestation.update(producer="test-runner", expires_at=self.now - 1)
            self.sign()
            self.check("time window")
            self.attestation.update(expires_at=self.now + 600)
            evidence["reviews"].pop()
            self.sign()
            self.check("independent evidence decision INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
