"""Local gate adapter. Run the installed file with python3 -I -S -B."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

# Only import bundled code. In particular do not search the reviewed checkout.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import forgeward_policy as policy
import forgeward_report as display

require = policy.require
MAX_INPUT_BYTES = 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def emit(text):
    sys.stdout.buffer.write((text.rstrip() + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def save(path, data):
    # Atomic replacement also avoids following a planted final-component symlink.
    with tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False) as out:
        out.write(data)
    os.replace(out.name, str(path))


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("ascii")


def bounded_input(raw=None):
    if raw is None:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    require(isinstance(raw, bytes), "expected UTF-8 input bytes")
    require(len(raw) <= MAX_INPUT_BYTES, "input exceeds 1 MiB")
    return raw


def safe_diagnostic(text):
    return text if policy.safe_text(text) else "Unsafe diagnostic withheld"


def command_for(name):
    script = HERE / ("forgeward-" + name + ".sh")
    require(script.is_file() and os.access(str(script), os.R_OK | os.X_OK),
            "required local helper unavailable — " + name)
    if os.name != "nt":
        return [script.as_posix()]
    # Use the Git Bash that launched this process, never cmd or a WSL alias.
    shell = Path(os.environ.get("FORGEWARD_GIT_BASH", ""))
    require(shell.is_absolute() and shell.name.lower() == "bash.exe" and shell.is_file(),
            "set FORGEWARD_GIT_BASH to the absolute Git Bash executable")
    return [str(shell), "--noprofile", "--norc", script.as_posix()]


def helper(name, *args):
    return subprocess.run(command_for(name) + list(args), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE).returncode


def git(*args):
    try:
        data = subprocess.check_output(["git"] + list(args), stdin=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        raise ValueError("could not read frozen Git scope") from None
    text = data.decode("utf-8")
    return text[:-1] if text.endswith("\n") else text


def worktree(directory):
    root = Path(git("rev-parse", "--show-toplevel")).resolve()
    require(directory.is_absolute() and directory.is_dir(), "expected absolute run directory")
    physical = directory.resolve()
    require(physical != root and root not in physical.parents, "run directory inside repository")
    return root.as_posix()


def rubrics():
    return {p.name[:-len("-reviewer.md")]: sha(p.read_bytes())
            for p in (HERE.parent / "agents").glob("*-reviewer.md")}


def snapshot(directory, head):
    path = directory / "snapshot"
    require(path.is_file() and not path.is_symlink(), "missing private snapshot")
    data = path.read_bytes()
    require(data.startswith(("forgeward-workspace-guard v2 " + head + "\n").encode("ascii")),
            "snapshot does not match frozen head")
    return sha(data)


def carry_limits(request, scope, previous):
    # Negative hints only. New explicit observations take precedence.
    report = policy.parse(previous.read_bytes())
    require(isinstance(report, dict) and isinstance(report.get("plan"), dict),
            "invalid previous report")
    old = report["plan"]
    require(old.get("repository") == scope["repository"] and
            old.get("request", {}).get("runtime") == request["runtime"] and
            old.get("policy") == policy.POLICY, "unrelated previous report")
    required = policy.requirements(request, scope["profile"])
    ids = {"launch", "read"}
    for checks in required.values():
        ids.update(checks)

    def remember(key, observation):
        if request["capabilities"].get(key, {}).get("state", "unknown") == "unknown":
            request["capabilities"][key] = observation

    for key, obs in old["capabilities"].items():
        if key in ids and obs["state"] == "unavailable":
            remember(key, obs)
    for row in report["reviewers"]:
        if row["state"] == "unavailable":
            missing = set(old["required"][row["reviewer"]]) - set(row["completed"])
            for key in missing.intersection(required.get(row["reviewer"], [])):
                remember(
                    key, dict(state="unavailable", reason="Previous run — " + " ".join(row["reasons"])))


def run_authority(path):
    # The writer and both hooks read just the first line, without trimming.
    return path.read_bytes().split(b"\n", 1)[0].decode("ascii")


def preflight(args):
    prepare(args, None)
    return 0


def prepare(args, raw):
    request = policy.parse(bounded_input(raw))
    directory = args.directory
    scope = dict(repository=worktree(directory), base_ref=args.ref, base=args.base,
                 head=args.head, run_id=args.run, profile=args.profile,
                 snapshot=snapshot(directory, args.head))
    policy.check_scope(scope)
    for helper_name in ("workspace-guard", "write-marker", "diff-hash"):
        command_for(helper_name)
    for oid in (args.base, args.head):
        require(git("rev-parse", "--verify", oid + "^{commit}") == oid, "expected full commit id")
    require(git("rev-parse", "--verify", "HEAD^{commit}") == args.head, "HEAD moved")
    git("merge-base", args.base, args.head)
    common = Path(git("rev-parse", "--git-common-dir"))
    current = run_authority(common / "forgeward-gate-runs" / args.head)
    require(current == args.run, "superseded gate run")
    versions = rubrics()
    plan = policy.make_plan(scope, request, versions)
    if args.previous:
        carry_limits(request, scope, args.previous)
        plan = policy.make_plan(scope, request, versions)
    plan_id = policy.digest(plan)
    summary = display.preflight(plan, plan_id)
    with (directory / "plan.json").open("xb") as out:
        out.write(encoded(plan))
    save(directory / "preflight.txt", summary.encode("utf-8"))
    emit(summary)
    emit("PLAN_ID=" + plan_id)
    emit("ACHIEVABLE=" + plan["achievable"])
    return plan


def load_plan(args, repo):
    plan = policy.validate_plan(policy.parse((args.directory / "plan.json").read_bytes()), rubrics())
    require(policy.digest(plan) == args.plan_id, "preflight plan changed")
    require(plan["head"] == args.head and plan["repository"] == repo, "wrong head or repository")
    return plan


def persist(directory, report):
    raw = encoded(report)
    text = display.render(report)
    save(directory / "report.txt", text.encode("utf-8"))
    save(directory / "report.json", raw)
    return text, sha(raw)


def finish(args, raw=None, transport_error=None):
    directory = args.directory
    require(policy.OID.fullmatch(args.head), "expected frozen head id")
    plan_id = args.plan_id if policy.SHA256.fullmatch(args.plan_id) else "unavailable"
    report = dict(schema=policy.SCHEMA, plan=None, plan_id=plan_id, workspace="unchecked",
                  evidence=None, evidence_decision=None, decision="ERROR", reviewers=[],
                  reasons=[], authorized=False, marker=None)
    writable = False
    success = False
    read_error = None
    try:
        input_error = None
        try:
            raw = bounded_input(raw)
        except ValueError as exc:
            input_error = str(exc)
        except OSError:
            read_error = "Could not read evidence input"
        except KeyboardInterrupt:
            read_error = "Evidence input interrupted"
        # Always check once, including missing/bad input and cancellation. Never
        # take a workspace result from the evidence or a previous invocation.
        guard_error = None
        try:
            status = helper("workspace-guard", "check", (directory / "snapshot").as_posix())
        except (OSError, ValueError) as exc:
            status = 2
            guard_error = str(exc)
        workspace = {0: "clean", 1: "changed"}.get(status, "unchecked")
        report["workspace"] = workspace
        repo = worktree(directory)
        writable = True
        plan = load_plan(args, repo)
        snapshot_error = None
        try:
            require(plan["snapshot"] == snapshot(directory, args.head), "workspace snapshot changed")
        except (OSError, ValueError) as exc:
            workspace = "unchecked"
            snapshot_error = str(exc)
        try:
            require(input_error is None, input_error)
            evidence = None
            if read_error is None:
                evidence = policy.parse(raw)
                if not isinstance(evidence, dict) or evidence.get("plan_id") != args.plan_id:
                    # Never archive unrelated client JSON as evidence for this run.
                    raise ValueError("missing or wrong plan_id for this run, policy or scope")
                # Only the local host supplies skipped rows, after the response size check.
                if isinstance(evidence.get("reviews"), list):
                    evidence["reviews"].extend(getattr(args, "_skipped_reviews", ()))
            report = policy.evaluate(plan, evidence, workspace)
        except ValueError as exc:
            report = policy.evaluate(plan, None, workspace)
            report["reasons"].insert(0, str(exc))

        for diagnostic in (guard_error, snapshot_error):
            if diagnostic:
                report["reasons"].append(safe_diagnostic(diagnostic))
        if transport_error or read_error:
            report["decision"] = "ERROR"
        if report["decision"] == "PASS":
            # Atomically replace each report file before invoking the existing writer.
            persist(directory, report)
            status = helper("write-marker", plan["base_ref"], ",".join(sorted(plan["required"])),
                            plan["base"], plan["head"], plan["run_id"], plan["profile"])
            require(status == 0, "marker writer refused this run")
            report.update(authorized=True, marker="PASS" if plan["profile"] == "full" else "STANDARD_PASS")
            text, checksum = persist(directory, report)
            emit(text)
            emit("REPORT_SHA256=" + checksum)
            success = True
    except (OSError, ValueError, RecursionError, KeyboardInterrupt) as exc:
        report.update(decision="ERROR", authorized=False, marker=None)
        report["reasons"].append(safe_diagnostic(str(exc)) or "Interrupted during finalization")
    finally:
        if not success:
            if read_error:
                report["reasons"].append(read_error)
            if transport_error:
                report["reasons"].append(safe_diagnostic(transport_error))
            try:
                revoked = helper("write-marker", "--revoke", args.head) == 0
            except (OSError, ValueError):
                revoked = False
            if not revoked:
                report["decision"] = "ERROR"
                report["reasons"].append("Revocation failed. An earlier PASS may still authorize a push.")
                print(report["reasons"][-1], file=sys.stderr)
    if success:
        return 0
    if not writable:
        emit(display.render(report))
        return 2
    text, checksum = persist(directory, report)
    emit(text)
    emit("REPORT_SHA256=" + checksum)
    return 1


def recompute(saved, plan_id, bundle=False):
    require(isinstance(saved, dict) and type(saved.get("schema")) is int and
            saved["schema"] == policy.SCHEMA, "incompatible report")
    plan = policy.validate_plan(saved.get("plan"), rubrics())
    require(policy.digest(plan) == plan_id == saved.get("plan_id"), "plan digest mismatch")
    require(saved.get("workspace") in ("clean", "changed", "unchecked"), "invalid workspace status")
    result = policy.evaluate(plan, saved.get("evidence"), saved["workspace"])
    if bundle:
        policy.fields(saved, "schema plan plan_id evidence workspace", "independent evidence")
        return result
    policy.fields(saved, "schema plan plan_id evidence workspace evidence_decision decision "
                  "reviewers reasons marker authorized", "historical report")
    require(isinstance(saved["reasons"], list) and all(isinstance(s, str) for s in saved["reasons"]),
            "invalid report reasons")
    require(result["decision"] == saved["evidence_decision"] and
            result["reviewers"] == saved["reviewers"],
            "report disagrees with recomputed evidence")
    expected_marker = "PASS" if plan["profile"] == "full" else "STANDARD_PASS"
    granted = saved.get("decision") == "PASS"
    # Local failures may add guard, parse or writer diagnostics.
    consistent = (saved["reasons"] == result["reasons"] if granted else
                  set(result["reasons"]) <= set(saved["reasons"]))
    require(consistent, "report reasons disagree with recomputed evidence")
    require(saved.get("decision") in (result["decision"], "ERROR") and
            saved.get("authorized") is granted and
            saved.get("marker") == (expected_marker if granted else None),
            "inconsistent historical publication status")
    return result


def observe(plan):
    """Observe this exact checkout and run. No equivalent-tip reuse or writes."""
    require(Path(git("rev-parse", "--show-toplevel")).resolve().as_posix() ==
            plan["repository"], "different repository")
    head = plan["head"]
    require(git("rev-parse", "--verify", "HEAD^{commit}") == head, "HEAD moved")
    require(git("rev-parse", "--verify", plan["base_ref"] + "^{commit}") ==
            plan["base"], "base moved since preflight")
    common = Path(git("rev-parse", "--git-common-dir"))
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    marker = common / "forgeward-gate-markers" / (branch + ".json")
    current = common / "forgeward-gate-runs" / head
    require(run_authority(current) == plan["run_id"],
            "gate run superseded")
    raw_marker = marker.read_bytes()
    manifest = policy.parse(raw_marker)
    expected = dict(schema=6, passed=True, branch=branch, reviewed_head=head,
                    run_id=plan["run_id"], base=plan["base_ref"],
                    fired=",".join(sorted(plan["required"])),
                    result="PASS" if plan["profile"] == "full" else "STANDARD_PASS")
    require(isinstance(manifest, dict) and all(
        type(manifest.get(k)) is type(v) and manifest[k] == v for k, v in expected.items()),
        "marker differs from authorized report")
    actual = subprocess.check_output(command_for("diff-hash") + [plan["base"], head],
                                     stdin=subprocess.DEVNULL).decode("ascii").strip()
    require(policy.SHA256.fullmatch(actual) and actual == manifest.get("diff_hash"),
            "marker diff mismatch")
    require(git("rev-parse", "--abbrev-ref", "HEAD") == branch and
            git("rev-parse", "--verify", "HEAD^{commit}") == head and
            git("rev-parse", "--verify", plan["base_ref"] + "^{commit}") == plan["base"],
            "checkout changed during observation")
    require(marker.read_bytes() == raw_marker, "marker changed during observation")
    require(run_authority(current) == plan["run_id"],
            "gate run superseded during observation")
    return manifest["result"]


def offline(args):
    """No Git, hook, artifact writes or authority. Require out-of-band pins."""
    raw = sys.stdin.buffer.read()
    require(sha(raw) == args.sha256, "report digest mismatch")
    saved = policy.parse(raw)
    result = recompute(saved, args.plan_id, args.action == "assess")
    if args.action == "assess":
        if args.json:
            sys.stdout.buffer.write(encoded(result))
        else:
            emit("Independent assessment only. No local marker issued.")
            emit(display.render(result))
        return 0 if result["decision"] == "PASS" else 1
    emit("Offline verification only. No local marker issued.")
    emit("Recomputed evidence decision — " + result["decision"])
    emit("Historical report follows. Current publication status is unknown.")
    emit(display.render(saved))
    return 0 if saved["authorized"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action")
    start = sub.add_parser("preflight", allow_abbrev=False)
    start.add_argument("directory", type=Path)
    for name in ("ref", "base", "head", "run", "profile"):
        start.add_argument(name)
    start.add_argument("--previous", type=Path)
    end = sub.add_parser("finish")
    end.add_argument("directory", type=Path)
    end.add_argument("head")
    end.add_argument("plan_id")
    extra = sub.add_parser("assure", allow_abbrev=False,
                           help="check supplemental evidence without issuing a marker")
    extra.add_argument("approval", type=Path)
    extra.add_argument("approval_sha256")
    extra.add_argument("--attestation", type=Path)
    extra.add_argument("--signature", type=Path)
    extra.add_argument("--json", action="store_true")
    for action in ("verify", "assess"):
        check = sub.add_parser(action)
        check.add_argument("plan_id")
        check.add_argument("sha256")
        if action == "assess":
            check.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not args.action:
        parser.error("expected preflight, finish, assess, verify or assure")
    try:
        if args.action == "assure":
            import forgeward_assurance
            return forgeward_assurance.run(args, sys.stdin.buffer.read(), sys.modules[__name__])
        return {"preflight": preflight, "finish": finish, "verify": offline, "assess": offline}[args.action](args)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError) as exc:
        # Keep diagnostics readable through native Windows stderr code pages.
        print("forgeward gate ERROR - {}".format(ascii(safe_diagnostic(str(exc)))), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
