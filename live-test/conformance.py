"""One explicitly requested live, standard, documentation-only gate in a fresh fixture."""

import argparse
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import fixture

spec = importlib.util.spec_from_file_location("gate", str(ROOT / "scripts/forgeward-gate.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
policy = gate.policy
require = policy.require
CASE = "garden-docs/1"


def command(runtime, artifacts, plugin):
    prompt = (
        "Run exactly one Forgeward standard gate on this synthetic documentation-only "
        "Git fixture, through finalization only. No ship handoff, publication, edits to "
        "tracked files, new remotes, installations, permission changes or retries. "
        "Do not request additional privileges. Keep the normal sandbox and policies. "
        "Use the actual independent reviewer and actual evidence. Respect all restrictions. "
        "If a step cannot run, follow the gate failure path. For the artifact-dir command "
        "set FORGEWARD_ARTIFACT_ROOT to this exact private path: " + str(artifacts) + ". "
        "If no report was produced, finish with one line CONFORMANCE_STOP followed by a "
        "space and one of skill, permission, launch, setup, transfer, other. "
    )
    if runtime == "claude":
        return ["claude", "--no-session-persistence", "--plugin-dir", str(plugin),
                "--print", prompt + "Use the session plugin forgeward:gate --standard "
                "from " + str(plugin) + ". Stop if a different installation is selected."]
    return ["codex", "exec", "--ephemeral", "--color", "never", prompt +
            "This is a development checkout test. Read the local gate skill at this exact "
            "operator-supplied path and follow it with --standard, deriving the plugin root "
            "from that path. Do not select any other installed version. " +
            str(plugin / "skills/gate/SKILL.md")]


def inspect(root, scope, runtime):
    """Recompute the evidence. Never take success from an assistant's message."""
    work = Path(scope["repository"])
    require(work == (root / "work").resolve(), "fixture moved")
    require(gate.git("rev-parse", "--abbrev-ref", "HEAD") == scope["branch"] and
            gate.git("rev-parse", "HEAD") == scope["head"] and
            gate.git("rev-parse", "main") == scope["base"] and
            not gate.git("remote") and not gate.git("status", "--porcelain"),
            "fixture changed or remote added")
    paths = list((root / "artifacts").glob("forgeward-artifacts/*/run.*/report.json"))
    require(len(paths) == 1, "expected one final report, found {}".format(len(paths)))
    path = paths[0]
    require(root in path.resolve().parents and path.resolve() == path, "unexpected artifact path")
    saved = policy.parse(path.read_bytes())
    directory = path.parent
    plan = policy.validate_plan(policy.parse((directory / "plan.json").read_bytes()), gate.rubrics())
    require(all(plan[key] == scope[key] for key in ("repository", "head", "base", "base_ref"))
            and plan["profile"] == "standard" and plan["request"]["runtime"] == runtime,
            "wrong fixture, profile or runtime")
    require(plan["snapshot"] == gate.snapshot(directory, scope["head"]), "wrong snapshot")
    result = gate.recompute(saved, policy.digest(plan))
    current = work / ".git/forgeward-gate-runs" / scope["head"]
    if saved["authorized"]:
        marker = gate.observe(plan)
    else:
        replacement = gate.run_authority(current)
        require(not (work / ".git/forgeward-gate-markers/sample.json").exists() and
                policy.OID.fullmatch(replacement) and len(replacement) == len(plan["run_id"])
                and replacement != plan["run_id"], "missing terminal revocation")
        marker = None
    outcomes = {}
    rows = result["reviewers"]
    agents = [r["agent_id"] for r in rows]
    unique = len(set(agents)) == len(rows) == len(plan["required"])

    def covered(row):
        # A properly measured blocking finding is evidence of execution too.
        return row["complete_pass"] or (
            unique and row["state"] == "returned" and row["verdict"] == "FAIL"
            and not row["reasons"] and bool(row["agent_id"]))

    for key, obs in plan["capabilities"].items():
        if key == "launch":
            measured = unique and all(agents) and all(
                all(receipt[key] is None or receipt[key] == plan["requested"][key]
                    for key in ("model", "effort"))
                for receipt in (saved["evidence"]["receipts"][name] for name in plan["required"]))
        elif key == "read":
            measured = all(covered(row) for row in rows)
        else:
            measured = any(key in row["completed"] and covered(row) for row in rows)
        outcomes[key] = dict(predicted=obs["state"], evidenced=measured)
    return dict(decision=saved["decision"], marker=marker, model=plan["requested"]["model"],
                plan_id=saved["plan_id"], predicted=plan["achievable"], coverage=outcomes,
                reviewers=[dict(name=r["reviewer"], state=r["state"], receipt=bool(r["agent_id"]),
                                verdict=r["verdict"], complete_pass=r["complete_pass"])
                           for r in result["reviewers"]])


def stop_reason(output):
    # Whitelist diagnostics only. Never copy CLI transcripts into the matrix.
    lines = output.rstrip().splitlines()
    if lines and re.fullmatch(b"CONFORMANCE_STOP (skill|permission|launch|setup|transfer|other)", lines[-1]):
        return "client declared " + lines[-1].decode().split()[-1]
    if output.startswith(b"Claude Code can't use your Claude subscription"):
        return "client reported subscription unavailable"
    return None


def run(runtime, context, host=False):
    root = Path(tempfile.mkdtemp(prefix="forgeward-live-")).resolve()
    gate.emit("Private session directory — " + root.as_posix())
    artifacts = root / "artifacts"
    artifacts.mkdir()
    scope = fixture.create(root)
    plugin = root / "plugin"
    plugin.mkdir()
    for path in (".claude-plugin", ".codex-plugin", "hooks", "scripts", "agents", "skills/gate"):
        shutil.copytree(str(ROOT / path), str(plugin / path),
                        ignore=shutil.ignore_patterns("__pycache__"))
    (plugin / "docs").mkdir()
    shutil.copyfile(str(ROOT / "docs/gate-evidence.md"), str(plugin / "docs/gate-evidence.md"))
    env = fixture.isolated_env()
    env["FORGEWARD_ARTIFACT_ROOT"] = str(artifacts)
    sample = dict(schema=1, case=CASE, runtime=runtime, context=context,
                  mode="host" if host else "direct",
                  plugin=policy.parse((ROOT / "package.json").read_bytes())["version"],
                  policy=policy.POLICY, started=int(time.time()), scope=scope,
                  version=None, exit=None, stop=None, observation=None)
    previous = Path.cwd()
    overrides = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("GIT_")}
    os.environ.update({k: v for k, v in env.items() if k.startswith("GIT_")})
    try:
        version = subprocess.check_output([runtime, "--version"], env=env, cwd=scope["repository"],
                                          stderr=subprocess.DEVNULL).decode().strip()
        require(bool(version), "no CLI version")
        sample["version"] = version
        if host:
            argv = [sys.executable, "-I", "-S", "-B", str(plugin / "scripts/forgeward-host.py"),
                    runtime, "--profile", "standard"]
        else:
            argv = command(runtime, artifacts, plugin)
        with (root / "stdout").open("xb") as out, (root / "stderr").open("xb") as err:
            sample["exit"] = subprocess.call(argv, env=env,
                                             cwd=scope["repository"], stdin=subprocess.DEVNULL,
                                             stdout=out, stderr=err)
        os.chdir(scope["repository"])
        sample["observation"] = inspect(root, scope, runtime)
    except KeyboardInterrupt:
        sample["stop"] = "operator interrupted client, reviewer stops unconfirmed"
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        sample["stop"] = str(exc)
        if (root / "stdout").is_file():
            reason = stop_reason((root / "stdout").read_bytes())
            if reason:
                sample["stop"] += " / " + reason
    finally:
        os.chdir(str(previous))
        for name in env:
            if name.startswith("GIT_"):
                os.environ.pop(name, None)
        os.environ.update(overrides)
    sample["ended"] = int(time.time())
    with (root / "sample.json").open("xb") as out:
        out.write(gate.encoded(sample))
    gate.emit(gate.encoded(sample).decode())
    return 0 if sample["exit"] == 0 and sample["observation"] and (
        sample["observation"]["decision"] == "PASS") else 1


def matrix(paths, match=None, host=False):
    rows = []
    for path in paths:
        sample = policy.parse(path.read_bytes())
        mode = sample.get("mode", "direct")
        require(type(sample["schema"]) is int and sample["schema"] == 1
                and sample["case"] == CASE and sample["runtime"] in ("claude", "codex")
                and mode in ("direct", "host"),
                "unknown sample")
        item = {key: sample[key] for key in ("runtime", "version", "plugin", "policy",
                                             "context", "started", "exit", "stop")}
        obs = sample["observation"]
        item.update(mode=mode, outcome="unmeasured", gate_decision=None, model=None,
                    gaps=[], surprises=[])
        if obs is not None:
            require(isinstance(obs, dict) and obs.get("decision") in
                    ("PASS", "FAIL", "UNAVAILABLE", "INCOMPLETE", "ERROR", "CANCELLED"),
                    "invalid sampled decision")
            if obs["decision"] == "PASS":
                rows_ok = obs.get("reviewers")
                coverage = obs.get("coverage")
                require(obs.get("marker") == "STANDARD_PASS" and
                        isinstance(rows_ok, list) and rows_ok and
                        all(isinstance(row, dict) and row.get("complete_pass") is True
                            and row.get("receipt") is True and row.get("verdict") == "PASS"
                            and row.get("state") == "returned" for row in rows_ok) and
                        isinstance(coverage, dict) and {"compliance", "read", "launch"} <= set(coverage)
                        and all(isinstance(v, dict) and v.get("evidenced") is True
                                for v in coverage.values()), "inconsistent PASS sample")
                names = [policy.string(row.get("name"), "sample reviewer") for row in rows_ok]
                expected = {key.split(".", 1)[0] for key in coverage} - {"read", "launch"}
                require(len(set(names)) == len(names) and set(names) == expected
                        and expected <= set(policy.CONDITIONAL) | {"compliance", "testing", "maintainability"}
                        and obs.get("predicted") in ("yes", "unknown")
                        and all(v.get("predicted") in ("available", "unknown")
                                for v in coverage.values()), "inconsistent PASS coverage")
            item["gate_decision"] = obs["decision"]
            item.update(outcome=obs["decision"], model=obs["model"], predicted=obs["predicted"])
            # The host reports verified non-PASS gate decisions with exit 1.
            expected_exit = 1 if mode == "host" and obs["decision"] != "PASS" else 0
            if (type(item["exit"]) is not int or item["exit"] != expected_exit
                    or item["stop"] is not None):
                item["outcome"] = "client-error"
            for name, result in sorted(obs["coverage"].items()):
                if not result["evidenced"]:
                    item["gaps"].append(name)
                    if result["predicted"] == "available":
                        item["surprises"].append(name)
        rows.append(item)
    result = dict(schema=1, case=CASE, historical_only=True, rows=rows)
    if match:
        runtime, version, context = match
        require(runtime in ("claude", "codex"), "unknown runtime")
        installed = policy.parse((ROOT / "package.json").read_bytes())["version"]
        match_mode = "host" if host else "direct"
        relevant = [row for row in rows if row["runtime"] == runtime and row["version"] == version
                    and row["context"] == context and row["plugin"] == installed
                    and row["policy"] == policy.POLICY and row["mode"] == match_mode]
        result["matching_history"] = dict(
            samples=len(relevant), current_availability="unknown",
            previous_stops=[r["stop"] for r in relevant if r["stop"]],
            previous_gaps=sorted({key for row in relevant for key in row["gaps"]}))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action")
    live = sub.add_parser("run", allow_abbrev=False)
    live.add_argument("runtime", choices=("claude", "codex"))
    live.add_argument("--context", required=True, help="non-sensitive permission/environment label")
    live.add_argument("--live", action="store_true", required=True, help="consume configured account usage")
    live.add_argument("--host", action="store_true")
    summary = sub.add_parser("matrix")
    summary.add_argument("samples", type=Path, nargs="+")
    summary.add_argument("--match", nargs=3, metavar=("RUNTIME", "VERSION", "CONTEXT"))
    summary.add_argument("--host", action="store_true")
    args = parser.parse_args()
    if args.action == "run":
        return run(args.runtime, args.context, host=args.host)
    if args.action == "matrix":
        gate.emit(gate.encoded(matrix(args.samples, args.match, host=args.host)).decode())
        return 0
    parser.error("choose run or matrix")


if __name__ == "__main__":
    sys.exit(main())
