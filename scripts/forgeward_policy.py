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
# The dependency advisory lookup is part of the vulnerability review: standard defers it with
# security, and auto's fallback credits a denial of it as it credits one of security.
ADVISORIES = "supply-chain.advisories"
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

# Incremental reruns: docs/incremental-reruns-design.md carries the table these
# constants implement and why each exclusion holds.
REUSE_TTL_SECONDS = 86400
FRESH = "fresh run requested"
HISTORICAL = "schema plan plan_id evidence workspace evidence_decision decision reviewers reasons marker authorized"
REVIEWERS = ("compliance", "security", "maintainability", "testing") + CONDITIONAL
# Each impact class names the reviewers a path of that class cannot affect.
CI_WORKFLOW = frozenset({"accessibility", "seo"})
CODEOWNERS = frozenset(REVIEWERS) - {"compliance", "security", "targeted", "maintainability", "privacy"}
TEST = frozenset({"accessibility", "seo"})
ROOT_DOC = frozenset({"ai-output", "data-migration", "performance", "supply-chain"})
UNKNOWN = frozenset()
IMPACT = {"ci-workflow": CI_WORKFLOW, "codeowners": CODEOWNERS, "test": TEST,
          "root-doc": ROOT_DOC, "unknown": UNKNOWN}
TEST_DIRS = ("test", "tests", "__tests__", "spec", "specs")
TEST_NAME = re.compile(r"test[_-].+|.+[._-](?:test|spec)\.[^.]+")
SERVED_DIRS = ("public", "static", "www", "site", "_site", "dist", "build", "out", "app", "pages",
               "routes", "views", "templates", "layouts", "content", "docs", "assets")
MARKUP = (".html", ".htm", ".xhtml", ".shtml", ".md", ".mdx", ".markdown", ".svg")
ROOT_DOCS = ("README", "CHANGELOG", "CONTRIBUTING", "CODE_OF_CONDUCT", "SECURITY", "SUPPORT",
             "TODOS", "DECISIONS", "HISTORY")
ROOT_DOC_EXTENSIONS = ("", ".md", ".markdown", ".txt", ".rst")
UNKNOWN_NAMES = ("CLAUDE.MD", "AGENTS.MD", "GEMINI.MD")
UNKNOWN_PREFIXES = ("LICENSE", "NOTICE", "COPYING")
MODE = re.compile(r"[0-7]{6}")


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
    require(scope["profile"] in ("auto", "standard", "full"), "unknown profile")


def requirements(request, profile):
    # Semantic classification belongs to the caller. Omitting an axis never skips it.
    skip = request["skip"]
    require(isinstance(skip, dict) and set(skip) <= set(CONDITIONAL), "invalid reviewer skip")
    for reason in skip.values():
        string(reason, "skip reason")
    for key in ("code", "tests"):
        require(request[key] in ("yes", "no", "unknown"), "invalid " + key)
    names = {"compliance"} | (set(CONDITIONAL) - set(skip))
    if profile in ("full", "auto"):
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
        required["supply-chain"] = [i for i in ("supply-chain." + c for c in SUPPLY)
                                    if profile != "standard" or i != ADVISORIES]
    return required


def impact(path, old_mode, new_mode):
    """Classify one changed path. Only a location a tool defines narrows impact."""
    if {old_mode, new_mode} & {"120000", "160000"}:
        return "unknown"
    parts = path.split("/")
    name = parts[-1]
    folders = parts[:-1]
    # Extensions and case only ever widen impact here, never narrow it.
    if name.upper() in UNKNOWN_NAMES or name.upper().startswith(UNKNOWN_PREFIXES):
        return "unknown"
    if (len(parts) == 3 and parts[:2] == [".github", "workflows"] and
            re.fullmatch(r".+\.ya?ml", name)) or path in (".gitlab-ci.yml", ".circleci/config.yml"):
        return "ci-workflow"
    if path in ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS"):
        return "codeowners"
    if len(parts) == 1:
        stem, dot, extension = name.rpartition(".")
        stem, extension = (stem, dot + extension) if dot else (extension, "")
        if stem.upper() in ROOT_DOCS and extension.lower() in ROOT_DOC_EXTENSIONS:
            return "root-doc"
    if (set(folders) & set(TEST_DIRS) and TEST_NAME.fullmatch(name) and
            not {folder.lower() for folder in folders} & set(SERVED_DIRS) and
            not name.lower().endswith(MARKUP)):
        return "test"
    return "unknown"


def check_previous(previous):
    fields(previous, "report_sha256 plan_id run_id head base base_ref repository profile "
           "requested engine finished_at workspace rows", "previous run")
    for key in ("report_sha256", "plan_id", "engine"):
        require(SHA256.fullmatch(string(previous[key], key)), "invalid previous " + key)
    for key in ("run_id", "head", "base"):
        require(OID.fullmatch(string(previous[key], key)), "invalid previous " + key)
    for key in ("base_ref", "repository", "profile"):
        string(previous[key], "previous " + key)
    requested = previous["requested"]
    fields(requested, "runtime model effort isolation", "previous launch settings")
    for key, value in requested.items():
        require(value is None or isinstance(value, str), "invalid previous launch settings")
    require(type(previous["finished_at"]) is int and 0 <= previous["finished_at"] < 2 ** 32,
            "invalid previous finish time")
    require(previous["workspace"] in ("clean", "changed", "unchecked"), "invalid previous workspace")
    require(isinstance(previous["rows"], dict), "invalid previous rows")
    for name, row in previous["rows"].items():
        string(name, "previous reviewer")
        fields(row, "complete_pass reused state verdict checks rubric capabilities", "previous row")
        require(type(row["complete_pass"]) is bool and type(row["reused"]) is bool,
                "invalid previous row")
        string(row["state"], "previous state")
        require(row["verdict"] is None or isinstance(row["verdict"], str), "invalid previous verdict")
        strings(row["checks"], "previous coverage")
        require(SHA256.fullmatch(string(row["rubric"], "previous rubric")), "invalid previous rubric")
        states = row["capabilities"]
        require(isinstance(states, dict) and all(
            isinstance(k, str) and v in ("available", "unknown", "unavailable") for k, v in states.items()),
            "invalid previous capabilities")


def check_reuse(inputs):
    fields(inputs, "mode refusal engine previous delta", "reuse inputs")
    require(inputs["mode"] in ("fresh", "last", "path"), "invalid reuse mode")
    refusal = inputs["refusal"]
    if refusal is not None:
        string(refusal, "reuse refusal")
    require((inputs["mode"] == "fresh") == (refusal == FRESH), "invalid reuse refusal")
    require(SHA256.fullmatch(string(inputs["engine"], "engine digest")), "invalid engine digest")
    if inputs["previous"] is not None:
        check_previous(inputs["previous"])
    delta = sequence(inputs["delta"], "reuse delta")
    require(not delta or inputs["previous"] is not None, "delta without a previous run")
    for entry in delta:
        fields(entry, "status old_mode new_mode path class", "delta entry")
        require(isinstance(entry["status"], str) and re.fullmatch(r"[A-Z][0-9]*", entry["status"]),
                "invalid delta status")
        require(all(isinstance(entry[k], str) and MODE.fullmatch(entry[k])
                    for k in ("old_mode", "new_mode")), "invalid delta mode")
        string(entry["path"], "delta path")
        require(entry["class"] == impact(entry["path"], entry["old_mode"], entry["new_mode"]),
                "delta class disagrees with the classifier")
    # An unclassifiable path is a live refusal. A plan that skipped it is not self-consistent.
    require(refusal is not None or inputs["previous"] is not None, "reuse without a previous run")
    require(refusal is not None or all(e["class"] != "unknown" for e in delta),
            "unknown delta path without a refusal")


def plan_refusal(plan, inputs):
    previous = inputs["previous"]
    for key, label in (("repository", "repository"), ("base_ref", "base ref"), ("base", "base"),
                       ("profile", "profile")):
        if previous[key] != plan[key]:
            return label + " changed"
    if previous["requested"] != dict(plan["requested"], runtime=plan["request"]["runtime"]):
        return "launch settings changed"
    if previous["engine"] != inputs["engine"]:
        return "engine changed"
    if previous["workspace"] != "clean":
        return "previous workspace " + previous["workspace"]
    return None


def reuse_decisions(plan, inputs):
    """Derive each required reviewer's run or reuse decision from recorded inputs."""
    required = plan["required"]
    refusal = inputs["refusal"] or plan_refusal(plan, inputs)
    skipped = skipped_names(plan)
    # A known-unavailable reviewer is neither run nor reused.
    decisions = {name: dict(action="skip", reason=plan["conditional"][name]["reason"]) for name in skipped}
    if refusal:
        return dict({name: dict(action="run", reason=refusal) for name in required if name not in skipped},
                    **decisions)
    rows = inputs["previous"]["rows"]
    delta = inputs["delta"]
    for name, checks in required.items():
        if name in skipped:
            continue
        row = rows.get(name)
        states = {key: plan["capabilities"][key]["state"] for key in checks + ["launch", "read"]}
        hit = next((e for e in delta if name not in IMPACT[e["class"]]), None)
        if row is None:
            reason = "newly required"
        elif sorted(row["checks"]) != sorted(checks):
            reason = "coverage changed"
        elif row["rubric"] != plan["rubrics"][name]:
            reason = "rubric changed"
        elif row["capabilities"] != states:
            reason = "capabilities changed"
        elif not row["complete_pass"]:
            result = (row["state"] if row["state"] != "returned" else
                      row["verdict"] if row["verdict"] not in (None, "PASS") else "incomplete")
            reason = "previous result: " + result
        elif row["reused"]:
            reason = "previous result was reused; reuse is one hop"
        elif hit:
            reason = "affected by {}: {}".format(hit["class"], hit["path"])
        else:
            classes = sorted({e["class"] for e in delta})
            decisions[name] = dict(action="reuse", reason="unaffected by " + ", ".join(classes)
                                   if classes else "no changes since the previous review")
            continue
        decisions[name] = dict(action="run", reason=reason)
    return decisions


def reused_names(plan):
    reuse = plan.get("reuse")
    if not reuse:
        return set()
    return {name for name, d in reuse["decisions"].items() if d["action"] == "reuse"}


SECURITY_STATUSES = ("passed", "refused", "known-unavailable")
# The fixed statement an auto plan carries when a lane check is not known unavailable.
SECURITY_LAUNCH = "Not known unavailable"
# The checks auto's fallback may credit: the vulnerability review, in two reviewers.
LANE = ("security", ADVISORIES)


def security_conditional(plan):
    """Auto's recorded security decision, or None for a standard or full plan."""
    conditional = plan.get("conditional")
    return conditional["security"] if isinstance(conditional, dict) else None


def skipped_names(plan):
    """The required reviewers an auto plan does not launch because they are known unavailable."""
    conditional = security_conditional(plan)
    return {"security"} if conditional and conditional["preflight"] == "skip" else set()


def advisories_conditional(plan):
    """Auto's recorded advisory-lookup decision, or None when the plan carries none."""
    conditional = plan.get("conditional")
    return conditional.get("advisories") if isinstance(conditional, dict) else None


def deferred_ids(plan):
    """The coverage IDs a launched reviewer is not asked for, because the plan knows they are unavailable."""
    conditional = advisories_conditional(plan)
    return {ADVISORIES} if conditional and conditional["preflight"] == "skip" else set()


def launch_coverage(plan, name):
    """The coverage IDs to give a launched reviewer: its required IDs less the deferred ones."""
    return [key for key in plan["required"][name] if key not in deferred_ids(plan)]


def report_fields(plan):
    """The exact top-level fields a historical report of this plan carries."""
    return (HISTORICAL + (" reusable" if plan.get("reuse") is not None else "") +
            (" security" if plan["profile"] == "auto" else "") +
            (" advisories" if advisories_conditional(plan) is not None else ""))


def named_denied(row):
    """Whether the reviewer's own statement names a denied security capability."""
    return "security" in row.get("denied", ())


def refusal_row(row):
    """A security row that is the structured refusal shape, whatever the plan.

    The reviewer's reply ended unavailable with no verdict, left security out of
    completed, named it in denied, kept at least one limitation and found no
    Critical or High finding. It says nothing about the plan or the client's label.
    """
    return (row["state"] == "unavailable" and row["verdict"] is None and named_denied(row) and
            "security" not in row["completed"] and bool(row["limitations"]) and
            not any(f["severity"] in BLOCKING for f in row["findings"]))


# The two notes the engine itself adds to a refused security row.
REFUSAL_NOTES = ("mandatory capability unavailable", "missing coverage security")


def creditable_refusal(row):
    """A refusal row the fallback may credit, judged from the row alone.

    The refusal shape, launched by its own run, with exactly one nonempty reason of
    the client's beside the engine's two notes. Any other diagnostic on the row, such
    as a failed screen or a duplicate agent id, disqualifies it, except where the
    client's own reason was empty and the diagnostic stands in its place: the row alone
    cannot tell them apart. The credit and the carry to a later run both use it.
    """
    stated = [m for m in row["reasons"] if m not in REFUSAL_NOTES]
    return (refusal_row(row) and row["agent_id"] is not None and "reused" not in row and
            len(stated) == 1 and bool(stated[0].strip()))


# The notes the engine itself adds to a supply-chain row whose reviewer denied the lookup.
ADVISORIES_NOTES = ("mandatory capability unavailable", "missing coverage " + ADVISORIES)
OTHER_SUPPLY = tuple(sorted("supply-chain." + c for c in SUPPLY if c != "advisories"))


def advisories_refusal(row):
    """A supply-chain row whose reviewer denied the advisory lookup and passed the rest, judged from the row alone.

    The client labelled it unavailable; the reviewer's statement denies exactly the lookup,
    completed every other supply-chain ID, kept at least one limitation and ended PASS with
    no Critical or High finding. Launched by its own run, not reused, with exactly one
    nonempty reason of the client's beside the engine's two notes. The credit and the carry
    to a later run both use it, as creditable_refusal is used for security.
    """
    stated = [m for m in row["reasons"] if m not in ADVISORIES_NOTES]
    return (row["reviewer"] == "supply-chain" and row["state"] == "unavailable" and
            row["verdict"] == "PASS" and row.get("denied") == [ADVISORIES] and
            tuple(sorted(row["completed"])) == OTHER_SUPPLY and bool(row["limitations"]) and
            not any(f["severity"] in BLOCKING for f in row["findings"]) and
            row["agent_id"] is not None and "reused" not in row and
            len(stated) == 1 and bool(stated[0].strip()))


def deferred_pass(row):
    """A supply-chain row that passed every check but the lookup the plan deferred, and claims nothing more."""
    return (row["reviewer"] == "supply-chain" and row["state"] == "returned" and
            row["verdict"] == "PASS" and "denied" not in row and
            tuple(sorted(row["completed"])) == OTHER_SUPPLY and
            not any(f["severity"] in BLOCKING for f in row["findings"]) and
            row["agent_id"] is not None and "reused" not in row and
            row["reasons"] == ["missing coverage " + ADVISORIES])


def observation_of(observation):
    """One operator-supplied capability observation, validated and returned unchanged."""
    fields(observation, "state reason", "capability")
    string(observation["reason"], "capability reason")
    require(observation["state"] in ("available", "unknown", "unavailable"),
            "invalid capability state")
    return observation


def make_plan(scope, request, rubrics, reuse_inputs=None):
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
    # Standard defers the lookup with the vulnerability review. An observation of it stays in
    # the request as the operator gave it and binds nothing.
    deferred = {ADVISORIES} if scope["profile"] == "standard" and "supply-chain" in required else set()
    require(isinstance(supplied, dict) and set(supplied) <= ids | deferred, "unknown capability")
    for key in set(supplied) - ids:
        observation_of(supplied[key])
    capabilities = {}
    for key in sorted(ids):
        capabilities[key] = observation_of(supplied.get(key, dict(state="unknown", reason="No observation")))
    if model is None:
        capabilities["launch"] = dict(state="unavailable", reason=request["selection"])
    auto = scope["profile"] == "auto"
    # Auto's fallback covers a lane denial, so it never makes coverage unachievable.
    states = [v["state"] for k, v in capabilities.items() if not (auto and k in LANE)]
    achievable = "no" if "unavailable" in states else "unknown" if "unknown" in states else "yes"
    plan = dict(scope, schema=SCHEMA, policy=POLICY, request=request, requested=requested,
                required=required, rubrics=versions, capabilities=capabilities, achievable=achievable)
    if auto:
        # Only auto plans carry the key. The advisories entry appears only where supply-chain is
        # required, so an auto plan without it is byte-identical to a 0.44 plan.
        plan["conditional"] = {
            key: (dict(preflight="skip", reason=capabilities[cap]["reason"])
                  if capabilities[cap]["state"] == "unavailable"
                  else dict(preflight="launch", reason=SECURITY_LAUNCH))
            for key, cap in (("security", "security"), ("advisories", ADVISORIES)) if cap in capabilities}
    if reuse_inputs is not None:
        # Reuse inputs never change the rest of the plan. Identity with an older engine's plan
        # holds only where the policy agrees: a 0.44 standard plan requiring supply-chain lists
        # five IDs, so it no longer validates.
        check_reuse(reuse_inputs)
        plan["reuse"] = dict(inputs=reuse_inputs, decisions=reuse_decisions(plan, reuse_inputs))
    return plan


def validate_plan(plan, rubrics):
    require(isinstance(plan, dict) and plan.get("policy") == POLICY, "incompatible policy")
    require(isinstance(plan.get("request"), dict), "missing request")
    scope = {k: plan.get(k) for k in "repository base_ref base head run_id profile snapshot".split()}
    reuse = plan.get("reuse")
    inputs = reuse.get("inputs") if isinstance(reuse, dict) else None
    expected = make_plan(scope, plan["request"], rubrics, inputs)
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
            fields(statement, "plan_id reviewer completed limitations findings" +
                   (" denied" if "denied" in statement else ""), "review")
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
    if "denied" in statement:
        # Optional for every reviewer. An auto plan reads it on the security row and on
        # supply-chain's denial of the advisory lookup.
        denied = strings(statement["denied"], "denied coverage", field=True)
        require(set(denied) <= set(checks) | {"launch", "read"}, "unexpected denied coverage")
        # complete_pass reads completed alone, so a check both denied and completed would pass.
        require(not set(denied) & set(completed), "denied coverage also completed")
        row["denied"] = denied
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


def reaccount(plan, plan_id, entry):
    """Account one stored reusable result again, alone, against the plan it was written for."""
    fields(entry, "reviewer receipt review", "reusable result")
    name = entry["reviewer"]
    require(isinstance(name, str) and name in plan["required"], "unexpected reusable reviewer")
    review = entry["review"]
    require(isinstance(review, dict) and review.get("reviewer") == name, "invalid reusable result")
    row = dict(reviewer=name, agent_id=None, state="missing", completed=[],
               limitations=[], findings=[], reasons=[], verdict=None)
    retained = account(row, entry["receipt"], review, plan, plan_id)
    require(retained is not None and retained == review["output"], "reusable result is not a retained reply")
    checks = plan["required"][name]
    denied = {k for k, v in plan["capabilities"].items() if v["state"] == "unavailable"}
    row["complete_pass"] = (
        row["state"] == "returned" and row["verdict"] == "PASS" and not row["reasons"] and
        set(row["completed"]) == set(checks) and not denied.intersection(checks + ["read", "launch"]))
    require(row["complete_pass"], "reusable result is not a complete pass")
    return row


def check_reusable(plan, plan_id, reusable, reviewers):
    """Each reusable entry re-accounts to exactly its saved row, one per unreused complete pass."""
    sequence(reusable, "reusable results")
    sequence(reviewers, "reviewer rows")
    require(all(isinstance(row, dict) for row in reviewers), "invalid reviewer rows")
    passes = {}
    for row in reviewers:
        if row.get("complete_pass") is True and "reused" not in row:
            require(row.get("reviewer") not in passes, "duplicate complete pass")
            passes[row.get("reviewer")] = row
    names = [entry.get("reviewer") if isinstance(entry, dict) else None for entry in reusable]
    require(len(set(names)) == len(names) and set(names) == set(passes),
            "reusable results disagree with the complete passes")
    agents = Counter(row.get("agent_id") for row in reviewers)
    for entry in reusable:
        row = reaccount(plan, plan_id, entry)
        require(passes[row["reviewer"]] == row and agents[row["agent_id"]] == 1,
                "reusable result disagrees with its row")


def marker_tier(plan, security=None, advisories=None):
    """The writer's profile argument and the credited vulnerability-review status for a passing run.

    Under auto the status covers the whole lane: full only when security and, where the plan
    carries it, the advisory lookup both passed; otherwise refused when either was refused on
    this run, else known-unavailable. The marker keeps one field for the lane.
    """
    if plan["profile"] != "auto":
        return plan["profile"], None
    outcomes = [security] + ([advisories] if advisories_conditional(plan) is not None else [])
    statuses = [o["status"] if isinstance(o, dict) else None for o in outcomes]
    require(all(s in SECURITY_STATUSES for s in statuses), "no credited security result")
    if all(s == "passed" for s in statuses):
        return "full", "passed"
    return "standard", "refused" if "refused" in statuses else "known-unavailable"


def security_outcome(plan, rows, sources, counts, outputs):
    """How an auto plan's security review ended: passed, refused, known-unavailable or None.

    A credit needs the reviewer's own statement (refused) or the plan's own recorded
    skip (known-unavailable). The client's state label alone never earns one.
    """
    mine = [row for row in rows if row["reviewer"] == "security"]
    none = dict(status=None, reason="Security review not credited")
    if len(mine) != 1 or len(sources["security"]) != 1:
        return none
    row = mine[0]
    review = sources["security"][0][1]
    reason = review.get("reason") if isinstance(review, dict) else None
    reason = reason if isinstance(reason, str) else ""
    conditional = plan["conditional"]["security"]
    if row["complete_pass"]:
        return dict(status="passed", reason="Security review passed")
    if row["findings"] and any(f["severity"] in BLOCKING for f in row["findings"]):
        return none
    if conditional["preflight"] == "skip":
        if (row["state"] == "not-started" and row["agent_id"] is None and not row["findings"] and
                reason == conditional["reason"] and row["reasons"] == ["not-started — " + reason]):
            return dict(status="known-unavailable", reason=reason)
        return none
    if (creditable_refusal(row) and set(row["reasons"]) <= set(REFUSAL_NOTES) | {reason} and
            counts[row["agent_id"]] == 1 and outputs.get("security") is not None):
        return dict(status="refused", reason=reason)
    return none


def advisories_outcome(plan, rows, sources, counts, outputs):
    """How an auto plan's advisory lookup ended: passed, refused, known-unavailable or None.

    Credit needs the supply-chain reviewer's own statement (refused) or the plan's own
    recorded skip beside a pass of every other supply-chain check (known-unavailable).
    """
    mine = [row for row in rows if row["reviewer"] == "supply-chain"]
    none = dict(status=None, reason="Dependency advisory lookup not credited")
    if len(mine) != 1 or len(sources["supply-chain"]) != 1:
        return none
    row = mine[0]
    if row["complete_pass"]:
        return dict(status="passed", reason="Dependency advisory lookup passed")
    if counts[row["agent_id"]] != 1 or outputs.get("supply-chain") is None:
        return none
    review = sources["supply-chain"][0][1]
    reason = review.get("reason") if isinstance(review, dict) else None
    reason = reason if isinstance(reason, str) else ""
    conditional = advisories_conditional(plan)
    if conditional["preflight"] == "skip":
        if deferred_pass(row):
            return dict(status="known-unavailable", reason=conditional["reason"])
        return none
    if advisories_refusal(row) and set(row["reasons"]) <= set(ADVISORIES_NOTES) | {reason}:
        return dict(status="refused", reason=reason)
    return none


# The PASS reason of an auto run whose fallback credited these reviewers' lane checks.
FALLBACK_REASONS = {
    ("security",): "All required reviewers except security passed with complete coverage. "
                   "The vulnerability review could not run here.",
    ("supply-chain",): "All required reviewers passed with complete coverage except "
                       "supply-chain.advisories. The vulnerability review could not run here.",
    ("security", "supply-chain"): "All required reviewers except security passed with complete "
                                  "coverage except supply-chain.advisories. "
                                  "The vulnerability review could not run here.",
}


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
    reused = {}
    reusable = reused_names(plan)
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
        envelope = set("schema plan_id outcome reason receipts reviews".split())
        # Only the local finalizer inserts "reused", and only when the plan reuses a result.
        if not envelope <= set(evidence) <= envelope | ({"reused"} if reusable else set()):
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
            if set(receipts) & reusable:
                malformed = True
                reasons.append("launch receipt for a reused reviewer")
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
                if name in reusable:
                    # Still accounted below, so its findings stay visible.
                    malformed = True
                    reasons.append("client evidence for reused reviewer " + name)
                reviews.setdefault(name, []).append(review)
        if reusable and "reused" in evidence:
            prior = plan["reuse"]["inputs"]["previous"]
            origin = dict(report_sha256=prior["report_sha256"], plan_id=prior["plan_id"],
                          run_id=prior["run_id"], head=prior["head"], reviewed_at=prior["finished_at"])
            items = evidence["reused"]
            if not isinstance(items, list):
                malformed = True
                reasons.append("invalid reused evidence")
                items = []
            for item in items:
                if not (isinstance(item, dict) and set(item) == {"origin", "receipt", "review"} and
                        isinstance(item["review"], dict) and isinstance(item["review"].get("reviewer"), str)):
                    malformed = True
                    reasons.append("malformed reused evidence")
                elif item["review"]["reviewer"] not in reusable:
                    malformed = True
                    reasons.append("unexpected reused reviewer")
                elif not (isinstance(item["origin"], dict) and item["origin"] == origin and
                          type(item["origin"]["reviewed_at"]) is int):
                    malformed = True
                    reasons.append("reused origin differs from the plan")
                else:
                    reused.setdefault(item["review"]["reviewer"], []).append(item)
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

    # Everything above is the envelope's own diagnostics. The auto fallback below never filters them.
    envelope = len(reasons)
    rows = []
    agents = set()
    blockers = []
    outputs = {}
    sources = {}
    for name in sorted(plan["required"]):
        # A reused review is accounted against the plan it was written for, never this one.
        entries = sources[name] = (
            [(receipts.get(name), entry, plan_id, None) for entry in reviews.get(name, [])] +
            [(item["receipt"], item["review"], item["origin"]["plan_id"], item["origin"])
             for item in reused.get(name, [])])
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
                receipt, review, bound, origin = entry
                if origin is not None:
                    row["reused"] = origin
                try:
                    require(receipt is not None if origin else
                            name not in receipts or receipts[name] is not None, "invalid launch receipt")
                    retained = account(row, receipt, review, plan, bound)
                    if origin is None:
                        outputs[name] = retained
                    malformed |= retained is None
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
            len(sources[name]) == 1 and counts[row["agent_id"]] == 1 and
            not row["reasons"] and set(row["completed"]) == set(checks) and
            not denied.intersection(checks + ["read", "launch"]) and
            # A reviewer the plan reuses passes only through its verified reused result.
            (name not in reusable or "reused" in row)
        )
    security = advisories = None
    covered = set()
    if plan["profile"] == "auto":
        security = security_outcome(plan, rows, sources, counts, outputs)
        lanes = [("security", security, ("security unavailable — ", "security — "),
                  ("security unavailable — ", "security — "))]
        if advisories_conditional(plan) is not None:
            advisories = advisories_outcome(plan, rows, sources, counts, outputs)
            # A denial the reviewer states outside the lane, such as identity, stays its own.
            outside = any(row["reviewer"] == "supply-chain" and set(row.get("denied", ())) - {ADVISORIES}
                          for row in rows)
            lanes.append(("supply-chain", advisories, (ADVISORIES + " unavailable — ", "supply-chain — "),
                          (ADVISORIES + " unavailable — ",) + (() if outside else ("supply-chain — ",))))
        head, tail, front = reasons[:envelope], reasons[envelope:], []
        for name, credit, mine, moved in lanes:
            if credit["status"] in ("refused", "known-unavailable"):
                # The fallback covers a denial it credits, so none of its messages is a reason.
                covered.add(name)
                unavailable = [m for m in unavailable if not m.startswith(mine)]
                tail = [m for m in tail if not m.startswith(mine)]
            else:
                # A lane result that earns no credit is never UNAVAILABLE under auto.
                front += [m for m in unavailable if m.startswith(moved)]
                unavailable = [m for m in unavailable if not m.startswith(moved)]
        reasons = front + head + tail
    if errors:
        decision = "ERROR"
    elif outcome == "cancelled":
        decision = "CANCELLED"
    elif blockers:
        decision = "FAIL"
    elif unavailable:
        decision = "UNAVAILABLE"
    elif reasons or not all(row["complete_pass"] for row in rows if row["reviewer"] not in covered):
        decision = "INCOMPLETE"
    elif covered:
        decision = "PASS"
        reasons.append(FALLBACK_REASONS[tuple(sorted(covered))])
    else:
        decision = "PASS"
        reasons.append("All required reviewers passed with complete coverage")
    result = dict(schema=SCHEMA, plan=plan, plan_id=plan_id, workspace=workspace,
                  evidence=None if malformed else dict(evidence, reviews=[
                      dict(item, output=outputs[item["reviewer"]]) for item in evidence["reviews"]]),
                  decision=decision, evidence_decision=decision, reviewers=rows,
                  reasons=errors + blockers + unavailable + reasons, authorized=False, marker=None)
    if security is not None:
        result["security"] = security
    if advisories is not None:
        result["advisories"] = advisories
    if plan.get("reuse") is not None:
        # The only reuse source. Kept even when one malformed reply nulls the evidence,
        # and holds only retained complete passes, so rejected text never reaches it.
        result["reusable"] = [
            dict(reviewer=row["reviewer"], receipt=receipts[row["reviewer"]],
                 review=dict(reviews[row["reviewer"]][0], output=outputs[row["reviewer"]]))
            for row in rows
            if row["complete_pass"] and "reused" not in row and outputs.get(row["reviewer"]) is not None]
    return result
