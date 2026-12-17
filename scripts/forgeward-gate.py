"""Local gate adapter. Run the installed file with python3 -I -S -B."""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

# Only import bundled code. In particular do not search the reviewed checkout.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import forgeward_policy as policy
import forgeward_report as display

require = policy.require
MAX_INPUT_BYTES = 1024 * 1024
LEDGER = "forgeward-gate-ledger"
PREFLIGHTS = "forgeward-gate-preflights"
SUPERSEDED = "previous run superseded"
ENTRY = "schema state branch repository base_ref base head run_id profile plan_id engine"
STARTED = ENTRY + " superseded"
FINISHED = ENTRY + " report_sha256 report_path decision finished_at closing_run_id"
UNTRUSTED = "previous report untrusted — "
INVALID_ENTRY = UNTRUSTED + "branch ledger entry invalid"
UNFINISHED = "the last gate run on this branch did not finish"
FIRST = "no earlier gate run on this branch"
HISTORICAL = policy.HISTORICAL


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


def helper_output(name, *args):
    """Like helper(), and also return the helper's stdout."""
    proc = subprocess.run(command_for(name) + list(args), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE)
    return proc.returncode, proc.stdout


def closing_id(output):
    lines = output.splitlines()
    if not lines or not lines[-1].startswith(b"RUN_ID="):
        return None
    value = lines[-1][len(b"RUN_ID="):].decode("ascii", "replace")
    return value if policy.OID.fullmatch(value) else None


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


def regular(path):
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def engine_digest():
    """One record per listed file, sorted by relative path. Not recursive."""
    root = HERE.parent
    listed = {"skills/gate/SKILL.md", "docs/gate-evidence.md"}
    for folder in ("scripts", "rules"):
        if (root / folder).is_dir():
            listed.update(folder + "/" + p.name for p in (root / folder).iterdir() if regular(p))
    digest = hashlib.sha256()
    for name in sorted(listed):
        path = root / name
        digest.update(os.fsencode(name) + b"\0")
        if regular(path):
            data = path.read_bytes()
            digest.update(str(len(data)).encode("ascii") + b"\0" + data)
        else:
            digest.update(b"-1\0")
    return digest.hexdigest()


def common_dir():
    return Path(git("rev-parse", "--git-common-dir")).resolve()


def ledger_location():
    """The branch ledger file and branch name, or (None, why) for no ledger."""
    try:
        branch = git("symbolic-ref", "--quiet", "--short", "HEAD")
    except ValueError:
        return None, "detached HEAD"
    return ledger_path(branch)


def ledger_path(branch):
    """The ledger file of a named branch, or (None, why) for a name that cannot have one."""
    try:
        require(git("check-ref-format", "--branch", branch) == branch, "unusable branch name")
    except ValueError:
        return None, "unusable branch name"
    directory = common_dir() / LEDGER
    path = directory / (branch + ".json")
    if directory.resolve() not in path.resolve().parents:
        return None, "unusable branch name"
    return path, branch


def read_entry(raw, branch):
    """A validated ledger entry, or a refusal for an entry that cannot be used."""
    try:
        entry = policy.parse(raw)
    except ValueError:
        return None, INVALID_ENTRY
    if not isinstance(entry, dict) or entry.get("state") not in ("started", "finished"):
        return None, INVALID_ENTRY
    try:
        policy.fields(entry, STARTED if entry["state"] == "started" else FINISHED, "ledger entry")
        require(type(entry["schema"]) is int and entry["schema"] == 1 and entry["branch"] == branch,
                "invalid ledger entry")
        for key in ("repository", "base_ref", "profile"):
            policy.string(entry[key], key)
        for key in ("base", "head", "run_id"):
            require(isinstance(entry[key], str) and policy.OID.fullmatch(entry[key]), "invalid " + key)
        for key in ("plan_id", "engine"):
            require(isinstance(entry[key], str) and policy.SHA256.fullmatch(entry[key]), "invalid " + key)
        if entry["state"] == "finished":
            require(isinstance(entry["report_sha256"], str) and
                    policy.SHA256.fullmatch(entry["report_sha256"]), "invalid report digest")
            require(isinstance(entry["report_path"], str) and Path(entry["report_path"]).is_absolute(),
                    "invalid report path")
            policy.string(entry["decision"], "decision")
            # Below 2**32 every supported platform can still display the time.
            require(type(entry["finished_at"]) is int and 0 <= entry["finished_at"] < 2 ** 32,
                    "invalid finish time")
            closing = entry["closing_run_id"]
            require(closing is None or isinstance(closing, str) and policy.OID.fullmatch(closing),
                    "invalid closing run id")
    except ValueError:
        return None, INVALID_ENTRY
    if entry["state"] == "started":
        return None, UNFINISHED
    return entry, None


def started_entry(plan, branch, engine, superseded):
    return dict(schema=1, state="started", branch=branch, repository=plan["repository"],
                base_ref=plan["base_ref"], base=plan["base"], head=plan["head"], run_id=plan["run_id"],
                profile=plan["profile"], plan_id=policy.digest(plan), engine=engine,
                superseded=superseded)


def holds_started(path, branch, plan, directory):
    """The ledger's started entry if it still holds the exact bytes this run's preflight wrote."""
    try:
        raw = path.read_bytes()
        written = (directory / "ledger.json").read_bytes()
        entry = policy.parse(raw)
    except (OSError, ValueError):
        return None
    # The private copy binds the nested superseded entry, which the plan cannot.
    if raw != written or not isinstance(entry, dict) or "superseded" not in entry or \
            not isinstance(entry.get("engine"), str):
        return None
    reuse = plan.get("reuse")
    engine = reuse["inputs"]["engine"] if reuse else entry["engine"]
    expected = encoded(started_entry(plan, branch, engine, entry["superseded"]))
    return entry if raw == expected else None


def uncommitted():
    """Whether a tracked path differs from HEAD, or Git cannot say.

    As in the workspace guard, an entry flagged assume-unchanged or skip-worktree that is
    present in the worktree counts: git status does not show it.
    """
    try:
        if git("--no-optional-locks", "status", "--porcelain", "--untracked-files=no",
               "--ignore-submodules=none"):
            return True
        top = git("rev-parse", "--show-toplevel")
        listed = subprocess.check_output(["git", "ls-files", "-v", "-z"], cwd=top, stdin=subprocess.DEVNULL)
    except (ValueError, OSError, subprocess.CalledProcessError):
        return True
    for record in listed.split(b"\0"):
        tag = record[:1]
        if record[1:2] == b" " and (tag.islower() or tag == b"S") and \
                os.path.lexists(os.path.join(os.fsencode(top), record[2:])):
            return True
    return False


def last_preflight(commit):
    """The run id of the last preflight on a commit: "" for none, None when unreadable."""
    try:
        return run_authority(common_dir() / PREFLIGHTS / commit)
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError):
        return None


def unsuperseded(previous, head, own):
    """No other run preflighted on the previous run's commit or on this one since it.

    The run file cannot answer this on the same commit: this run's own revoke has just
    replaced it. `own` is None at preflight, before this run records itself.
    """
    if previous["head"] == head:
        return last_preflight(head) == (own or previous["run_id"])
    return last_preflight(previous["head"]) == previous["run_id"] and last_preflight(head) == (own or "")


def is_ancestor(older, newer):
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def merge_base(*oids):
    try:
        return git("merge-base", *oids)
    except ValueError:
        return None


def delta(old, new):
    """Changed paths between two commits, each classified. Refuse on an unsafe path."""
    try:
        raw = subprocess.check_output(
            ["git", "-c", "diff.relative=false", "diff", "--raw", "-z", "--no-renames", "--no-ext-diff",
             "--ignore-submodules=none", old, new, "--"], stdin=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        raise ValueError("could not read frozen Git scope") from None
    tokens = raw.split(b"\0")
    entries = []
    unbounded = None
    for header, name in zip(tokens[0::2], tokens[1::2]):
        old_mode, new_mode, _, _, status = header[1:].decode("ascii").split(" ")
        try:
            path = name.decode("utf-8")
            require(policy.safe_text(path) and path.strip(), "unsafe path")
        except (UnicodeError, ValueError):
            unbounded = unbounded or "a path that cannot be shown safely"
            continue
        kind = policy.impact(path, old_mode, new_mode)
        entries.append(dict(status=status, old_mode=old_mode, new_mode=new_mode, path=path, **{"class": kind}))
        if kind == "unknown":
            unbounded = unbounded or path
    return entries, unbounded


def summary(saved, entry):
    old = saved["plan"]
    grouped = {}
    for row in saved["reviewers"]:
        grouped.setdefault(row["reviewer"], []).append(row)
    rows = {}
    for name, found in grouped.items():
        checks = old["required"][name]
        rows[name] = dict(
            complete_pass=all(row["complete_pass"] for row in found),
            reused=any("reused" in row for row in found), state=found[0]["state"],
            verdict=found[0]["verdict"], checks=checks, rubric=old["rubrics"][name],
            capabilities={key: old["capabilities"][key]["state"] for key in checks + ["launch", "read"]})
    return dict(report_sha256=entry["report_sha256"], plan_id=entry["plan_id"], run_id=entry["run_id"],
                head=entry["head"], base=old["base"], base_ref=old["base_ref"],
                repository=old["repository"], profile=old["profile"],
                requested=dict(old["requested"], runtime=old["request"]["runtime"]),
                engine=entry["engine"], finished_at=entry["finished_at"], workspace=saved["workspace"],
                rows=rows)


def live_checks(mode, scope, runtime, entry, data, now):
    """Live checks 4 to 11 against a finished ledger entry and the report bytes it names.

    Return the reuse inputs and, when the report is trusted to the ledger digest and from
    this repository and runtime, the parsed report so negative hints can be carried.
    """
    inputs = dict(mode=mode, refusal=None, engine=engine_digest(), previous=None, delta=[])
    carry = None

    def refuse(reason):
        inputs["refusal"] = reason
        return inputs, carry

    if data is None:
        return refuse(UNTRUSTED + "report unreadable")
    if sha(data) != entry["report_sha256"]:
        return refuse(UNTRUSTED + "digest differs from the branch ledger")
    try:
        saved = policy.parse(data)
        old = saved["plan"]
        require(isinstance(old, dict) and isinstance(old.get("request"), dict), "invalid report")
    except (ValueError, KeyError, TypeError):
        return refuse("previous report fails recomputation")
    if old.get("repository") != scope["repository"]:
        return refuse("previous report is from another repository")
    if old["request"].get("runtime") != runtime:
        return refuse("previous report is from another runtime")
    carry = saved
    if "reusable" not in saved:
        return refuse("previous report offers nothing to reuse")
    try:
        versions = old.get("rubrics")
        versions = versions if isinstance(versions, dict) else {}
        own = policy.validate_plan(old, versions)
        plan_id = policy.digest(own)
        require(plan_id == saved.get("plan_id"), "plan digest mismatch")
        policy.fields(saved, policy.report_fields(own), "historical report")
        policy.check_reusable(own, plan_id, saved["reusable"], saved["reviewers"])
        if saved["evidence"] is not None:
            recompute(saved, plan_id, versions=versions)
        previous = summary(saved, entry)
        policy.check_previous(previous)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return refuse("previous report fails recomputation")
    if (old["run_id"], old["head"], saved["plan_id"]) != (entry["run_id"], entry["head"], entry["plan_id"]):
        return refuse(UNTRUSTED + "it does not match the branch ledger")
    inputs["previous"] = previous
    previous_head, head = entry["head"], scope["head"]
    if previous_head != head:
        try:
            holder = run_authority(common_dir() / "forgeward-gate-runs" / previous_head)
        except (OSError, UnicodeError):
            holder = None
        # After a PASS the run file keeps the run's id; a non-PASS finish revokes it to closing_run_id.
        if holder is None or holder not in (entry["run_id"], entry["closing_run_id"]):
            return refuse("previous run superseded")
    if uncommitted():
        return refuse("uncommitted changes")
    if not is_ancestor(previous_head, head):
        return refuse("history rewritten")
    before, now_base = merge_base(scope["base"], previous_head), merge_base(scope["base"], head)
    if before is None or before != now_base:
        return refuse("base merged into the branch")
    age = now - entry["finished_at"]
    if age < 0:
        return refuse("previous result stale — finished in the future")
    if age > policy.REUSE_TTL_SECONDS:
        return refuse("previous result stale — older than 24 hours")
    try:
        inputs["delta"], unbounded = delta(previous_head, head)
    except ValueError:
        return refuse("uncertainty cannot be bounded: the delta could not be read")
    if unbounded:
        return refuse("uncertainty cannot be bounded: " + unbounded)
    return inputs, carry


def assess(mode, scope, request, location, explicit):
    """Preflight reuse inputs, the trusted report bytes, and a report to carry hints from."""
    if mode == "fresh":
        return dict(mode=mode, refusal=policy.FRESH, engine=engine_digest(), previous=None, delta=[]), None, None
    path, branch = location

    def refuse(reason):
        return dict(mode=mode, refusal=reason, engine=engine_digest(), previous=None, delta=[]), None, None

    if path is None:
        return refuse("no branch ledger — " + branch)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return refuse(FIRST)
    except OSError:
        return refuse(INVALID_ENTRY)
    entry, problem = read_entry(raw, branch)
    if problem:
        return refuse(problem)
    try:
        data = (Path(explicit) if mode == "path" else Path(entry["report_path"])).read_bytes()
    except (OSError, ValueError):
        data = None
    inputs, carry = live_checks(mode, scope, request["runtime"], entry, data, int(time.time()))
    return inputs, data if inputs["previous"] is not None else None, carry


def snapshot(directory, head):
    path = directory / "snapshot"
    require(path.is_file() and not path.is_symlink(), "missing private snapshot")
    data = path.read_bytes()
    require(data.startswith(("forgeward-workspace-guard v2 " + head + "\n").encode("ascii")),
            "snapshot does not match frozen head")
    return sha(data)


def carry_limits(request, scope, previous, report=None):
    # Negative hints only. New explicit observations take precedence.
    if report is None:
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
    # A lane denial (security or the advisory lookup) is carried only to an auto run, only from
    # the same model, and only when the earlier reviewer named it itself. --full never honours
    # one: it is the retry.
    honoured = scope["profile"] == "auto" and old["request"].get("model") == request["model"]

    def remember(key, observation):
        if key in policy.LANE and not honoured:
            return
        if request["capabilities"].get(key, {}).get("state", "unknown") == "unknown":
            request["capabilities"][key] = observation

    for key, obs in old["capabilities"].items():
        if key in ids and obs["state"] == "unavailable":
            remember(key, obs)
    for row in report["reviewers"]:
        if row["state"] == "unavailable":
            if row["reviewer"] == "security" and not policy.creditable_refusal(row):
                continue
            missing = set(old["required"][row["reviewer"]]) - set(row["completed"])
            for key in missing.intersection(required.get(row["reviewer"], [])):
                if key == policy.ADVISORIES and not policy.advisories_refusal(row):
                    continue
                remember(
                    key, dict(state="unavailable", reason="Previous run — " + " ".join(row["reasons"])))


def run_authority(path):
    # The writer and both hooks read just the first line, without trimming.
    return path.read_bytes().split(b"\n", 1)[0].decode("ascii")


def preflight(args):
    prepare(args, None)
    return 0


def stopped_before_review(report):
    """A run stopped before review, or one whose outcome was withheld with its evidence.

    Its launch denial may be the host's own scope failure, so it passes on none.
    """
    evidence = report.get("evidence")
    return not isinstance(evidence, dict) or evidence.get("outcome") in ("launch-failed", "cancelled")


def launch_lines(plan):
    names = sorted(plan["required"])
    reused = policy.reused_names(plan)
    skipped = policy.skipped_names(plan)
    return ["LAUNCH=" + ",".join(n for n in names if n not in reused and n not in skipped),
            "REUSE=" + ",".join(n for n in names if n in reused)]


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
    previous = getattr(args, "previous", None)
    fresh = getattr(args, "fresh", False)
    require(not (fresh and previous), "--fresh and --previous are mutually exclusive")
    mode = "fresh" if fresh else None if not previous else "last" if previous == "last" else "path"
    if mode == "path":
        require(Path(previous).is_absolute(), "--previous PATH must be absolute")
        carry_limits(request, scope, Path(previous))
        plan = policy.make_plan(scope, request, versions)
    location = ledger_location()
    data = None
    if mode:
        inputs, data, carry = assess(mode, scope, request, location, previous)
        if inputs["refusal"] is None and not unsuperseded(inputs["previous"], args.head, None):
            inputs = dict(inputs, refusal=SUPERSEDED, previous=None, delta=[])
            data = None
        if mode == "last" and carry is not None and not stopped_before_review(carry):
            # Hints come only from a ledger-matched report of this repository and runtime.
            carried = copy.deepcopy(request)
            try:
                carry_limits(carried, scope, None, carry)
                # A carried reason that no longer fits a request drops the hints, never the run.
                policy.make_plan(scope, carried, versions, inputs)
                request.clear()
                request.update(carried)
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        plan = policy.make_plan(scope, request, versions, inputs)
    plan_id = policy.digest(plan)
    summary = display.preflight(plan, plan_id)
    if data is not None:
        with (directory / "previous.json").open("xb") as out:
            out.write(data)
    with (directory / "plan.json").open("xb") as out:
        out.write(encoded(plan))
    save(directory / "preflight.txt", summary.encode("utf-8"))
    # Any later run that reviews this commit, from any branch, supersedes reuse on it.
    record = common_dir() / PREFLIGHTS / args.head
    record.parent.mkdir(parents=True, exist_ok=True)
    save(record, (args.run + "\n").encode("ascii"))
    path, branch = location
    if path is not None:
        # Without this entry an interrupted run would leave an older finished entry current.
        try:
            superseded = policy.parse(path.read_bytes())
        except (OSError, ValueError):
            superseded = None
        # Only a finished entry can back reuse, so an interrupted run's entry is not nested.
        if not (isinstance(superseded, dict) and superseded.get("state") == "finished"):
            superseded = None
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = plan["reuse"]["inputs"]["engine"] if mode else engine_digest()
        started = encoded(started_entry(plan, branch, engine, superseded))
        with (directory / "ledger.json").open("xb") as out:
            out.write(started)
        save(path, started)
    emit(summary)
    emit("PLAN_ID=" + plan_id)
    emit("ACHIEVABLE=" + plan["achievable"])
    for line in launch_lines(plan):
        emit(line)
    return plan


def load_plan(args, repo):
    plan = policy.validate_plan(policy.parse((args.directory / "plan.json").read_bytes()), rubrics())
    require(policy.digest(plan) == args.plan_id, "preflight plan changed")
    require(plan["head"] == args.head and plan["repository"] == repo, "wrong head or repository")
    return plan


def verify_reuse(directory, plan):
    """Re-establish every reuse decision independently, then return the reused entries."""
    inputs = plan["reuse"]["inputs"]
    path, branch = ledger_location()
    require(path is not None, "no branch ledger — " + branch)
    started = holds_started(path, branch, plan, directory)
    require(started is not None, "the branch ledger no longer holds this run's started entry")
    entry, problem = read_entry(encoded(started["superseded"]), branch)
    require(problem is None, "the superseded ledger entry is not a finished run")
    data = (directory / "previous.json").read_bytes()
    require(sha(data) == inputs["previous"]["report_sha256"] == entry["report_sha256"],
            "the previous report copy changed")
    require(git("rev-parse", "--verify", "HEAD^{commit}") == plan["head"], "HEAD moved")
    require(git("rev-parse", "--verify", plan["base_ref"] + "^{commit}") == plan["base"],
            "base moved since preflight")
    scope = {k: plan[k] for k in "repository base_ref base head run_id profile snapshot".split()}
    live, _ = live_checks(inputs["mode"], scope, plan["request"]["runtime"], entry, data, int(time.time()))
    require(live["refusal"] is None, str(live["refusal"]))
    require(unsuperseded(inputs["previous"], plan["head"], plan["run_id"]), SUPERSEDED)
    require(live["delta"] == inputs["delta"], "the delta changed")
    require(live == inputs, "the reuse inputs changed")
    rederived = policy.make_plan(scope, plan["request"], plan["rubrics"], live)
    require(rederived["reuse"]["decisions"] == plan["reuse"]["decisions"], "the decisions changed")
    stored = {e["reviewer"]: e for e in policy.parse(data)["reusable"]}
    origin = dict(report_sha256=entry["report_sha256"], plan_id=entry["plan_id"],
                  run_id=entry["run_id"], head=entry["head"], reviewed_at=entry["finished_at"])
    items = []
    for name in sorted(policy.reused_names(plan)):
        require(name in stored, "no reusable result for " + name)
        items.append(dict(origin=origin, receipt=stored[name]["receipt"], review=stored[name]["review"]))
    return items


def names_reused(evidence, names):
    """Whether client evidence carries a receipt or review for a reviewer the plan reuses."""
    receipts = evidence.get("receipts")
    reviews = evidence.get("reviews")
    named = set(receipts) if isinstance(receipts, dict) else set()
    if isinstance(reviews, list):
        # Only names; evaluate() diagnoses any other shape.
        named.update(review["reviewer"] for review in reviews
                     if isinstance(review, dict) and isinstance(review.get("reviewer"), str))
    return bool(named & names)


def close_ledger(plan, directory, checksum, decision, closing, workspace):
    """Record a finished run, only over this run's exact started entry."""
    # The branch preflight recorded, never the one checked out now. No copy means preflight
    # wrote no ledger entry, so there is nothing of this run's to close.
    try:
        recorded = policy.parse((directory / "ledger.json").read_bytes())
    except FileNotFoundError:
        return None
    require(isinstance(recorded, dict) and isinstance(recorded.get("branch"), str), "invalid ledger copy")
    path, branch = ledger_path(recorded["branch"])
    if path is None:
        return branch

    def unfinished(problem):
        # No lock: leave an unfinished entry, so the next run reuses nothing rather than
        # trusting whichever finished entry survived the overlap.
        reuse = plan.get("reuse")
        engine = reuse["inputs"]["engine"] if reuse else engine_digest()
        save(path, encoded(started_entry(plan, branch, engine, None)))
        return problem

    started = holds_started(path, branch, plan, directory)
    if started is None:
        return unfinished("the branch ledger no longer holds this run's started entry")
    # The workspace check sees only what changed during review, not a checkout already dirty.
    # A changed workspace already makes the entry unusable, with a more precise reason.
    if workspace == "clean" and uncommitted():
        return unfinished("uncommitted changes in the checkout")
    entry = {k: v for k, v in started.items() if k != "superseded"}
    entry.update(state="finished", report_sha256=checksum, report_path=(directory / "report.json").as_posix(),
                 decision=decision, finished_at=int(time.time()), closing_run_id=closing)
    save(path, encoded(entry))
    # A newer run on this commit records its run id before it touches the ledger, so if
    # one started before the save above, its entry may have just been overwritten.
    try:
        holder = run_authority(common_dir() / "forgeward-gate-runs" / plan["head"])
    except (OSError, UnicodeError):
        holder = None
    if holder is None or holder not in (plan["run_id"], closing):
        return unfinished("a newer gate run started on this commit before this run was recorded")
    return None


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
    plan = None
    closing = None
    client_reused = False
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
                if plan.get("reuse") is not None and "reused" in evidence:
                    # Only the finalizer supplies reused results. Void the client's key and
                    # insert none, so the envelope is malformed but its reviews still count.
                    evidence["reused"] = None
                    client_reused = True
            reuse_error = None
            if evidence is not None and policy.reused_names(plan) and not client_reused and \
                    not names_reused(evidence, policy.reused_names(plan)):
                # Verify before inserting anything. A failure inserts no reused entry.
                try:
                    evidence["reused"] = verify_reuse(directory, plan)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
                    reuse_error = "reuse verification failed — " + safe_diagnostic(str(exc))
            report = policy.evaluate(plan, evidence, workspace)
            if client_reused:
                report["reasons"].append("client-supplied reused evidence")
            if reuse_error:
                report["reasons"].append(reuse_error)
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
            tier, credited = policy.marker_tier(plan, report.get("security"), report.get("advisories"))
            fired = sorted(plan["required"])
            if credited in ("refused", "known-unavailable"):
                # The fallback marker is a standard one: it never claims the review it lacks.
                fired = [name for name in fired if name != "security"]
            status = helper("write-marker", plan["base_ref"], ",".join(fired),
                            plan["base"], plan["head"], plan["run_id"], tier,
                            *([credited] if tier == "standard" and credited else []))
            require(status == 0, "marker writer refused this run")
            report.update(authorized=True, marker="PASS" if tier == "full" else "STANDARD_PASS")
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
                status, output = helper_output("write-marker", "--revoke", args.head)
                revoked = status == 0
                closing = closing_id(output) if revoked else None
            except (OSError, ValueError):
                revoked = False
            if not revoked:
                report["decision"] = "ERROR"
                report["reasons"].append("Revocation failed. An earlier PASS may still authorize a push.")
                print(report["reasons"][-1], file=sys.stderr)
    if success:
        # A PASS report's reasons are pinned by recompute(), so a ledger problem goes to stderr.
        problem = ledger_finish(plan, directory, checksum, "PASS", None, report["workspace"])
        if problem:
            print("Branch ledger not updated — " + problem, file=sys.stderr)
        return 0
    if not writable:
        emit(display.render(report))
        return 2
    text, checksum = persist(directory, report)
    emit(text)
    emit("REPORT_SHA256=" + checksum)
    # Kept out of the report, so a run without reuse flags writes 0.42.1's bytes.
    problem = ("plan unavailable" if plan is None else
               ledger_finish(plan, directory, checksum, report["decision"], closing, report["workspace"]))
    if problem:
        print("Branch ledger not updated — " + problem, file=sys.stderr)
    return 1


def ledger_finish(plan, directory, checksum, decision, closing, workspace):
    try:
        return close_ledger(plan, directory, checksum, decision, closing, workspace)
    except (OSError, ValueError) as exc:
        return safe_diagnostic(str(exc))


def recompute(saved, plan_id, bundle=False, versions=None):
    require(isinstance(saved, dict) and type(saved.get("schema")) is int and
            saved["schema"] == policy.SCHEMA, "incompatible report")
    plan = policy.validate_plan(saved.get("plan"), rubrics() if versions is None else versions)
    require(policy.digest(plan) == plan_id == saved.get("plan_id"), "plan digest mismatch")
    require(saved.get("workspace") in ("clean", "changed", "unchecked"), "invalid workspace status")
    result = policy.evaluate(plan, saved.get("evidence"), saved["workspace"])
    if bundle:
        policy.fields(saved, "schema plan plan_id evidence workspace", "independent evidence")
        # A reused result is the earlier local run's verdict, never an independent one.
        evidence = saved["evidence"]
        require(not (isinstance(evidence, dict) and "reused" in evidence),
                "independent evidence cannot carry reused results")
        return result
    reuse = plan.get("reuse") is not None
    policy.fields(saved, policy.report_fields(plan), "historical report")
    require(isinstance(saved["reasons"], list) and all(isinstance(s, str) for s in saved["reasons"]),
            "invalid report reasons")
    require(result["decision"] == saved["evidence_decision"] and
            result["reviewers"] == saved["reviewers"],
            "report disagrees with recomputed evidence")
    if reuse:
        policy.check_reusable(plan, plan_id, saved["reusable"], saved["reviewers"])
        require(result["reusable"] == saved["reusable"], "report disagrees with recomputed evidence")
    if plan["profile"] == "auto":
        require(result["security"] == saved["security"] and
                result.get("advisories") == saved.get("advisories"),
                "report disagrees with recomputed evidence")
    granted = saved.get("decision") == "PASS"
    expected_marker = None
    # An auto report has a credited tier only when it was granted.
    if granted or plan["profile"] != "auto":
        expected_marker = ("PASS" if policy.marker_tier(
            plan, result.get("security"), result.get("advisories"))[0] == "full" else "STANDARD_PASS")
    # Local failures may add guard, parse or writer diagnostics.
    consistent = (saved["reasons"] == result["reasons"] if granted else
                  set(result["reasons"]) <= set(saved["reasons"]))
    require(consistent, "report reasons disagree with recomputed evidence")
    require(saved.get("decision") in (result["decision"], "ERROR") and
            saved.get("authorized") is granted and
            saved.get("marker") == (expected_marker if granted else None),
            "inconsistent historical publication status")
    return result


def observe(plan, security=None, advisories=None):
    """Observe this exact checkout and run. No equivalent-tip reuse or writes.

    An auto plan needs the recomputed report's lane outcomes: they alone decide the
    tier, and the marker's advisory field must name the same status.
    """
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
    fired = sorted(plan["required"])
    tier = plan["profile"]
    extra = {}
    if tier == "auto":
        tier, status = policy.marker_tier(plan, security, advisories)
        extra["security"] = status
        if status != "passed":
            fired = [name for name in fired if name != "security"]
    expected = dict(schema=6, passed=True, branch=branch, reviewed_head=head,
                    run_id=plan["run_id"], base=plan["base_ref"],
                    fired=",".join(fired),
                    result="PASS" if tier == "full" else "STANDARD_PASS", **extra)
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


def previous_report(value):
    if value == "last":
        return value
    if not Path(value).is_absolute():
        raise argparse.ArgumentTypeError("expected last or an absolute report path")
    return Path(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action")
    start = sub.add_parser("preflight", allow_abbrev=False)
    start.add_argument("directory", type=Path)
    for name in ("ref", "base", "head", "run", "profile"):
        start.add_argument(name)
    origin = start.add_mutually_exclusive_group()
    origin.add_argument("--previous", type=previous_report, metavar="PATH|last")
    origin.add_argument("--fresh", action="store_true")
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
