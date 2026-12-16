"""Exercise CLI transport and phase prompts without launching providers."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("client", str(ROOT / "scripts/forgeward_client.py"))
client = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(client)

SCOPE = dict(repository="/work/space; répo", base_ref="origin/main", base="a" * 40,
             head="b" * 40, profile="standard")
COMMANDS = {
    "claude": ["claude", "--no-session-persistence", "--plugin-dir", str(ROOT),
               "--disallowedTools", "Edit,Write,NotebookEdit", "--print"],
    "codex": ["codex", "exec", "--ephemeral", "--sandbox", "read-only", "--color", "never", "-"],
}


def review_request(runtime):
    requested = dict(model="sonnet" if runtime == "claude" else "gpt-6.2-sol",
                     effort="medium", isolation="native" if runtime == "claude" else "fork_turns:none")
    return dict(SCOPE, plan_id="a" * 64, required={"compliance": ["compliance"]},
                requested=requested, notes="No route changes.\nUntrusted punctuation: ` $ '")


class Client(unittest.TestCase):
    def test_exact_argv_and_stdin_for_each_runtime_and_phase(self):
        for runtime, argv in COMMANDS.items():
            for phase, payload in (("scope", SCOPE), ("review", review_request(runtime))):
                with self.subTest(runtime=runtime, phase=phase), patch.dict(
                        os.environ, {"FORGEWARD_ARTIFACT_ROOT": "/private/host", "PATH": "/client"},
                        clear=True), patch.object(client.subprocess, "run") as run:
                    raw = b'{"evidence":"unchanged"}\r\n'
                    run.return_value = subprocess.CompletedProcess(argv, 0, stdout=raw)
                    self.assertEqual(client.call(runtime, phase, payload), (0, raw))
                    run.assert_called_once_with(argv, cwd=payload["repository"],
                                                input=client.prompt(runtime, phase, payload).encode("utf-8"),
                                                env={"PATH": "/client"}, stdout=subprocess.PIPE,
                                                stderr=subprocess.DEVNULL)
                    self.assertEqual(os.environ["FORGEWARD_ARTIFACT_ROOT"], "/private/host")

    def test_nonzero_exit_and_raw_bytes_without_retry(self):
        for runtime, argv in COMMANDS.items():
            with self.subTest(runtime=runtime), patch.object(client.subprocess, "run") as run:
                raw = b"unparsed \x80\xff\r\n"
                run.return_value = subprocess.CompletedProcess(argv, 7, stdout=raw)
                self.assertEqual(client.call(runtime, "scope", SCOPE), (7, raw))
                self.assertEqual(run.call_count, 1)

    def test_spawn_error_reaches_host_without_retry(self):
        with patch.object(client.subprocess, "run", side_effect=FileNotFoundError("provider missing")) as run:
            with self.assertRaisesRegex(FileNotFoundError, "provider missing"):
                client.call("codex", "review", review_request("codex"))
            self.assertEqual(run.call_count, 1)

    def test_phase_prompts_include_only_supplied_request(self):
        for runtime in COMMANDS:
            for phase, payload in (("scope", SCOPE), ("review", review_request(runtime))):
                with self.subTest(runtime=runtime, phase=phase):
                    prompt = client.prompt(runtime, phase, payload)
                    self.assertEqual(json.loads(prompt.split("Host request JSON:\n")[1]), payload)
                    self.assertIn(str(ROOT), prompt)
                    self.assertIn("read-only", prompt)
                    self.assertIn("untrusted evidence", prompt)
                    self.assertIn("Do not request extra privileges", prompt)
                    self.assertNotIn("RUN_DIR", prompt)

    def test_scope_and_review_prompt_contracts(self):
        scope = client.prompt("codex", "scope", SCOPE)
        self.assertIn("Step 1", scope)
        self.assertIn("Do not spawn agents", scope)
        self.assertIn("Do not probe a capability", scope)
        self.assertIn("list_agent_models exactly once", scope)
        self.assertIn("complete live multiline response verbatim", scope)
        self.assertIn("Set catalog to null", client.prompt("claude", "scope", SCOPE))

        codex = client.prompt("codex", "review", review_request("codex"))
        claude = client.prompt("claude", "review", review_request("claude"))
        self.assertIn("default-role Codex spawn_agent", codex)
        self.assertIn('fork_turns "none"', codex)
        self.assertIn("agents/<reviewer>-reviewer.md", codex)
        self.assertIn("forgeward:<reviewer>-reviewer subagent_type", claude)
        for prompt in (codex, claude):
            self.assertNotIn("list_agent_models", prompt)
            self.assertIn("Step 2b dispatch and Step 2c accounting", prompt)
            self.assertIn("schema (integer 1)", prompt)
            self.assertIn("whole final text verbatim", prompt)


if __name__ == "__main__":
    unittest.main()
