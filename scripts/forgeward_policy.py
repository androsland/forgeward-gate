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
REPORTED_SETTING = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]*")
RECEIPT_FIELDS = "agent_id model effort"
MAX_TEXT_BYTES = 128 * 1024
UNSAFE_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f"
                         r"\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"|\bauthorization[ \t]*:[ \t]*bearer[ \t]+[A-Za-z0-9._~+/-]+"
    r"|\bbearer[ \t]+[A-Za-z0-9._~+/-]{6,}"
    r"|(?<![\w./\\-])(?:[a-z0-9_]*[_-])?(?:access[_-]?token|refresh[_-]?token|auth[_-]?token|"
    r"api[_-]?token|api[_-]?key|token|password|passwd|secret)[\"']?[ \t]*[:=][ \t]*"
    r"[\"'`]?[^\s\"'`;,}\]]+", re.I)
EMAIL = re.compile(r"\b[A-Z0-9_.%+-]{1,64}@"
                   r"((?:[A-Z0-9-]{1,63}\.)+[A-Z]{2,63})\b", re.I)


def bounded_text(value):
    return (isinstance(value, str) and len(value) <= MAX_TEXT_BYTES and
            len(value.encode("utf-8", "surrogatepass")) <= MAX_TEXT_BYTES)


def line_of(text, offset):
    # 1-based, counted with str.splitlines() as returned() counts a reply's lines.
    # The sentinel makes a match at the start of a line count that line.
    return len((text[:offset] + ".").splitlines())


def screen(value):
    """Name the first check safe_text fails, and the 1-based line it fails on.

    None means safe. The line is None for the whole-value checks. Never return
    the matched text: a diagnostic is retained, and the match may be a credential.
    """
    if not isinstance(value, str):
        return "not a string", None
    if not bounded_text(value):
        return "over {} KiB".format(MAX_TEXT_BYTES // 1024), None
    for pattern, check in ((UNSAFE_CHAR, "control or direction character"),
                           (CREDENTIAL, "credential-shaped text")):
        match = pattern.search(value)
        if match:
            return check, line_of(value, match.start())
    for match in EMAIL.finditer(value):
        domain = match[1].lower()
        if domain not in ("example.com", "example.net", "example.org") and not domain.endswith(
                (".example", ".invalid", ".localhost", ".test")):
            return "email address outside the reserved domains", line_of(value, match.start())
    return None


def safe_text(value):
    return screen(value) is None


def screened(value, label, where=""):
    """The diagnostic for a value safe_text rejects, or None. Deterministic for replay."""
    failure = screen(value)
    if failure is None:
        return None
    check, line = failure
    return "invalid {}: {}{}".format(
        label, check, "" if line is None else " on line {}{}".format(line, where))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(obj, names, label):
    require(isinstance(obj, dict) and set(obj) == set(names.split()),
            "invalid {} fields (expected {})".format(label, names))


def string(value, label, empty=False, field=False):
    # A reviewer's statement field names the failed screen check, so an operator
    # can see why a reply lost credit. Every other input keeps its bare label.
    if field:
        diagnostic = screened(value, label, " of the field")
        require(diagnostic is None, diagnostic)
    require(safe_text(value) and (empty or value.strip()), "invalid " + label)
    return value


def sequence(items, label):
    require(isinstance(items, list), "invalid " + label)
    return items


def strings(items, label, field=False):
    for item in sequence(items, label):
        string(item, label, field=field)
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
    # The final pair is the last two lines with content. Whitespace-only lines
    # carry nothing, so they may separate or follow it and are never retained.
    content = [index for index, line in enumerate(lines) if line.strip()][-2:]
    statements = [line for line in lines if re.match(r"\s*FORGEWARD\b", line)]
    require(statements, "missing FORGEWARD evidence")
    malformed = False
    for line in statements:
        try:
            statement = parse(line.lstrip()[len("FORGEWARD "):])
            require(isinstance(statement, dict) and statement.get("plan_id") == plan_id and
                    statement.get("reviewer") == name,
                    "wrong reviewer or plan_id")
            # Keep bound findings even when unrelated statement fields are invalid.
            for finding in sequence(statement.get("findings"), "findings"):
                try:
                    fields(finding, "severity location issue fix", "finding")
                    require(finding["severity"] in SEVERITIES, "unknown severity")
                    for key in ("location", "issue", "fix"):
                        string(finding[key], key, field=True)
                    row["findings"].append(finding)
                except ValueError as exc:
                    malformed = True
                    row["reasons"].append(str(exc))
            fields(statement, "plan_id reviewer completed limitations findings", "review")
        except ValueError as exc:
            if len(statements) == 1:
                raise
            row["reasons"].append(str(exc))
    require(len(statements) == 1, "duplicate FORGEWARD evidence")
    require(statements[0].startswith("FORGEWARD "), "invalid FORGEWARD evidence prefix")
    row["limitations"] = strings(statement["limitations"], "limitation", field=True)
    completed = strings(statement["completed"], "completed coverage", field=True)
    require(set(completed) <= set(checks), "unexpected coverage")
    row["completed"] = completed
    missing = sorted(set(checks) - set(completed))
    if missing:
        row["reasons"].append("missing coverage " + ", ".join(missing))
    verdicts = [line for line in lines if re.search(r"\bVERDICT\s*:", line, re.I)
                and line != statements[0]]
    kept = output.splitlines(keepends=True)
    if row["state"] == "unavailable" and not verdicts:
        require(statements[0] == lines[content[-1]], "expected final FORGEWARD evidence")
        return None if malformed else kept[content[-1]]
    require(len(verdicts) == 1, "missing or duplicate verdict")
    expected = name.upper() + " VERDICT: "
    require(len(content) == 2 and statements[0] == lines[content[0]],
            "expected FORGEWARD before final verdict")
    require(verdicts[0] == lines[content[1]] and verdicts[0] in (expected + "PASS", expected + "FAIL"),
            "invalid final verdict or wrong axis")
    row["verdict"] = verdicts[0][len(expected):]
    blocking = any(f["severity"] in BLOCKING for f in row["findings"])
    if (row["verdict"] == "FAIL") != blocking:
        row["reasons"].append("verdict disagrees with measured blockers")
        malformed = True
    # Keep the exact statement and verdict. Introductory prose is not used
    # by the decision and can contain arbitrary logs.
    return None if malformed else kept[content[0]] + kept[content[1]]


def launch_receipt(receipt, requested, reasons):
    schema_error = "invalid launch receipt fields (expected {})".format(RECEIPT_FIELDS)
    require(isinstance(receipt, dict) and "agent_id" in receipt, schema_error)
    agent = string(receipt["agent_id"], "agent id")
    malformed = set(receipt) != set(RECEIPT_FIELDS.split())
    if malformed:
        # An invalid receipt can still bind findings through its agent ID.
        reasons.append(schema_error)
    conflicts = [key for key in ("model", "effort")
                 if receipt.get(key) is not None and receipt[key] != requested[key]]
    malformed |= any(not safe_text(receipt[key]) or not REPORTED_SETTING.fullmatch(receipt[key])
                     for key in conflicts)
    return agent, conflicts, malformed


def account(row, receipt, review, plan, plan_id):
    name = row["reviewer"]
    malformed = set(review) != set("reviewer agent_id state reason output".split())
    if malformed:
        row["reasons"].append("invalid result fields")
    state = review.get("state")
    require(state in ("returned", "unavailable", "errored", "stopped", "unconfirmed", "not-started"),
            "unknown reviewer state")
    row["state"] = state
    try:
        reason = string(review.get("reason"), "reviewer reason", empty=True)
    except ValueError as exc:
        malformed = True
        row["reasons"].append(str(exc))
        reason = ""
    output = review.get("output")
    diagnostic = screened(output, "output")
    require(bounded_text(output), diagnostic)
    if diagnostic:
        # A bounded, unsafe reply can't receive credit or be retained. Inspect
        # its structured fields separately so safe findings remain visible.
        row["reasons"].append(diagnostic)
        malformed = True
    if state == "not-started":
        require(receipt is None and review.get("agent_id") is None, "unexpected launch receipt")
    else:
        agent, conflicts, invalid = launch_receipt(receipt, plan["requested"], row["reasons"])
        require(review.get("agent_id") == agent, "wrong agent id")
        row["agent_id"] = agent
        for key in conflicts:
            row["reasons"].append("conflicting launch " + key)
            row["state"] = "errored"
        malformed |= invalid
    if state in ("returned", "unavailable"):
        if state == "unavailable":
            row["reasons"].append("mandatory capability unavailable")
        if reason:
            row["reasons"].append(reason)
        retained = returned(row, output, plan_id, plan["required"][name]) if (
            state == "returned" or output) else ""
    else:
        row["reasons"].append(state + (" — " + reason if reason else ""))
        require(not output, "output without a final return")
        retained = ""
    return None if malformed else retained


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
    malformed = False
    # Reject foreign envelopes as a whole. Once identity is established,
    # account for every usable reply even if the run metadata is malformed.
    if not isinstance(evidence, dict) or type(evidence.get("schema")) is not int or evidence["schema"] != SCHEMA:
        malformed = True
        reasons.append("missing evidence or incompatible evidence schema")
    elif evidence.get("plan_id") != plan_id:
        malformed = True
        reasons.append("wrong plan_id for this run, policy or scope")
    else:
        if set(evidence) != set("schema plan_id outcome reason receipts reviews".split()):
            malformed = True
            reasons.append("invalid evidence fields")
        outcome = evidence.get("outcome")
        if outcome not in ("finished", "launch-failed", "cancelled"):
            malformed = True
            reasons.append("unknown run outcome")
        try:
            reason = string(evidence.get("reason"), "run reason", empty=True)
        except ValueError as exc:
            malformed = True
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
                malformed = True
                reasons.append("unexpected receipt")
        else:
            malformed = True
            reasons.append("invalid launch receipts")
        results = evidence.get("reviews")
        if not isinstance(results, list):
            malformed = True
            reasons.append("invalid reviews")
            results = []
        for review in results:
            if not isinstance(review, dict) or not isinstance(review.get("reviewer"), str):
                malformed = True
                reasons.append("malformed reviewer evidence")
                continue
            name = review["reviewer"]
            if name not in plan["required"]:
                malformed = True
                reasons.append("unexpected reviewer")
            else:
                reviews.setdefault(name, []).append(review)
        for name in sorted((set(receipts) & set(plan["required"])) - set(reviews)):
            receipt_reasons = []
            try:
                _, conflicts, invalid = launch_receipt(receipts[name], plan["requested"], receipt_reasons)
                errors.extend(name + " — conflicting launch " + key for key in conflicts)
                malformed |= invalid
            except ValueError as exc:
                malformed = True
                receipt_reasons.append(str(exc))
            reasons.extend(name + " — " + msg for msg in receipt_reasons)

    rows = []
    agents = set()
    blockers = []
    outputs = {}
    for name in sorted(plan["required"]):
        entries = reviews.get(name, [])
        if len(entries) > 1:
            malformed = True
            reasons.append("duplicate reviewer " + name)
        # Keep each matching result visible even when the axis is ambiguous.
        for entry in entries or [None]:
            row = dict(reviewer=name, agent_id=None, state="missing", completed=[],
                       limitations=[], findings=[], reasons=[], verdict=None)
            rows.append(row)
            if entry is None:
                row["reasons"].append("missing reviewer evidence")
            else:
                try:
                    require(name not in receipts or receipts[name] is not None, "invalid launch receipt")
                    outputs[name] = account(row, receipts.get(name), entry, plan, plan_id)
                    malformed |= outputs[name] is None
                except ValueError as exc:
                    malformed = True
                    row["reasons"].append(str(exc))
            if row["agent_id"] is not None:
                if row["agent_id"] in agents:
                    malformed = True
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
    evidence = None if malformed else dict(evidence, reviews=[
        dict(item, output=outputs[item["reviewer"]]) for item in evidence["reviews"]])
    return dict(schema=SCHEMA, plan=plan, plan_id=plan_id, workspace=workspace,
                evidence=evidence, decision=decision, evidence_decision=decision, reviewers=rows,
                reasons=errors + blockers + unavailable + reasons, authorized=False, marker=None)
