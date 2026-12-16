"""Gate evidence v1. No Git, network, model selection or marker side effects."""

from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import re

# The existing standalone Codex resolver owns the stable-ID grammar.
_spec = importlib.util.spec_from_file_location(
    "forgeward_codex_reviewers", str(Path(__file__).resolve().with_name("forgeward-codex-reviewers.py")))
_codex = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_codex)

SCHEMA = 1
POLICY = "forgeward/1"
CONDITIONAL = ("accessibility", "ai-output", "api-contract", "data-migration",
               "performance", "privacy", "seo", "supply-chain", "targeted")
CLASSES = ("money", "gate", "auth", "secret")
SUPPLY = ("identity", "licensing", "advisories", "install", "lockfile")
BLOCKING = ("Critical", "High")
SEVERITIES = BLOCKING + ("Medium", "Low", "Informational")
OID = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
SHA256 = re.compile(r"[a-f0-9]{64}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(obj, names, label):
    require(isinstance(obj, dict) and set(obj) == set(names.split()),
            "invalid {} fields (expected {})".format(label, names))


def string(value, label, empty=False):
    require(isinstance(value, str) and (empty or value.strip()) and
            not re.search(r"[\x00\ud800-\udfff]", value), "invalid " + label)
    return value


def sequence(items, label):
    require(isinstance(items, list), "invalid " + label)
    return items


def strings(items, label):
    for item in sequence(items, label):
        string(item, label)
    require(len(items) == len(set(items)), "duplicate " + label)
    return items


def unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate JSON key")
    return result


def invalid_number(_):
    raise ValueError("invalid JSON number")


def parse(raw):
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number,
                          parse_float=invalid_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("malformed JSON evidence") from None


def digest(obj):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def check_scope(scope):
    fields(scope, "repository base_ref base head run_id profile snapshot", "scope")
    string(scope["repository"], "repository")
    ref = string(scope["base_ref"], "base ref")
    require(not ref.startswith("-") and not re.search(r'[\s"\\]', ref), "invalid base ref")
    for key in ("base", "head", "run_id"):
        require(OID.fullmatch(string(scope[key], key)) and
                len(scope[key]) == len(scope["base"]), "invalid " + key)
    require(SHA256.fullmatch(string(scope["snapshot"], "snapshot")), "invalid snapshot")
    require(scope["profile"] in ("standard", "full"), "unknown profile")


def requirements(request, profile):
    # Semantic classification belongs to the caller. Omitting an axis never skips it.
    skip = request["skip"]
    require(isinstance(skip, dict) and set(skip) <= set(CONDITIONAL), "invalid reviewer skip")
    for reason in skip.values():
        string(reason, "skip reason")
    for key in ("code", "tests"):
        require(request[key] in ("yes", "no", "unknown"), "invalid " + key)
    names = {"compliance"} | (set(CONDITIONAL) - set(skip))
    if profile == "full":
        names.add("security")
    if request["code"] != "no":
        names.add("maintainability")
    if request["tests"] != "no" or request["code"] != "no":
        names.add("testing")
    required = {name: [name] for name in sorted(names)}
    classes = strings(request["targeted"], "targeted class")
    require(set(classes) <= set(CLASSES), "unknown targeted class")
    if "targeted" in names:
        required["targeted"] = ["targeted." + c for c in (classes or CLASSES)]
    else:
        require(not classes, "cannot skip classified targeted work")
    if "supply-chain" in names:
        required["supply-chain"] = ["supply-chain." + c for c in SUPPLY]
    return required


def make_plan(scope, request, rubrics):
    check_scope(scope)
    fields(request, "runtime model selection code tests skip targeted capabilities", "request")
    runtime = request["runtime"]
    require(runtime in ("claude", "codex"), "unsupported runtime")
    model = request["model"]
    string(request["selection"], "selection")
    if runtime == "claude":
        require(model == "sonnet", "expected Sonnet")
    elif model is not None:
        require(_codex.stable_id(string(model, "model")), "invalid selected model")
    requested = dict(model=model, effort="medium",
                     isolation="native" if runtime == "claude" else "fork_turns:none")
    required = requirements(request, scope["profile"])
    versions = {}
    for name in required:
        value = rubrics.get(name)
        require(SHA256.fullmatch(string(value, name + " rubric")), "invalid rubric version")
        versions[name] = value

    ids = {"launch", "read"}
    for checks in required.values():
        ids.update(checks)
    supplied = request["capabilities"]
    require(isinstance(supplied, dict) and set(supplied) <= ids, "unknown capability")
    capabilities = {}
    for key in sorted(ids):
        observation = supplied.get(key, dict(state="unknown", reason="No observation"))
        fields(observation, "state reason", "capability")
        string(observation["reason"], "capability reason")
        require(observation["state"] in ("available", "unknown", "unavailable"),
                "invalid capability state")
        capabilities[key] = observation
    if model is None:
        capabilities["launch"] = dict(state="unavailable", reason=request["selection"])
    states = [v["state"] for v in capabilities.values()]
    achievable = "no" if "unavailable" in states else "unknown" if "unknown" in states else "yes"
    return dict(scope, schema=SCHEMA, policy=POLICY, request=request, requested=requested,
                required=required, rubrics=versions, capabilities=capabilities, achievable=achievable)


def validate_plan(plan, rubrics):
    require(isinstance(plan, dict) and plan.get("policy") == POLICY, "incompatible policy")
    require(isinstance(plan.get("request"), dict), "missing request")
    scope = {k: plan.get(k) for k in "repository base_ref base head run_id profile snapshot".split()}
    expected = make_plan(scope, plan["request"], rubrics)
    require(digest(expected) == digest(plan), "incompatible plan or rubric version")
    return expected


def returned(row, output, plan_id, checks):
    """Validate the reviewer's own structured statement and final line separately."""
    name = row["reviewer"]
    lines = output.splitlines()
    statements = [line for line in lines if re.match(r"\s*FORGEWARD\b", line)]
    require(statements, "missing FORGEWARD evidence")
    for line in statements:
        try:
            statement = parse(line.lstrip()[len("FORGEWARD "):])
            fields(statement, "plan_id reviewer completed limitations findings", "review")
            require(statement["plan_id"] == plan_id and statement["reviewer"] == name,
                    "wrong reviewer or plan_id")
            findings = sequence(statement["findings"], "findings")
        except ValueError as exc:
            if len(statements) == 1:
                raise
            row["reasons"].append(str(exc))
            continue
        for finding in findings:
            try:
                fields(finding, "severity location issue fix", "finding")
                require(finding["severity"] in SEVERITIES, "unknown severity")
                for key in ("location", "issue", "fix"):
                    string(finding[key], key)
                row["findings"].append(finding)
            except ValueError as exc:
                row["reasons"].append(str(exc))
    require(len(statements) == 1, "duplicate FORGEWARD evidence")
    require(statements[0].startswith("FORGEWARD "), "invalid FORGEWARD evidence prefix")
    row["limitations"] = strings(statement["limitations"], "limitation")
    completed = strings(statement["completed"], "completed coverage")
    require(set(completed) <= set(checks), "unexpected coverage")
    row["completed"] = completed
    missing = sorted(set(checks) - set(completed))
    if missing:
        row["reasons"].append("missing coverage " + ", ".join(missing))
    verdicts = [line for line in lines if re.search(r"\bVERDICT\s*:", line, re.I)
                and line != statements[0]]
    require(len(verdicts) == 1, "missing or duplicate verdict")
    expected = name.upper() + " VERDICT: "
    require(len(lines) >= 2 and statements[0] == lines[-2], "expected FORGEWARD before final verdict")
    require(verdicts[0] == lines[-1] and verdicts[0] in (expected + "PASS", expected + "FAIL"),
            "invalid final verdict or wrong axis")
    row["verdict"] = verdicts[0][len(expected):]
    blocking = any(f["severity"] in BLOCKING for f in row["findings"])
    if (row["verdict"] == "FAIL") != blocking:
        row["reasons"].append("verdict disagrees with measured blockers")


def account(row, receipt, review, plan, plan_id):
    name = row["reviewer"]
    if set(review) != set("reviewer agent_id state reason output".split()):
        row["reasons"].append("invalid result fields")
    state = review.get("state")
    require(state in ("returned", "unavailable", "errored", "stopped", "unconfirmed", "not-started"),
            "unknown reviewer state")
    row["state"] = state
    try:
        reason = string(review.get("reason"), "reviewer reason", empty=True)
    except ValueError as exc:
        row["reasons"].append(str(exc))
        reason = ""
    output = string(review.get("output"), "output", empty=True)
    if state == "not-started":
        require(receipt is None and review.get("agent_id") is None, "unexpected launch receipt")
    else:
        fields(receipt, "agent_id model effort", "launch receipt")
        agent = string(receipt["agent_id"], "agent id")
        require(review.get("agent_id") == agent, "wrong agent id")
        row["agent_id"] = agent
        for key in ("model", "effort"):
            if receipt[key] is not None and receipt[key] != plan["requested"][key]:
                row["reasons"].append("conflicting launch " + key)
                row["state"] = "errored"
    if state in ("returned", "unavailable"):
        if state == "unavailable":
            row["reasons"].append("mandatory capability unavailable")
        if reason:
            row["reasons"].append(reason)
        returned(row, output, plan_id, plan["required"][name])
    else:
        row["reasons"].append(state + (" — " + reason if reason else ""))
        require(not output, "output without a final return")


def evaluate(plan, evidence, workspace="unchecked"):
    """Evaluate validated plan inputs. Only the local finalizer can authorize."""
    validate_plan(plan, plan["rubrics"])
    plan_id = digest(plan)
    reasons = []
    errors = []
    if workspace != "clean":
        errors.append("workspace changed" if workspace == "changed" else "workspace unchecked")
    unavailable = [k + " unavailable — " + v["reason"]
                   for k, v in sorted(plan["capabilities"].items()) if v["state"] == "unavailable"]
    reviews = {}
    receipts = {}
    outcome = None
    # Reject foreign envelopes as a whole. Once identity is established,
    # account for every usable reply even if the run metadata is malformed.
    if not isinstance(evidence, dict) or type(evidence.get("schema")) is not int or evidence["schema"] != SCHEMA:
        reasons.append("missing evidence or incompatible evidence schema")
    elif evidence.get("plan_id") != plan_id:
        reasons.append("wrong plan_id for this run, policy or scope")
    else:
        if set(evidence) != set("schema plan_id outcome reason receipts reviews".split()):
            reasons.append("invalid evidence fields")
        outcome = evidence.get("outcome")
        if outcome not in ("finished", "launch-failed", "cancelled"):
            reasons.append("unknown run outcome")
        try:
            reason = string(evidence.get("reason"), "run reason", empty=True)
        except ValueError as exc:
            reasons.append(str(exc))
            reason = ""
        if outcome == "launch-failed":
            errors.append("launch-failed — " + reason)
        elif outcome == "cancelled":
            reasons.append("cancelled — " + reason)
        elif reason:
            reasons.append(reason)
        if isinstance(evidence.get("receipts"), dict):
            receipts = evidence["receipts"]
            if not set(receipts) <= set(plan["required"]):
                reasons.append("unexpected receipt")
        else:
            reasons.append("invalid launch receipts")
        results = evidence.get("reviews")
        if not isinstance(results, list):
            reasons.append("invalid reviews")
            results = []
        for review in results:
            if not isinstance(review, dict) or not isinstance(review.get("reviewer"), str):
                reasons.append("malformed reviewer evidence")
                continue
            name = review["reviewer"]
            if name not in plan["required"]:
                reasons.append("unexpected reviewer")
            else:
                reviews.setdefault(name, []).append(review)

    rows = []
    agents = set()
    blockers = []
    for name in sorted(plan["required"]):
        entries = reviews.get(name, [])
        if len(entries) > 1:
            reasons.append("duplicate reviewer " + name)
        # Keep each matching result visible even when the axis is ambiguous.
        for entry in entries or [None]:
            row = dict(reviewer=name, agent_id=None, state="missing", completed=[],
                       limitations=[], findings=[], reasons=[], verdict=None)
            rows.append(row)
            try:
                require(entry is not None, "missing reviewer evidence")
                account(row, receipts.get(name), entry, plan, plan_id)
            except ValueError as exc:
                row["reasons"].append(str(exc))
            if row["agent_id"] is not None:
                if row["agent_id"] in agents:
                    row["reasons"].append("duplicate agent id")
                agents.add(row["agent_id"])
            if any(f["severity"] in BLOCKING for f in row["findings"]):
                blockers.append(name + " reported a Critical or High finding")
            bucket = {"errored": errors, "unavailable": unavailable}.get(row["state"], reasons)
            bucket.extend(name + " — " + msg for msg in row["reasons"])
    # Positive credit is explicit. Never infer it just because diagnostics
    # were empty. The human report consumes this same per-review decision.
    counts = Counter(row["agent_id"] for row in rows)
    denied = {k for k, v in plan["capabilities"].items() if v["state"] == "unavailable"}
    for row in rows:
        name = row["reviewer"]
        checks = plan["required"][name]
        row["complete_pass"] = (
            row["state"] == "returned" and row["verdict"] == "PASS" and
            len(reviews.get(name, [])) == 1 and counts[row["agent_id"]] == 1 and
            not row["reasons"] and set(row["completed"]) == set(checks) and
            not denied.intersection(checks + ["read", "launch"])
        )
    if errors:
        decision = "ERROR"
    elif outcome == "cancelled":
        decision = "CANCELLED"
    elif blockers:
        decision = "FAIL"
    elif unavailable:
        decision = "UNAVAILABLE"
    elif reasons or not all(row["complete_pass"] for row in rows):
        decision = "INCOMPLETE"
    else:
        decision = "PASS"
        reasons.append("All required reviewers passed with complete coverage")
    return dict(schema=SCHEMA, plan=plan, plan_id=plan_id, workspace=workspace,
                evidence=evidence, decision=decision, evidence_decision=decision, reviewers=rows,
                reasons=errors + blockers + unavailable + reasons, authorized=False, marker=None)
