"""Reproducible fictional development checks, never formal acceptance.
Run with python -B development_score/run.py from the checkout.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re 
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback
import time
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
INDIVIDUAL = [
    ("staff-roster", "test_demo_staff_roster.DemoStaffRosterTest", [
        "test_dry_run_creates_no_file_and_lists_six",
        "test_cli_applies_only_missing_and_outputs_no_passwords",
        "test_existing_disabled_account_is_not_reset_or_reenabled",
        "test_rejects_missing_or_duplicate_passwords_before_creating_db",
        "test_rejects_wrong_role_and_casefold_collision_without_creating_other_accounts",
        "test_invalid_json_never_echoes_payload"]),
    ("auth", "test_portal_auth_boundary.PortalAuthBoundaryTest", [
        "test_sign_in_uses_only_the_provisioned_store",
        "test_admin_invite_persists_after_fresh_app_and_cannot_be_reused",
        "test_production_cannot_run_demo_account_provisioning"]),
    ("runtime", "test_runtime_mode.RuntimeModeTest", [
        "test_non_demo_profiles_stop_before_storage_or_demo_flags",
        "test_demo_profile_configures_explicit_storage"]),
    ("notices", "test_ticket_notifications.TicketNotificationsTests", [
        "test_acknowledge_stops_escalation_and_only_owner_sees_status",
        "test_restart_escalates_only_once_and_backup_can_acknowledge",
        "test_closed_ticket_does_not_escalate_and_reopen_notifies",
        "test_routine_and_unverified_contacts",
        "test_owner_does_not_change_from_subsequent_observation"]),
    ("expiry", "test_draft_session_timeouts.IndependentTimeoutsTest", [
        "test_idle_session_locks_without_canceling_unsubmitted_draft",
        "test_expired_revision_cannot_be_resurrected_and_fresh_draft_has_no_old_data"]),
    ("invoice-evidence", "test_manager_evidence_resolution.ManagerEvidenceResolutionTest", [
        "test_conflict_uses_exact_linked_amounts_not_a_model_approval",
        "test_matching_amounts_dont_establish_completion",
        "test_missing_invoice_does_not_infer_payment",
        "test_distinguishes_missing_documents_from_failed_verification",
        "test_multiple_linked_invoices_require_an_id_before_comparison",
        "test_employee_cannot_see_resolution_evidence"]),
    ("restore-access", "test_restore_access_guard.TestRestoreAccessGuard", ["test_guard_stops_old_backup_and_accepts_reconciled_copy"]),
    ("filing", "test_demo_contract_filing.FictionalContractFilingTest", [
        "test_filing_requires_verified_signatures_and_exact_revision"]),
]
SCRIPTS = [
    ("contract-on-off", "test_contract_retrieval_model_modes.py"),
    ("invoice-posting-guard", "test_offline_invoice_ledger.py"),
    ("vendor-intake-guard", "test_offline_vendor_intake.py"),
    ("ticket-reliability", "test_ticket_reliability.py"),
    ("evidence-privacy", "test_evidence_privacy.py"),
    ("audit-integrity", "test_audit_checkpoint.py"),
    ("staff-access-workflow", "test_staff_access_workflow.py"),
    ("vendor-outbox-recovery", "test_offline_vendor_outbox.py"),
    ("offline-schedule", "test_offline_schedule.py"),
    ("offline-finance-followups", "test_offline_finance_followups.py"),
    ("manager-approval-guard", "test_manager_approvals.py"),
    ("urgent-self-approval-partial", "test_dev_urgent_and_self_approval.py"),
]

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def snapshot(target):
    # No real data, environment files, working databases, caches or credentials.
    paths = list(ROOT.glob("*.py")) + list(ROOT.glob("*.html")) + [ROOT / "requirements.txt"]
    for folder in ("backend", "frontend"):
        paths += [p for p in (ROOT / folder).rglob("*") if p.suffix in {".py", ".txt", ".html", ".css", ".js"}]
    paths += [p for p in (ROOT / "demo_data").glob("*") if p.name.startswith(
        ("contract-DEMO-", "invoice-DEMO-", "quote-DEMO-", "facility-catalog-seed."))]
    paths += [ROOT / "data/fixtures/layout_b_budget.csv", ROOT / "data/fixtures/budget_expected.xlsx",
              ROOT / "test_fixtures/classroom_mode.py"]
    entries = {}
    for p in sorted(set(paths)):
        if not p.is_file() or p.is_symlink() or not p.resolve().is_relative_to(ROOT):
            continue
        rel = p.relative_to(ROOT)
        if any(part.startswith(".") for part in rel.parts):
            continue
        to = target / rel
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, to)
        entries[rel.as_posix()] = digest(to)
    return entries

def child(kind, name, sandbox):
    denied = []
    sandbox = Path(sandbox).resolve()
    temp = sandbox / "tmp"
    tempfile.tempdir = str(temp)
    def guard(event, args):
        # No TCP/UDP/model calls, including attempted calls caught by application.
        # CPython's Windows asyncio self-pipe uses a private socketpair.
        # Permit this literal loopback connection only from stdlib socketpair,
        # never a user/application TCP connection (even to localhost).
        if event == "socket.connect":
            endpoint = args[1]
            frame = sys._getframe(1)
            while frame:
                code = frame.f_code
                if (code.co_name in {"socketpair", "_fallback_socketpair"} and
                    Path(code.co_filename).resolve() == Path(sys.base_prefix) / "Lib" / "socket.py"
                    and isinstance(endpoint, tuple) and endpoint[0] in {"127.0.0.1", "::1"}):
                    return
                frame = frame.f_back
        if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                     "socket.gethostbyaddr", "socket.sendto", "subprocess.Popen", "os.system",
                     "os.startfile", "os.exec", "os.spawn"}:
            denied.append(event)
            raise RuntimeError("External action prohibited during development scoring")
        if event == "sqlite3.connect":
            path = str(args[0])
            if path != ":memory:" and not Path(path).resolve().is_relative_to(sandbox):
                denied.append(event)
                raise RuntimeError("SQLite access outside disposable snapshot prohibited")
    sys.addaudithook(guard)
    output = io.StringIO()
    status, reason = "BLOCKED", "No verification result"
    diagnostics = []
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            if kind == "individual":
                suite = unittest.defaultTestLoader.loadTestsFromName(name)
                result = unittest.TextTestRunner(stream=output, verbosity=2).run(suite)
                if result.testsRun != 1 or result.skipped or result.expectedFailures or result.unexpectedSuccesses:
                    status, reason = "BLOCKED", "Named check absent, skipped or nonstandard outcome"
                elif result.errors:
                    status, reason = "BLOCKED", "Test/setup raised a runtime or import error"
                    for _, details in result.errors:
                        # Only exception type and source basenames/line numbers, no values.
                        frames = re.findall(r'File "[^"]*[/\\]([^"/\\]+)", line (\d+)', details)
                        diagnostics.extend(f"{file}:{line}" for file, line in frames[-3:])
                        diagnostics.append(details.strip().splitlines()[-1].split(":")[0])
                elif result.failures:
                    status, reason = "FAIL", "Test assertion failed"
                elif result.wasSuccessful():
                    status, reason = "PASS", "Exactly one named unittest completed successfully"
            else:
                runpy.run_path(name, run_name="__main__")
                status, reason = "PASS", "Full script completed without assertion or runtime error"
    except SystemExit as exc:
        if kind == "script" and exc.code in (0, None):
            status, reason = "PASS", "Full script explicitly exited successfully"
        elif kind == "script" and name == "test_staff_access_workflow.py" and exc.code == 1:
            status, reason = "FAIL", "Named staff workflow reported at least one failed check"
        else:
            status, reason = "BLOCKED", "Script exited without confirmed complete result"
    except AssertionError:
        status, reason = "FAIL", "Script assertion failed"
    except BaseException as exc:
        status, reason = "BLOCKED", "Script did not complete: " + type(exc).__name__
        diagnostics.extend(f"{Path(frame.filename).name}:{frame.lineno}" for frame in traceback.extract_tb(exc.__traceback__)[-3:])
        if isinstance(exc, ModuleNotFoundError):
            diagnostics.append("Missing module: " + str(exc.name))
    if denied:
        status, reason = "BLOCKED", "Attempted prohibited operation: " + ", ".join(sorted(set(denied)))
    # Output may contain synthetic credentials; keep raw logs out of report.
    detail = {"outcome": status, "reason": reason, "denied_events": sorted(set(denied)), "diagnostics": diagnostics}
    if kind == "script" and name == "test_staff_access_workflow.py":
        # These are the script's explicit named check outcomes, not independent processes.
        data = output.getvalue()
        parsed = [{"outcome": m.group(1), "check_name": m.group(2)}
                  for m in re.finditer(r"^(PASS|FAIL) ([^\r\n]{1,200})$", data, re.M)]
        summary = re.search(r"^RESULT: (\d+)/(\d+) passed$", data, re.M)
        if summary and len(parsed) == int(summary.group(2)) and sum(x["outcome"] == "PASS" for x in parsed) == int(summary.group(1)):
            detail["named_shared_flow_checks"] = parsed
        elif status == "PASS":
            detail.update(outcome="BLOCKED", reason="Staff shared-flow result count did not reconcile")
    print(json.dumps(detail))

def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "development_score" / "results.json")
    parser.add_argument("--trusted-deps", type=Path, action="append", default=[], help="Explicit existing offline dependency directory; never inherit arbitrary PYTHONPATH")
    parser.add_argument("--only", help="Run matching development IDs for diagnosis, not the full score")
    args = parser.parse_args()
    trusted_deps = []
    for path in args.trusted_deps:
        location = path.resolve()
        if not location.is_dir():
            parser.error("Trusted dependency directory does not exist")
        trusted_deps.append(str(location))
    dependency_evidence = []
    for directory in trusted_deps:
        root = Path(directory)
        files = [root / "PIL" / "__init__.py", *root.glob("pillow-*.dist-info/METADATA")]
        dependency_evidence.append({"directory": directory,
            "pillow_files_sha256": {p.relative_to(root).as_posix(): digest(p) for p in files if p.is_file()}})
    results = []
    with tempfile.TemporaryDirectory(prefix="facilities-development-score-") as directory:
        base = Path(directory).resolve()
        snap = base / "source"
        snap.mkdir()
        entries = snapshot(snap)
        source_hash = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
        for kind, check_id, name in [
            ("individual", prefix + "." + method.removeprefix("test_"), module + "." + method)
            for prefix, module, methods in INDIVIDUAL for method in methods
        ] + [("script", label, script) for label, script in SCRIPTS]:
            if args.only and not re.search(args.only, check_id):
                continue
            start = time.monotonic()
            target = name.split(".")[0] + ".py" if kind == "individual" else name
            row = dict(id=check_id, kind=kind, source=name, source_sha256=entries.get(target))
            if target not in entries:
                row.update(outcome="BLOCKED", reason="Source file absent from isolated snapshot")
            else:
                # Entire copied source and a disposable temp folder per check.
                box = base / ("check-" + str(len(results)))
                shutil.copytree(snap, box)
                (box / "tmp").mkdir()
                env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH", "SYSTEMDRIVE") if k in os.environ}
                packages = [p for p in sys.path if p and Path(p).name.lower() == "site-packages"]
                env.update(PYTHONPATH=os.pathsep.join([str(box), *trusted_deps, *packages]), TEMP=str(box / "tmp"), TMP=str(box / "tmp"),
                    USERPROFILE=str(box), HOME=str(box), LANGSMITH_TRACING="false",
                    LANGCHAIN_TRACING_V2="false", FACILITIES_RUNTIME_MODE="demo",
                    FACILITIES_SPLIT_DATA_DIR=str(box / "tmp" / "data"),
                    FACILITIES_GMAIL_AUTO_INTAKE="0", FACILITIES_GMAIL_TEST_INTAKE="0",
                    FACILITIES_ADVISOR_CHAT_GEMINI="0", FACILITIES_GEMINI_DEMO="0")
                try:
                    proc = subprocess.run([sys.executable, "-B", "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); from run import child; sys.path.pop(0); child(*sys.argv[2:])",
                        str(Path(__file__).parent), kind, name, str(box)],
                        cwd=box, env=env, capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=180)
                    if proc.returncode:
                        row.update(outcome="BLOCKED", reason=f"Child process exited {proc.returncode}")
                    else:
                        row.update(json.loads(proc.stdout.strip().splitlines()[-1]))
                except subprocess.TimeoutExpired:
                    row.update(outcome="BLOCKED", reason="Child process exceeded 180 seconds")
                except (OSError, ValueError, IndexError):
                    row.update(outcome="BLOCKED", reason="Child could not produce a valid result")
            row["seconds"] = round(time.monotonic() - start, 2)
            results.append(row)
            print(f"{row['kind']:10} {row['outcome']:7} {row['id']}", flush=True)
    counts = {}
    for kind in ("individual", "script"):
        rows = [r for r in results if r["kind"] == kind]
        counts[kind] = {label: sum(r["outcome"] == label for r in rows) for label in ("PASS", "FAIL", "BLOCKED")}
        counts[kind]["total"] = len(rows)
        counts[kind]["pass_pct_all_planned"] = round(100 * counts[kind]["PASS"] / len(rows), 2) if rows else None
        print(f"{kind}: {counts[kind]['PASS']}/{len(rows)} passed, "
              f"{counts[kind]['FAIL']} failed, {counts[kind]['BLOCKED']} blocked "
              f"({counts[kind]['pass_pct_all_planned']}% of planned checks)")
    report = dict(scope="DEVELOPMENT_ONLY_FICTIONAL_OFFLINE", selection=args.only or "all", formal_acceptance="NOT_RUN",
        utc=datetime.now(timezone.utc).isoformat(), python=sys.version.split()[0],
        snapshot_sha256=source_hash, snapshot_files=entries, runner_sha256=digest(Path(__file__)),
        trusted_dependency_roots=dependency_evidence, counts=counts, results=results)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Formal acceptance NOT RUN. Development evidence:", args.output)
    return 0 if all(r["outcome"] == "PASS" for r in results) else 2

if __name__ == "__main__":
    sys.exit(run())




