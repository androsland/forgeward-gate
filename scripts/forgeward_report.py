"""Render frozen gate plans and evaluated reports as plain text."""


STANDARD_WARNING = "The vulnerability review is missing. Run /forgeward:gate --full ASAP."
STANDARD_SCOPE = "The standard profile leaves vulnerability review pending."
WAIT_FOR_CAPABILITY = "Save reviewer calls by waiting for the known gap to change before rerunning."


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
        if result["agent_id"] is not None:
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
    if marker == "STANDARD_PASS":
        lines.extend(["", STANDARD_WARNING])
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
    unavailable_reviewer = any(result["state"] == "unavailable" for result in reviewers)
    unavailable_capability = plan is not None and any(
        observation["state"] == "unavailable" for observation in plan["capabilities"].values()
    )
    if report["decision"] == "UNAVAILABLE" or unavailable_reviewer or unavailable_capability:
        lines.extend(["", WAIT_FOR_CAPABILITY])
    return "\n".join(lines)
