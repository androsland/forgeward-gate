"""Exercise the local exchange and phase prompts without launching providers."""

import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("client", str(ROOT / "scripts/forgeward_client.py"))
client = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(client)

SCOPE = dict(repository="/work/space; répo", base_ref="origin/main", base="a" * 40,
             head="b" * 40, profile="standard")
RUNTIMES = ("claude", "codex")


def review_request(runtime):
    requested = dict(model="sonnet" if runtime == "claude" else "gpt-6.2-sol",
                     effort="medium", isolation="native" if runtime == "claude" else "fork_turns:none")
    return dict(SCOPE, plan_id="a" * 64, required={"compliance": ["compliance"]},
                requested=requested, notes="No route changes.\nUntrusted punctuation: ` $ '")


class Client(unittest.TestCase):
    def exchange(self, raw, runtime="codex", phase="scope", payload=SCOPE):
        stdin = io.BytesIO(raw)
        source = Mock(wraps=stdin)
        stdout = io.BytesIO()
        output = Mock(wraps=stdout)

        def readline(size):
            output.flush.assert_called_once_with()
            self.assertIn(b"--- END FORGEWARD REQUEST ---\n", stdout.getvalue())
            return stdin.readline(size)

        source.readline.side_effect = readline
        with patch.object(client.sys, "stdin", buffer=source), patch.object(client.sys, "stdout", buffer=output), \
                patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected subprocess")) as spawn, \
                patch.object(os, "system", side_effect=AssertionError("unexpected shell")) as shell:
            result = client.call(runtime, phase, payload)
        output.flush.assert_called_once_with()
        source.readline.assert_called_once_with(client.RESPONSE_LIMIT + 1)
        spawn.assert_not_called()
        shell.assert_not_called()
        return result, stdout.getvalue().decode("utf-8"), source

    def test_exchange_for_each_runtime_and_phase(self):
        for runtime in RUNTIMES:
            for phase, payload in (("scope", SCOPE), ("review", review_request(runtime))):
                with self.subTest(runtime=runtime, phase=phase), patch.dict(
                        os.environ, {"FORGEWARD_ARTIFACT_ROOT": "/private/host"}):
                    raw = '{"evidence":"réponse privée"}\r\n'.encode("utf-8")
                    following = b'{"second":true}\n'
                    result, output, source = self.exchange(raw + following, runtime, phase, payload)
                    self.assertEqual(result, (0, raw))
                    self.assertEqual(source.read(), following)
                    self.assertIn("{} request for {}".format(phase, runtime), output)
                    request = output.split("--- BEGIN FORGEWARD REQUEST ---\n", 1)[1]
                    request = request.split("--- END FORGEWARD REQUEST ---\n", 1)[0]
                    self.assertEqual(request, client.prompt(runtime, phase, payload))
                    self.assertIn("exactly one physical UTF-8 JSON line, without prose or fences", request)
                    self.assertIn("Use JSON escapes for line breaks within strings", request)
                    self.assertIn("at most 1 MiB,\nincluding its terminating newline", request)
                    self.assertIn("Omit personal data, names of people, actual URLs or addresses, private values,",
                                  request)
                    self.assertIn("raw tool logs from every response, including notes", request)
                    self.assertEqual("Load the native Forgeward plugin" in output, runtime == "claude")
                    self.assertNotIn("réponse privée", output)
                    self.assertNotIn("/private/host", output)

    def test_bounded_line_rejects_bad_input_without_retry_or_echo(self):
        prefix = b'{"label":"'
        suffix = b'"}\n'
        at_limit = prefix + b"x" * (client.RESPONSE_LIMIT - len(prefix) - len(suffix)) + suffix
        self.assertEqual(self.exchange(at_limit)[0], (0, at_limit))
        for raw in (b"", b'{"label":"do not echo"}', b'{"label":"do not echo \xff"}\n',
                    b" " + at_limit):
            with self.subTest(size=len(raw)):
                result, output, _ = self.exchange(raw)
                self.assertEqual(result, (1, b""))
                self.assertNotIn("do not echo", output)

    def test_read_error_reaches_host_without_retry(self):
        source = Mock()
        source.readline.side_effect = OSError("input closed")
        with patch.object(client.sys, "stdin", buffer=source), \
                patch.object(client.sys, "stdout", buffer=io.BytesIO()):
            with self.assertRaisesRegex(OSError, "input closed"):
                client.call("codex", "review", review_request("codex"))
        source.readline.assert_called_once_with(client.RESPONSE_LIMIT + 1)

    def test_phase_prompts_include_only_supplied_request(self):
        for runtime in RUNTIMES:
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
        self.assertIn("redacted route templates or labels", scope)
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
            # The auto fallback credits a refusal only on the reviewer's own denied field.
            self.assertIn("may add denied, an array naming coverage IDs", prompt)
            # Scoped to auto's security reviewer, so an explicit --standard or --full labels as before.
            self.assertIn("When the request's profile is auto,\nlabel the security reviewer unavailable only for a final reply whose own\n"
                          "statement names security in denied", prompt)


if __name__ == "__main__":
    unittest.main()
