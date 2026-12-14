"""Resolve one Codex spawn policy. stdin: operator JSON line, then list_agent_models text."""

import json
import re
import sys


# A family is one token. A suffix such as -preview or -latest must never
# become a version of that family. Return the catalog key, never rebuild it.
PRERELEASE = re.compile(
    r"\b(?:preview|experimental|alpha|beta|pre[ -]?release|unstable|release[ -]?candidate|rc[0-9]*)\b",
    re.I,
)
FAMILY = re.compile(r"[a-z][a-z0-9]*")
VERSIONED = re.compile(r"gpt-([0-9]+(?:\.[0-9]+)*)-([a-z][a-z0-9]*)")
ROW = re.compile(r"- `([a-z0-9._-]+)`: (.*?)Reasoning efforts: ([^.]+)\.")
EFFORT = re.compile(r"([a-z]+)(?: \(default\))?")


def valid_family(name):
    return FAMILY.fullmatch(name) and name != "latest" and not PRERELEASE.fullmatch(name)


def stable_id(name):
    match = VERSIONED.fullmatch(name)
    return match if match and valid_family(match[2]) else None


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def read_policy(line):
    try:
        policy = json.loads(line, object_pairs_hook=unique_object)
    except ValueError:
        raise ValueError("invalid reviewer policy: provide one JSON object with unique keys") from None
    if not isinstance(policy, dict) or set(policy) - {"model", "fallbacks"}:
        raise ValueError("reviewer policy accepts only model and fallbacks")
    if "model" in policy:
        model = policy["model"]
        if not isinstance(model, str) or not stable_id(model):
            raise ValueError("reviewer policy model must be an exact stable gpt-<version>-<family> ID")
    fallbacks = policy.get("fallbacks", [])
    if not isinstance(fallbacks, list) or any(
        not isinstance(item, str) or not (stable_id(item) or valid_family(item))
        for item in fallbacks
    ):
        raise ValueError("reviewer policy fallbacks must be a list of exact stable IDs or family names")
    return policy.get("model", "terra"), fallbacks


def read_catalog(lines):
    header = next(lines, "").strip()
    if not re.fullmatch(r"Available model overrides(?: \([^()]*\))?:", header):
        raise ValueError("missing or invalid catalog header: supply the complete list_agent_models response")
    seen = set()
    eligible = {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        row = ROW.fullmatch(line)
        if not row:
            raise ValueError(f"unrecognized catalog row {number}: check list_agent_models format")
        model, description, efforts = row.groups()
        if model in seen:
            raise ValueError(f"duplicate catalog ID {model}: request a fresh catalog")
        seen.add(model)
        supported = set()
        for token in efforts.split(","):
            effort = EFFORT.fullmatch(token.strip())
            if not effort:
                raise ValueError(f"invalid catalog efforts for {model}: check list_agent_models format")
            supported.add(effort[1])
        match = stable_id(model)
        if not match or "medium" not in supported or PRERELEASE.search(description):
            continue
        version, family = match.groups()
        eligible[model] = (family, tuple(int(part) for part in version.split(".")))
    if not seen:
        raise ValueError("missing or empty catalog: use a Codex session with list_agent_models")
    return eligible


def resolve(primary, fallbacks, eligible):
    for index, selector in enumerate([primary] + fallbacks):
        if stable_id(selector):
            if selector not in eligible:
                continue
            model = selector
            reason = f"override {selector}"
        else:
            candidates = [(version, name) for name, (family, version) in eligible.items()
                          if family == selector]
            if not candidates:
                continue
            model = max(candidates)[1]
            reason = f"default newest stable {selector} supporting medium"
        if index:
            reason = (f"FALLBACK #{index} ({selector}): {primary} unavailable or ineligible "
                      "at medium")
        return {"model": model, "reasoning_effort": "medium", "fork_turns": "none", "reason": reason}
    raise ValueError(f"no eligible stable reviewer for {primary} or approved fallbacks at medium: "
                     "check list_agent_models and the operator policy, then start a new run")


def main():
    try:
        primary, fallbacks = read_policy(sys.stdin.readline())
        print(json.dumps(resolve(primary, fallbacks, read_catalog(sys.stdin))))
    except ValueError as error:
        sys.exit(f"forgeward: {error}")


if __name__ == "__main__":
    main()
