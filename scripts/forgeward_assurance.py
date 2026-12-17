"""Read-only, additional pre-publication evidence checks. No marker authority."""
from pathlib import Path
import re
import subprocess
import tempfile
import time

import forgeward_policy as policy

require = policy.require
NAMESPACE = "forgeward-evidence-v1"


def check_approval(approval, plan):
    policy.fields(approval, "schema plan_id report_sha256 expires_at minimum producer public_key",
                  "approval")
    require(type(approval["schema"]) is int and approval["schema"] == 1, "invalid approval version")
    require(type(approval["expires_at"]) is int and time.time() < approval["expires_at"],
            "approval expired or missing expiry")
    minimum = approval["minimum"]
    ids = {key for checks in plan["required"].values() for key in checks}
    require(isinstance(minimum, dict) and set(minimum) == ids,
            "approval must name every required reviewer coverage ID")
    require(all(v in ("declared", "attested") for v in minimum.values()),
            "reviewer judgment supports declared or attested evidence only")
    if "attested" not in minimum.values():
        require(approval["producer"] is None and approval["public_key"] is None,
                "unexpected signer for declared evidence")
        return False
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]*",
                         policy.string(approval["producer"], "producer")), "invalid producer")
    require(re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+={0,2}",
                         policy.string(approval["public_key"], "public key")), "invalid public key")
    return True


def verify_signature(approval, raw, signature):
    # The single literal principal and public key come from the pinned approval.
    with tempfile.TemporaryDirectory(prefix="forgeward-verify-") as directory:
        allowed = Path(directory) / "allowed"
        allowed.write_bytes((approval["producer"] + " " + approval["public_key"] + "\n").encode("ascii"))
        try:
            result = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-I", approval["producer"], "-f", str(allowed),
                 "-n", NAMESPACE, "-s", str(signature.resolve(strict=True))],
                input=raw, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except FileNotFoundError as exc:
            raise ValueError("attested evidence requires a signature and OpenSSH ssh-keygen") from exc
        require(result.returncode == 0, "producer signature could not be verified")


def attestation(approval, path, signature, local, gate):
    raw = path.read_bytes()
    verify_signature(approval, raw, signature)
    signed = policy.parse(raw)
    policy.fields(signed, "schema producer issued_at expires_at bundle", "attestation")
    require(type(signed["schema"]) is int and signed["schema"] == 1 and
            signed["producer"] == approval["producer"], "wrong attestation version or producer")
    require(type(signed["issued_at"]) is int and type(signed["expires_at"]) is int and
            signed["issued_at"] <= time.time() < signed["expires_at"] <= approval["expires_at"],
            "attestation outside approved time window")
    independent = gate.recompute(signed["bundle"], approval["plan_id"], bundle=True)
    require(independent["decision"] == "PASS",
            "independent evidence decision " + independent["decision"])
    require(all(row["complete_pass"] for row in independent["reviewers"]),
            "independent evidence lacks a complete pass of every required reviewer")
    previous = {row["agent_id"] for row in local["reviewers"]}
    require(all(row["agent_id"] not in previous for row in independent["reviewers"]),
            "independent evidence reused local receipt")
    return signed["expires_at"], gate.sha(raw)


def assess(args, raw, gate):
    approval_raw = args.approval.read_bytes()
    require(gate.sha(approval_raw) == args.approval_sha256, "approval digest mismatch")
    approval = policy.parse(approval_raw)
    require(isinstance(approval, dict) and gate.sha(raw) == approval.get("report_sha256"),
            "approved local report digest mismatch")
    saved = policy.parse(raw)
    local = gate.recompute(saved, approval.get("plan_id"))
    require(saved["authorized"] and local["decision"] == "PASS",
            "local gate did not authorize this run")
    # The approval names every required coverage ID, and an auto fallback's PASS leaves a
    # vulnerability-review check that nobody completed.
    require(all(row["complete_pass"] for row in local["reviewers"]),
            "local evidence lacks a complete pass of every required reviewer")
    plan = local["plan"]
    needs_signature = check_approval(approval, plan)
    require(bool(args.attestation) == bool(args.signature) == needs_signature,
            "expected exactly the attestation and signature required by approval")
    expires = approval["expires_at"]
    signed_digest = None
    if needs_signature:
        expires, signed_digest = attestation(approval, args.attestation, args.signature, local, gate)
    marker = gate.observe(plan, local.get("security"), local.get("advisories"))
    require(time.time() < expires, "evidence expired during verification")
    return dict(schema=1, satisfied=True, marker_issued=False, plan_id=approval["plan_id"],
                approval_sha256=args.approval_sha256, report_sha256=approval["report_sha256"],
                observed=dict(repository=plan["repository"], base=plan["base"], head=plan["head"],
                              run_id=plan["run_id"], marker=marker),
                declared=sorted(approval["minimum"]),
                attested=sorted(k for k, v in approval["minimum"].items() if v == "attested"),
                producer=approval["producer"], attestation_sha256=signed_digest, expires_at=expires)


def run(args, raw, gate):
    try:
        result = assess(args, raw, gate)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError) as exc:
        result = dict(schema=1, satisfied=False, marker_issued=False, reason=str(exc))
    if args.json:
        gate.emit(gate.encoded(result).decode("ascii"))
    elif result["satisfied"]:
        gate.emit("Supplemental requirements satisfied. No marker issued.\n"
                  "Observed current repository, base, head, run and " + result["observed"]["marker"] +
                  " marker.\nDeclared coverage — " + ", ".join(result["declared"]) +
                  "\nRequired attested coverage — " + (", ".join(result["attested"]) or "none") +
                  "\nVerified producer — " + (result["producer"] or "none"))
    else:
        gate.emit("Supplemental requirements unsatisfied. No marker issued.\n" + ascii(result["reason"]))
    return 0 if result["satisfied"] else 1
