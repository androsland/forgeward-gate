"""Render frozen gate plans and evaluated reports as plain text."""

from datetime import datetime, timezone


STANDARD_WARNING = ("The vulnerability review, dependency advisories included, is missing. "
                    "Run /forgeward:gate --full ASAP.")
STANDARD_SCOPE = "The standard profile leaves vulnerability review pending, dependency advisories included."
SECURITY_CASES = {"refused": "refused on this run", "known-unavailable": "known unavailable"}
ADVISORIES = "supply-chain.advisories"
WAIT_FOR_CAPABILITY = "Save reviewer calls by waiting for the known gap to change before rerunning."


def _security_warning(status):
    case = SECURITY_CASES.get(status)
    if case is None:
        return STANDARD_WARNING
    return f"The vulnerability review could not run here ({case}). Run /forgeward:gate --full where it can."


def _lane_status(report):
    """The fallback case a STANDARD_PASS marker names: refused when either lane check was, else known."""
    statuses = [(report.get(key) or {}).get("status") for key in ("security", "advisories")]
    return next((case for case in SECURITY_CASES if case in statuses), None)


def _outcome_line(label, outcome):
    if not isinstance(outcome, dict):
        return None
    status = outcome["status"]
    if status == "passed":
        return f"{label} — passed"
    if status in SECURITY_CASES:
        return f"{label} — could not run here ({SECURITY_CASES[status]}): {_display(outcome['reason'])}"
    return f"{label} — not credited ({_display(outcome['reason'])})"


def _security_line(report):
    """The auto report's own line on the vulnerability review: the case and the reason."""
    return _outcome_line("Vulnerability review", report.get("security"))


def _display(value):
    # Keep one field on one line and make literal backslashes distinguishable from escapes.
    return "".join(
        char if char.isprintable() else ascii(char)[1:-1]
        for char in value.replace("\\", "\\\\")
    )


def _coverage(ids, empty="none"):
    return ", ".join(_display(item) for item in ids) or empty


def _scope(plan, plan_id, *, include_repository):
    lines = [f"Plan — {_display(plan_id) if plan_id else 'unavailable'}"]
    if plan is None:
        lines.append("Frozen scope unavailable.")
        return lines
    lines.append(f"Run — {_display(plan['run_id'])}")
    if include_repository:
        lines.append(f"Repository — {_display(plan['repository'])}")
    lines.extend([
        f"Base — {_display(plan['base_ref'])} at {_display(plan['base'])}",
        f"Head — {_display(plan['head'])}",
        f"Profile — {_display(plan['profile'])}",
    ])
    return lines


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _launch_count(plan):
    decisions = plan["reuse"]["decisions"].values()
    reused = sum(d["action"] == "reuse" for d in decisions)
    skipped = sum(d["action"] == "skip" for d in decisions)
    total = len(plan["required"])
    return (f"Launch {total - reused - skipped} of {total} required reviewers; reuse {reused}." +
            (f" Not launched {skipped}, known unavailable." if skipped else ""))


def _reuse(plan):
    """The previous run, the delta since it, and each reviewer's run or reuse decision."""
    inputs = plan["reuse"]["inputs"]
    previous = inputs["previous"]
    if previous is None:
        lines = ["Previous run — none"]
    else:
        lines = [
            f"Previous run — {_display(previous['run_id'])}",
            f"- Head — {_display(previous['head'])}",
            f"- Finished — {_utc(previous['finished_at'])}",
            f"- Report — {_display(previous['report_sha256'])}",
        ]
    if inputs["refusal"] is not None:
        lines.append(f"- Reuse refused — {_display(inputs['refusal'])}")
    if inputs["delta"]:
        lines.extend(["", "Changes since the previous review"])
        lines.extend(f"- {_display(e['path'])} — {_display(e['class'])}" for e in inputs["delta"])
    elif previous is not None and inputs["refusal"] is None:
        lines.extend(["", "Changes since the previous review — none"])
    lines.extend(["", "Run or reuse"])
    for reviewer, decision in sorted(plan["reuse"]["decisions"].items()):
        lines.append(f"- {_display(reviewer)} — {decision['action']} — {_display(decision['reason'])}")
    lines.append(_launch_count(plan))
    return lines


def _launch_settings(plan):
    request = plan["request"]
    settings = plan["requested"]
    model = settings["model"]
    return [
        "Requested launch settings",
        f"- Runtime — {_display(request['runtime'])}",
        f"- Model — {_display(model) if model is not None else 'unspecified'}",
        f"- Selection — {_display(request['selection'])}",
        f"- Effort — {_display(settings['effort'])}",
        f"- Isolation — {_display(settings['isolation'])}",
    ]


def preflight(plan, plan_id):
    """Return the proposed scope, reviewer coverage, and launch prerequisites."""
    request = plan["request"]
    required = plan["required"]
    targeted = [item.split(".", 1)[-1] for item in required.get("targeted", [])]
    lines = ["Forgeward gate preflight", ""] + _scope(plan, plan_id, include_repository=True)
    lines.extend([
        "",
        "Scope observations",
        f"- Code changes — {_display(request['code'])}",
        f"- Test changes — {_display(request['tests'])}",
        f"- Targeted classes — {_coverage(targeted)}",
    ])
    lines.extend([""] + _launch_settings(plan))
    lines.extend(["", "Mandatory coverage"])
    for reviewer, coverage in sorted(required.items()):
        lines.append(f"- {_display(reviewer)} — {_coverage(coverage)}")

    if request["skip"]:
        lines.extend(["", "Requested skips"])
        for reviewer, reason in sorted(request["skip"].items()):
            lines.append(f"- {_display(reviewer)} — {_display(reason)}")
    else:
        lines.extend(["", "Requested skips — none"])

    gaps = {}
    for key, observation in sorted(plan["capabilities"].items()):
        if observation["state"] != "available":
            group = (observation["state"], observation["reason"])
            gaps.setdefault(group, []).append(key)
    if gaps:
        lines.extend(["", "Capability gaps"])
        for (state, reason), names in sorted(gaps.items()):
            lines.append(f"- {_coverage(names)} — {_display(state)} ({_display(reason)})")

    achievable = plan["achievable"]
    lines.extend(["", f"Mandatory coverage achievable — {_display(achievable)}"])
    count = len(required)
    noun = "reviewer" if count == 1 else "reviewers"
    lines.append(f"The plan calls for {count} {noun}.")
    if achievable == "no":
        lines.append(WAIT_FOR_CAPABILITY)
    elif achievable == "unknown":
        lines.append("Reviewer calls may leave mandatory coverage missing until capabilities are confirmed.")
    conditional = plan.get("conditional")
    if conditional:
        known = conditional["security"]
        reused = (plan.get("reuse") or {}).get("decisions", {}).get("security", {}).get("action") == "reuse"
        lines.extend(["", "Vulnerability review — " + (
            f"not launched, known unavailable ({_display(known['reason'])})" if known["preflight"] == "skip"
            else "reused" if reused else "launch")])
        lookup = conditional.get("advisories")
        if lookup is not None:
            reused = (plan.get("reuse") or {}).get("decisions", {}).get("supply-chain", {}).get("action") == "reuse"
            lines.append("Dependency advisories — " + (
                f"not attempted, known unavailable ({_display(lookup['reason'])}); "
                "supply-chain covers its other checks" if lookup["preflight"] == "skip"
                else "reused" if reused else "launch"))
    if plan.get("reuse"):
        lines.extend([""] + _reuse(plan))
    if plan["profile"] == "standard":
        lines.extend(["", STANDARD_SCOPE])
    return "\n".join(lines)


def _findings(reviewers):
    blockers, other = [], []
    for result in reviewers:
        reviewer = _display(result["reviewer"])
        for finding in result["findings"]:
            severity = finding["severity"]
            section = blockers if severity in {"Critical", "High"} else other
            section.extend([
                f"- {_display(severity)} — {reviewer} at {_display(finding['location'])}",
                f"  Issue — {_display(finding['issue'])}",
                f"  Fix — {_display(finding['fix'])}",
            ])
    return blockers, other


def _reviewer_coverage(reviewers, required):
    lines = []
    reported = set()
    for result in reviewers:
        reviewer = result["reviewer"]
        reported.add(reviewer)
        title = f"- {_display(reviewer)} — {_display(result['state'])}"
        origin = result.get("reused")
        if origin is not None:
            title += (f", reused from run {_display(origin['run_id'])} at {_display(origin['head'][:12])},"
                      f" reviewed {_utc(origin['reviewed_at'])}, agent {_display(str(result['agent_id']))}")
        elif result["agent_id"] is not None:
            title += f" (agent {_display(result['agent_id'])})"
        lines.append(title)
        verdict = result.get("verdict")
        if verdict is not None:
            lines.append(f"  Reviewer verdict — {_display(verdict)}")
        completed = result["completed"]
        lines.append(f"  Measured coverage — {_coverage(completed, 'none recorded')}")
        if reviewer in required:
            missing = [item for item in required[reviewer] if item not in completed]
            lines.append(f"  Missing mandatory coverage — {_coverage(missing)}")
        lines.extend(f"  Limitation — {_display(item)}" for item in result["limitations"])
        lines.extend(f"  Reason — {_display(item)}" for item in result["reasons"])

    for reviewer in sorted(required.keys() - reported):
        lines.extend([
            f"- {_display(reviewer)} — no reviewer result",
            "  Measured coverage — none recorded",
            f"  Missing mandatory coverage — {_coverage(required[reviewer])}",
        ])
    return lines


def render(report):
    """Return the recorded result without granting publication authorization."""
    plan = report["plan"]
    decision = _display(report["decision"])
    authorization = "granted" if report["authorized"] else "withheld"
    marker = report["marker"]
    workspace = report.get("workspace") or "unreported"
    lines = [f"Forgeward gate — {decision}", ""] + _scope(
        plan, report["plan_id"], include_repository=False,
    )
    lines.extend([
        "",
        f"Workspace check — {_display(workspace)}",
        f"Publication authorization at finalization — {authorization}",
        f"Marker result — {_display(marker) if marker is not None else 'none'}",
    ])
    reviewers = report["reviewers"]
    required = plan["required"] if plan is not None else {}
    if required:
        passed = [row["reviewer"] for row in reviewers if row.get("complete_pass")]
        lines.append(f"Passing reviews — {len(passed)} of {len(required)}")
        remaining = sorted(set(required) - set(passed))
        if remaining:
            lines.append("Without a complete pass — " + _coverage(remaining))
        if plan.get("reuse"):
            # Count what ran, not what the plan meant to run: a denial or a cancel launches fewer.
            # Each reviewer once, from its reply or, kept evidence permitting, its receipt.
            reused = {row["reviewer"] for row in reviewers if "reused" in row}
            launched = {row["reviewer"] for row in reviewers if row["agent_id"] is not None}
            evidence = report.get("evidence")
            kept = isinstance(evidence, dict) and isinstance(evidence.get("receipts"), dict)
            if kept:
                launched.update(name for name in evidence["receipts"] if name in required)
            # Withheld evidence drops the receipts of reviewers that never replied.
            bound = "" if kept else "at least "
            lines.append(f"Launched {bound}{len(launched - reused)} of {len(required)} required"
                         f" reviewers; reused {len(reused)}.")
    for line in (_security_line(report), _outcome_line("Dependency advisories", report.get("advisories"))):
        if line:
            lines.append(line)
    if marker == "STANDARD_PASS":
        lines.extend(["", _security_warning(_lane_status(report))])
    elif plan is not None and plan["profile"] == "standard":
        lines.extend(["", STANDARD_SCOPE])
    if plan is not None:
        lines.extend([""] + _launch_settings(plan))
    if report["reasons"]:
        lines.extend(["", "Decision reasons"])
        lines.extend(f"- {_display(reason)}" for reason in report["reasons"])

    blockers, other = _findings(reviewers)
    lines.extend(["", "Blockers"] + (blockers or ["No Critical or High findings recorded."]))
    coverage = _reviewer_coverage(reviewers, required)
    lines.extend(["", "Reviewer coverage"])
    if plan is None:
        lines.append("Mandatory coverage unavailable in this report.")
    lines.extend(coverage or ["No reviewer results recorded."])
    if other:
        lines.extend(["", "Other findings"] + other)
    # Under auto a lane denial is the fallback's to cover, so it never asks to wait.
    auto = plan is not None and plan["profile"] == "auto"
    ignored = {"security", ADVISORIES} if auto else set()
    unavailable_reviewer = any(
        result["state"] == "unavailable" and result["reviewer"] not in ignored and
        not (auto and result["reviewer"] == "supply-chain" and result.get("denied") == [ADVISORIES])
        for result in reviewers)
    unavailable_capability = plan is not None and any(
        observation["state"] == "unavailable" for key, observation in plan["capabilities"].items()
        if key not in ignored
    )
    if report["decision"] == "UNAVAILABLE" or unavailable_reviewer or unavailable_capability:
        lines.extend(["", WAIT_FOR_CAPABILITY])
    return "\n".join(lines)
