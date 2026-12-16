"""Operator-run local gate. The client supplies data and never controls lifecycle commands."""

import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import forgeward_client as client

SPEC = importlib.util.spec_from_file_location("forgeward_gate", str(HERE / "forgeward-gate.py"))
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)
policy = gate.policy
require = policy.require


def capture(helper, *args):
    return subprocess.check_output(gate.command_for(helper) + list(args), stdin=subprocess.DEVNULL)


def freeze(profile):
    root = Path(gate.git("rev-parse", "--show-toplevel")).resolve()
    require(root not in HERE.parents, "run the trusted host from outside the reviewed checkout")
    os.chdir(str(root))
    ref = capture("detect-base").decode().rstrip("\n")
    require(ref and not ref.startswith("-") and "\n" not in ref, "invalid detected base")
    base = gate.git("rev-parse", "--verify", ref + "^{commit}")
    head = gate.git("rev-parse", "--verify", "HEAD^{commit}")
    require(policy.OID.fullmatch(base) and policy.OID.fullmatch(head), "invalid frozen commit")
    changed = gate.git("diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
                       "--name-only", base + "..." + head, "--")
    require(changed, "nothing to gate, no run started")
    gate.emit("Frozen {} review — {}".format(profile, base + "..." + head))
    return dict(repository=root.as_posix(), base_ref=ref, base=base, head=head, profile=profile)


def start(scope, previous):
    head = scope["head"]
    result = capture("write-marker", "--revoke", head).splitlines()
    require(result and result[-1].startswith(b"RUN_ID="), "missing initial revocation receipt")
    run = result[-1][len("RUN_ID="):].decode("ascii")
    require(policy.OID.fullmatch(run), "invalid initial revocation receipt")
    root = capture("artifact-dir").decode().rstrip("\n")
    if os.name == "nt":
        root = subprocess.check_output(["cygpath", "-am", root]).decode().strip()
    gate.worktree(Path(root))
    directory = Path(tempfile.mkdtemp(prefix="run.", dir=root)).resolve()
    gate.worktree(directory)
    gate.emit("RUN_DIR=" + directory.as_posix())
    args = argparse.Namespace(directory=directory, ref=scope["base_ref"], base=scope["base"],
                              head=head, profile=scope["profile"], run=run, previous=previous,
                              plan_id="unavailable")
    baseline = capture("workspace-guard", "snapshot", head)
    with (directory / "snapshot").open("xb") as out:
        out.write(baseline)
    return args, gate.sha(baseline)


def checked_text(value, label, limit, empty=False):
    value = policy.string(value, label, empty=empty)
    require(len(value.encode("utf-8")) <= limit, "invalid " + label)
    return value


def classify(runtime, scope, operator):
    status, raw = client.call(runtime, "scope", scope)
    if status:
        raise ValueError("{} scope exchange failed".format(runtime))
    request = policy.parse(raw)
    policy.fields(request, "code tests skip targeted capabilities notes catalog", "client scope")
    notes = checked_text(request.pop("notes"), "scope notes", 16 * 1024, empty=True)
    catalog = request.pop("catalog")
    if runtime == "codex":
        try:
            models = policy._codex.read_catalog(io.StringIO(
                checked_text(catalog, "live model catalog", 64 * 1024)))
            choice = policy._codex.resolve(operator[0], operator[1], models)
            model, reason = choice["model"], choice["reason"]
        except ValueError as exc:
            model, reason = None, str(exc)
        reason = checked_text(reason, "model selection diagnostic", 16 * 1024)
    else:
        require(catalog is None, "unexpected model catalog")
        model, reason = "sonnet", "native Claude agent frontmatter"
    request.update(runtime=runtime, model=model, selection=reason)
    return request, notes


def unstarted(name, reason):
    return dict(reviewer=name, agent_id=None, state="not-started", reason=reason, output="")


def undispatched(plan, outcome, reason):
    return gate.encoded(dict(schema=policy.SCHEMA, plan_id=policy.digest(plan),
                             outcome=outcome, reason=reason, receipts={}, reviews=[
                                 unstarted(name, reason) for name in plan["required"]]))


def collect(args, baseline, scope, runtime, operator, partial):
    # A failed scope has no trustworthy skip observations. Never dispatch
    # reviewers on the conservative fallback plan.
    stopped = None
    try:
        request, notes = classify(runtime, scope, operator)
        policy.make_plan(dict(scope, run_id=args.run, snapshot=baseline), request, gate.rubrics())
    except (OSError, ValueError, KeyboardInterrupt) as exc:
        cancelled = isinstance(exc, KeyboardInterrupt)
        reason = "Scope cancelled" if cancelled else "Scope unavailable — " + str(exc)
        stopped = ("cancelled" if cancelled else "launch-failed", reason)
        request = dict(runtime=runtime, model=None if runtime == "codex" else "sonnet",
                       selection=reason, code="unknown", tests="unknown", skip={}, targeted=[],
                       capabilities={"launch": dict(state="unavailable", reason=reason)})
        notes = "Scope unknown. No reviewers dispatched."
    plan = gate.prepare(args, gate.encoded(request))
    require(plan["snapshot"] == baseline, "scope changed workspace baseline")
    args.plan_id = policy.digest(plan)
    gate.save(args.directory / "scope.json", gate.encoded(dict(notes=notes)))
    gate.emit("Scope disclosures — " + gate.display._display(notes))
    if stopped:
        return undispatched(plan, *stopped), None
    if plan["requested"]["model"] is None:
        return undispatched(plan, "launch-failed", request["selection"]), None
    denied = {k for k, v in plan["capabilities"].items() if v["state"] == "unavailable"}
    required = {name: ids for name, ids in plan["required"].items()
                if not denied.intersection(ids)}
    if denied and (not partial or not required or denied.intersection({"launch", "read"})):
        return undispatched(plan, "finished", "Mandatory capability unavailable"), None
    payload = dict(scope, required=required, requested=plan["requested"],
                   plan_id=args.plan_id, notes=notes)
    gate.emit("Collecting read-only reviews — " + ", ".join(sorted(required)))
    status, raw = client.call(runtime, "review", payload)
    error = None
    if status:
        # Keep valid, plan-bound findings for diagnosis even on a failed transport.
        error = "{} review exchange failed. Reviewer stops unconfirmed.".format(runtime)
    if len(required) < len(plan["required"]) and len(raw) <= client.RESPONSE_LIMIT:
        try:
            data = policy.parse(raw)
        except ValueError:
            return raw, error
        if isinstance(data, dict) and isinstance(data.get("reviews"), list):
            for name in sorted(set(plan["required"]) - set(required)):
                missing = denied.intersection(plan["required"][name])
                reason = "Unavailable — " + ", ".join(sorted(missing))
                data["reviews"].append(unstarted(name, reason))
            text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            raw = text.encode("utf-8", errors="backslashreplace")
    return raw, error


def run(runtime, profile="standard", previous=None, reviewers=None, partial=False):
    require(runtime == "codex" or reviewers is None, "reviewer overrides require Codex")
    operator = policy._codex.read_policy(reviewers if reviewers is not None else "{}")
    previous = previous.resolve() if previous else None
    scope = freeze(profile)
    args, baseline = start(scope, previous)
    raw, error = b"", None
    try:
        raw, error = collect(args, baseline, scope, runtime, operator, partial)
    except KeyboardInterrupt:
        gate.emit("Client interrupted. Reviewer stops unconfirmed.")
        raw = gate.encoded(dict(schema=policy.SCHEMA, plan_id=args.plan_id, outcome="cancelled",
                                reason="Interrupted. Reviewer stops unconfirmed.", receipts={}, reviews=[]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError,
            subprocess.SubprocessError) as exc:
        error = "Host collection failed — " + str(exc)
    finally:
        # Even an unexpected exception after the snapshot must close without credit.
        status = gate.finish(args, raw, error)
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("runtime", choices=("codex", "claude"))
    parser.add_argument("--profile", choices=("standard", "full"), action="append")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--reviewers", help="explicit Codex model policy as JSON")
    parser.add_argument("--partial", action="store_true", help="review permitted axes despite known gaps")
    args = parser.parse_args()
    if args.profile and len(args.profile) != 1:
        parser.error("select the gate profile exactly once")
    args.profile = args.profile[0] if args.profile else "standard"
    try:
        return run(**vars(args))
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print("Forgeward host stopped without certification - " + ascii(str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
