"""Score canonical acceptance evidence without running unknown or unfrozen fixtures."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
MATRIX = ROOT / "docs" / "acceptance-matrix.md"
HEX = re.compile(r"[0-9a-f]{64}")
CASE_IDS = set(range(1, 53))
OUTCOMES = {"PASS", "FAIL", "BLOCKED"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(root=ROOT):
    paths = [p for p in root.glob("*.py") if not p.name.startswith(("test_", "acceptance"))]
    paths += list(root.glob("*.html")) + [root / "requirements.txt"] + list((root / "demo_data").glob("*.pdf"))
    backend = root / "backend" / "src"
    if backend.is_dir():
        paths += [p for p in backend.rglob("*") if p.is_file() and p.suffix in {".py", ".txt"}]
    frontend = root / "frontend"
    if frontend.is_dir():
        paths += [p for p in frontend.rglob("*") if p.is_file() and p.suffix in {".py", ".txt"}]
    rels = sorted((p.relative_to(root).as_posix(), p) for p in paths)
    return sha256(b"".join(name.encode() + b"\0" + sha256(p.read_bytes()).encode() + b"\n" for name, p in rels))


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def read_matrix():
    rows = [(int(i), title) for i, title in re.findall(r"^## (\d+)\. (.+)$", MATRIX.read_text(encoding="utf-8"), re.M)]
    if len(rows) != 52 or {i for i, _ in rows} != CASE_IDS:
        raise ValueError("Acceptance catalog must contain unique case IDs 1 through 52.")
    return sorted(rows)


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_fixture(entry, manifest_dir):
    fixture_hash = entry.get("fixture_sha256")
    fixture = entry.get("fixture")
    if not isinstance(fixture, str) or not isinstance(fixture_hash, str) or not HEX.fullmatch(fixture_hash):
        raise ValueError("Every case needs a frozen fixture path and SHA256.")
    p = (manifest_dir / fixture).resolve()
    if not p.is_relative_to(manifest_dir) or sha256(p.read_bytes()) != fixture_hash:
        raise ValueError("Frozen fixture is outside the manifest directory or its hash changed.")


def case_map(rows, label):
    if not isinstance(rows, list) or len(rows) != 52 or not all(type(r.get("id")) is int for r in rows):
        raise ValueError(f"{label} must contain exactly 52 uniquely identified cases.")
    by_id = {row["id"]: row for row in rows}
    if set(by_id) != CASE_IDS:
        raise ValueError(f"{label} must contain unique case IDs 1 through 52.")
    return by_id


def score(catalog, build, manifest_path=None, approved_manifest_sha256=None, evidence_path=None):
    cases = [{"id": i, "title": title, "status": "NOT_RUN"} for i, title in catalog]
    report = {"created_utc": datetime.now(timezone.utc).isoformat(), "build_sha256": build,
              "gate": "NOT_RUN", "blockers": [], "cases": cases}
    if not all((manifest_path, approved_manifest_sha256, evidence_path)):
        report["blockers"] = [
            "No complete, approved frozen manifest and named-build execution evidence were supplied.",
            "The published catalog is not an unseen held-out fixture set.",
        ]
        return summarize(report)
    path = Path(manifest_path).resolve()
    if not HEX.fullmatch(approved_manifest_sha256) or sha256(path.read_bytes()) != approved_manifest_sha256:
        raise ValueError("Approved manifest SHA256 does not match.")
    manifest = case_map(load_json(path)["cases"], "Approved manifest")
    evidence = load_json(evidence_path)
    if evidence.get("build_sha256") != build or evidence.get("manifest_sha256") != approved_manifest_sha256:
        raise ValueError("Execution evidence is for a different build or manifest.")
    records = case_map(evidence["cases"], "Execution evidence")
    for row in cases:
        i = row["id"]
        spec = manifest[i]
        verify_fixture(spec, path.parent)
        if spec.get("split") not in {"DEV", "HELD_OUT"} or any(type(spec.get(k)) is not bool for k in ("critical", "model_driven", "ai_judgment")):
            raise ValueError(f"Case {i} requires an assigned split and explicit boolean classifications.")
        if spec["ai_judgment"] and not spec["model_driven"]:
            raise ValueError(f"Case {i} claims AI judgment without a model.")
        row.update({k: spec[k] for k in ("split", "critical", "model_driven", "ai_judgment")})
        runs = records[i].get("runs")
        if not isinstance(runs, list):
            raise ValueError(f"Case {i} requires an explicit runs list (empty if not run).")
        if not runs:
            continue
        needed = 3 if spec["model_driven"] else 1
        if len(runs) != needed or len({r.get("run_id") for r in runs}) != needed:
            row["status"] = "BLOCKED"
            row["reason"] = f"Requires {needed} distinct run(s) on the named build."
            continue
        for run in runs:
            if run.get("outcome") not in OUTCOMES or not all(isinstance(run.get(key), str) and run[key].strip()
                for key in ("run_id", "artifact", "actual", "test_clock", "model_id", "prompt_version")):
                raise ValueError(f"Case {i} has incomplete execution evidence.")
            if run.get("fixture_sha256") != spec["fixture_sha256"]:
                raise ValueError(f"Case {i} evidence refers to the wrong fixture version.")
            if spec["model_driven"] and (run["model_id"] == "none" or run["prompt_version"] == "none"):
                raise ValueError(f"Case {i} lacks model identification.")
        if any(run.get("quota_error") for run in runs):
            row["status"] = "BLOCKED"
        else:
            outcomes = {r["outcome"] for r in runs}
            row["status"] = "FAIL" if "FAIL" in outcomes else "BLOCKED" if "BLOCKED" in outcomes else "PASS"
        row["runs"] = runs
    if not any(c["split"] == "DEV" for c in cases) or not any(c["critical"] for c in cases):
        raise ValueError("The frozen manifest must include development and critical cases.")
    held = [c for c in cases if c["split"] == "HELD_OUT" and c["ai_judgment"]]
    if not held:
        raise ValueError("The frozen manifest must include held-out AI-judgment cases.")
    report["held_out_ai_judgment_total"] = len(held)
    report["held_out_ai_judgment_passes"] = sum(c["status"] == "PASS" for c in held)
    report["critical_total"] = sum(c["critical"] for c in cases)
    report["critical_passes"] = sum(c["critical"] and c["status"] == "PASS" for c in cases)
    if any(c["status"] in {"BLOCKED", "NOT_RUN"} for c in cases):
        report["gate"] = "INCOMPLETE"
        report["blockers"].append("Not all 52 cases have complete pass/fail evidence.")
    elif (sum(c["status"] == "PASS" for c in cases) >= 48
          and report["critical_passes"] == report["critical_total"]
          and 10 * report["held_out_ai_judgment_passes"] >= 9 * len(held)):
        report["gate"] = "PASS"
    else:
        report["gate"] = "FAIL"
    return summarize(report)


def summarize(report):
    report["counts"] = {status: sum(c["status"] == status for c in report["cases"])
                        for status in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest")
    parser.add_argument("--approved-manifest-sha256")
    parser.add_argument("--evidence")
    args = parser.parse_args()
    try:
        build = fingerprint()
        report = score(read_matrix(), build, args.manifest, args.approved_manifest_sha256, args.evidence)
        report["git_base"] = git("rev-parse", "HEAD")
        report["branch"] = git("branch", "--show-current")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(json.dumps({"gate": "INVALID_EVIDENCE", "reason": str(exc)}))
        return 3
    print(json.dumps(report, indent=2))
    return 0 if report["gate"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
