"""One explicitly requested live, standard or auto, documentation-only gate in a fresh fixture."""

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
CONTEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SEMVER = (rb"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
          rb"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")
CLI_VERSION = {
    "claude": SEMVER + rb"(?: \(Claude Code\))?",
    "codex": rb"(?:codex-cli )?" + SEMVER,
}


class ConformanceStop(ValueError):
    """A fixed harness diagnostic safe to include in a sample."""


def check(condition, reason):
    if not condition:
        raise ConformanceStop(reason)


def handoff(runtime, scope, artifacts, plugin, profile="standard"):
    gate.emit(
        "Use an existing authorized {runtime} session in the disposable fixture at\n"
        "{repository}\n\n"
        "Run exactly one Forgeward {profile} gate on this synthetic documentation-only "
        "Git fixture, through finalization only. No ship handoff, publication, edits to "
        "tracked files, new remotes, installations, permission changes or retries. "
        "Do not request additional privileges. Keep the normal sandbox and policies. "
        "Use the actual independent reviewer and actual evidence. "
        "If a step cannot run, follow the gate failure path.\n\n"
        "Fixture branch {branch} at {head}, base {base_ref} at {base}.\n"
        "Clear inherited GIT_* overrides. Use GIT_CONFIG_GLOBAL={devnull}, "
        "GIT_CONFIG_NOSYSTEM=1 and GIT_ATTR_NOSYSTEM=1 for fixture commands.\n"
        "Set FORGEWARD_ARTIFACT_ROOT for the artifact-dir command to\n"
        "{artifacts}\n"
        "Use only the staged plugin rooted at\n{plugin}\n"
        "Read and follow this gate skill with --{profile}\n{skill}\n\n"
        "After the session returns, enter one line with the observed exit code (0–255). "
        "Enter 0 only after normal completion. If the run could not complete, you may enter "
        "CONFORMANCE_STOP followed by a space and one of skill, permission, launch, setup, "
        "transfer, other."
        .format(runtime=runtime, devnull=os.devnull, artifacts=artifacts, plugin=plugin, profile=profile,
                skill=plugin / "skills/gate/SKILL.md", **scope)
    )
    line = sys.stdin.buffer.readline(65)
    if not line:
        raise ConformanceStop("operator response missing")
    stop = re.fullmatch(rb"CONFORMANCE_STOP (skill|permission|launch|setup|transfer|other)\r?\n", line)
    if stop:
        raise ConformanceStop("operator reported " + stop[1].decode("ascii"))
    check(re.fullmatch(rb"[0-9]{1,3}\r?\n", line) and int(line) <= 255,
          "invalid operator response")
    return int(line)


def cli_version(runtime, work, env):
    with subprocess.Popen([runtime, "--version"], env=env, cwd=work, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            data = process.stdout.read(131)
            version = re.fullmatch(rb"(" + CLI_VERSION[runtime] + rb")(?:\r?\n)?", data)
            check(version and len(version[1]) <= 128, "invalid CLI version")
            check(process.wait() == 0, "CLI version check failed")
        finally:
            if process.poll() is None:
                process.kill()
    return version[1].decode("ascii")


def inspect(root, scope, runtime, profile="standard"):
    """Recompute the evidence. Never take success from an assistant's message."""
    work = Path(scope["repository"])
    check(work == (root / "work").resolve(), "fixture moved")
    check(gate.git("rev-parse", "--abbrev-ref", "HEAD") == scope["branch"] and
          gate.git("rev-parse", "HEAD") == scope["head"] and
          gate.git("rev-parse", "main") == scope["base"] and
          not gate.git("remote") and not gate.git("status", "--porcelain"),
          "fixture changed or remote added")
    paths = list((root / "artifacts").glob("forgeward-artifacts/*/run.*/report.json"))
    check(len(paths) == 1, "expected one final report, found {}".format(len(paths)))
    path = paths[0]
    check(root in path.resolve().parents and path.resolve() == path, "unexpected artifact path")
    saved = policy.parse(path.read_bytes())
    directory = path.parent
    plan = policy.validate_plan(policy.parse((directory / "plan.json").read_bytes()), gate.rubrics())
    check(all(plan[key] == scope[key] for key in ("repository", "head", "base", "base_ref"))
          and plan["profile"] == profile and plan["request"]["runtime"] == runtime,
          "wrong fixture, profile or runtime")
    check(plan["snapshot"] == gate.snapshot(directory, scope["head"]), "wrong snapshot")
    result = gate.recompute(saved, policy.digest(plan))
    current = work / ".git/forgeward-gate-runs" / scope["head"]
    if saved["authorized"]:
        marker = gate.observe(plan, result.get("security"), result.get("advisories"))
    else:
        replacement = gate.run_authority(current)
        check(not (work / ".git/forgeward-gate-markers/sample.json").exists() and
              policy.OID.fullmatch(replacement) and len(replacement) == len(plan["run_id"])
              and replacement != plan["run_id"], "missing terminal revocation")
        marker = None
    outcomes = {}
    security = result.get("security")
    # Under auto a credited fallback stands in for the security reviewer, so launch and read
    # are measured over the reviewers the run credited. Only auto results carry the field.
    fallback = ({"security"} if isinstance(security, dict) and
                security["status"] in ("refused", "known-unavailable") else set())
    # A credited advisory lookup leaves supply-chain short of a complete pass on its other checks only.
    advisories = result.get("advisories")
    lookup = isinstance(advisories, dict) and advisories["status"] in ("refused", "known-unavailable")
    rows = [r for r in result["reviewers"] if r["reviewer"] not in fallback]
    credited = [name for name in plan["required"] if name not in fallback]
    receipts = result["evidence"]["receipts"] if result["evidence"] is not None else {}
    agents = [r["agent_id"] for r in rows]
    unique = len(set(agents)) == len(rows) == len(credited)

    def covered(row):
        # A properly measured blocking finding is evidence of execution too.
        return row["complete_pass"] or (lookup and row["reviewer"] == "supply-chain") or (
            unique and row["state"] == "returned" and row["verdict"] == "FAIL"
            and not row["reasons"] and bool(row["agent_id"]))

    for key, obs in plan["capabilities"].items():
        if key == "launch":
            measured = unique and all(agents) and all(
                name in receipts and
                all(receipts[name][key] is None or receipts[name][key] == plan["requested"][key]
                    for key in ("model", "effort"))
                for name in credited)
        elif key == "read":
            measured = all(covered(row) for row in rows)
        else:
            measured = any(key in row["completed"] and covered(row) for row in rows)
        outcomes[key] = dict(predicted=obs["state"], evidenced=measured)
    observation = dict(decision=saved["decision"], marker=marker, model=plan["requested"]["model"],
                       plan_id=saved["plan_id"], predicted=plan["achievable"], coverage=outcomes,
                       reviewers=[dict(name=r["reviewer"], state=r["state"], receipt=bool(r["agent_id"]),
                                       verdict=r["verdict"], complete_pass=r["complete_pass"])
                                  for r in result["reviewers"]])
    if profile == "auto":
        # Only an auto sample carries it, so a standard sample keeps its shape.
        observation["security"] = result["security"]
        if advisories is not None:
            observation["advisories"] = advisories
    return observation


def run(runtime, context, host=False, profile="standard"):
    require(CONTEXT.fullmatch(context), "invalid context label")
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
        failure = "could not read CLI version"
        sample["version"] = cli_version(runtime, scope["repository"], env)
        if host:
            failure = "could not run staged host"
            argv = [sys.executable, "-I", "-S", "-B", str(plugin / "scripts/forgeward-host.py"),
                    runtime, "--profile", profile]
            sample["exit"] = subprocess.call(argv, env=env, cwd=scope["repository"])
        else:
            failure = "could not read operator response"
            sample["exit"] = handoff(runtime, scope, artifacts, plugin, profile)
        failure = "could not verify final evidence"
        os.chdir(scope["repository"])
        sample["observation"] = (inspect(root, scope, runtime) if profile == "standard"
                                  else inspect(root, scope, runtime, profile))
    except KeyboardInterrupt:
        sample["stop"] = "operator interrupted client, reviewer stops unconfirmed"
    except ConformanceStop as exc:
        sample["stop"] = str(exc)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        sample["stop"] = failure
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
            # An auto sample earns PASS with its whole lane passed, or STANDARD_PASS with a credited denial.
            security = obs.get("security")
            status = security.get("status") if isinstance(security, dict) else None
            auto = "security" in obs
            advisories = obs.get("advisories")
            lookup = advisories.get("status") if isinstance(advisories, dict) else None
            statuses = [status] + ([lookup] if "advisories" in obs else [])
            uncredited = {"security"} if auto and status != "passed" else set()
            # A credited advisory lookup leaves its one ID unevidenced and supply-chain short of a complete pass.
            excused = set()
            if auto and "advisories" in obs and lookup != "passed":
                uncredited.add(policy.ADVISORIES)
                excused.add("supply-chain")
            # A reviewer known unavailable at preflight was never launched, so it has no receipt.
            unlaunched = {"security"} if auto and status == "known-unavailable" else set()
            if auto and lookup == "known-unavailable":
                unlaunched.add(policy.ADVISORIES)
            if auto and obs["decision"] == "PASS":
                require(all(s in policy.SECURITY_STATUSES for s in statuses) and
                        isinstance(security.get("reason"), str) and
                        ("advisories" not in obs or isinstance(advisories.get("reason"), str)) and
                        obs.get("marker") == ("PASS" if all(s == "passed" for s in statuses) else "STANDARD_PASS"),
                        "inconsistent PASS sample")
                if "advisories" in obs:
                    # The excused row still ends PASS, and its coverage names all five checks.
                    lane = [row for row in obs.get("reviewers") or () if isinstance(row, dict) and
                            row.get("name") == "supply-chain"]
                    shape = {"passed": "returned", "refused": "unavailable", "known-unavailable": "returned"}
                    entries = obs.get("coverage") if isinstance(obs.get("coverage"), dict) else {}
                    require(len(lane) == 1 and lane[0].get("state") == shape[lookup] and
                            lane[0].get("receipt") is True and lane[0].get("verdict") == "PASS" and
                            all(key in entries for key in policy.OTHER_SUPPLY + (policy.ADVISORIES,)),
                            "inconsistent PASS sample")
                # Exactly one security row, in the state and with the receipt its status implies.
                own = [row for row in obs.get("reviewers") or () if isinstance(row, dict) and
                       row.get("name") == "security"]
                shape = dict(passed=("returned", True), refused=("unavailable", True))
                shape["known-unavailable"] = ("not-started", False)
                require(len(own) == 1 and (own[0].get("state"), own[0].get("receipt")) == shape[status] and
                        isinstance(obs.get("coverage"), dict) and "security" in obs["coverage"],
                        "inconsistent PASS sample")
            if obs["decision"] == "PASS":
                rows_ok = obs.get("reviewers")
                coverage = obs.get("coverage")
                require((auto or obs.get("marker") == "STANDARD_PASS") and
                        isinstance(rows_ok, list) and rows_ok and
                        all(isinstance(row, dict) and
                            (row.get("receipt") is True or row.get("name") in unlaunched) and
                            (row.get("name") in uncredited | excused or (
                                row.get("complete_pass") is True and row.get("verdict") == "PASS"
                                and row.get("state") == "returned")) for row in rows_ok) and
                        isinstance(coverage, dict) and {"compliance", "read", "launch"} <= set(coverage)
                        and all(isinstance(v, dict) and (v.get("evidenced") is True or key in uncredited)
                                for key, v in coverage.items()), "inconsistent PASS sample")
                names = [policy.string(row.get("name"), "sample reviewer") for row in rows_ok]
                expected = {key.split(".", 1)[0] for key in coverage} - {"read", "launch"}
                require(len(set(names)) == len(names) and set(names) == expected
                        and expected <= set(policy.CONDITIONAL) | {"compliance", "testing", "maintainability"} |
                        ({"security"} if auto else set())
                        and obs.get("predicted") in ("yes", "unknown")
                        and all(v.get("predicted") in ("available", "unknown") or key in unlaunched
                                for key, v in coverage.items()), "inconsistent PASS coverage")
            if auto:
                item["security"] = security
                if "advisories" in obs:
                    item["advisories"] = advisories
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
    live.add_argument("--context", required=True, help="short non-sensitive permission/environment label")
    live.add_argument("--live", action="store_true", required=True, help="prepare an operator-run calibration")
    live.add_argument("--host", action="store_true")
    live.add_argument("--profile", choices=("standard", "auto"), default="standard")
    summary = sub.add_parser("matrix")
    summary.add_argument("samples", type=Path, nargs="+")
    summary.add_argument("--match", nargs=3, metavar=("RUNTIME", "VERSION", "CONTEXT"))
    summary.add_argument("--host", action="store_true")
    args = parser.parse_args()
    if args.action == "run":
        if not CONTEXT.fullmatch(args.context):
            live.error("context must be 1–64 ASCII letters, digits, periods, underscores or hyphens, "
                       "starting with a letter or digit")
        return run(args.runtime, args.context, host=args.host, profile=args.profile)
    if args.action == "matrix":
        gate.emit(gate.encoded(matrix(args.samples, args.match, host=args.host)).decode())
        return 0
    parser.error("choose run or matrix")


if __name__ == "__main__":
    sys.exit(main())
