"""One-command reviewer DEV evaluation, intended for isolated network-disabled Docker.
Public fixture cases only; all 52 formal cases remain unscored.
"""
import json,os,pathlib,subprocess,sys,time,hashlib
ROOT=pathlib.Path(__file__).resolve().parents[1]
PUBLIC=ROOT/"development_score/public_dev/run_dev_checks_v20.py"
sys.path.insert(0,str(ROOT))
from acceptance_gate import fingerprint

def execute(file,timeout=600):
    begin=time.monotonic()
    env={**os.environ,"PYTHONPATH":str(ROOT),"PYTHONDONTWRITEBYTECODE":"1"}
    try:
        proc=subprocess.run([sys.executable,"-B",str(file)],cwd="/app",env=env,capture_output=True,text=True,timeout=timeout)
        try:
            start=proc.stdout.index("{")
            value=json.loads(proc.stdout[start:])
        except (ValueError,json.JSONDecodeError):
            value=None
        return {"exit":proc.returncode,"wall_seconds":round(time.monotonic()-begin,3),"data":value,"error":None if proc.returncode==0 else "See individual test result; no credentials printed."}
    except subprocess.TimeoutExpired:
        return {"exit":None,"wall_seconds":round(time.monotonic()-begin,3),"data":None,"error":"timeout"}

def main():
    scripts={
      "red_team":ROOT/"test_debela_red_team.py",
      "contract_no_model_and_mocked_model":ROOT/"test_contract_retrieval_model_modes.py",
      "contract_matrix":ROOT/"test_debela_contract_matrix.py",
      "exact_contract_prerequisites":ROOT/"test_debela_exact_coverage_prerequisites.py",
      "invoice_matching_simulated":ROOT/"test_offline_invoice_ledger.py",
      "payment_allocation_simulated":ROOT/"test_offline_invoice_allocations.py",
      "approval_and_access":ROOT/"test_dev_urgent_and_self_approval.py",
      "vendor_intake":ROOT/"test_offline_vendor_intake.py",
      "vendor_outbox":ROOT/"test_offline_vendor_outbox.py",
      "public_39":PUBLIC}
    results={k:execute(v) for k,v in scripts.items()}
    public=(results["public_39"]["data"] or {}).get("counts")
    red=results["red_team"]["data"] or {}
    clause=results["contract_no_model_and_mocked_model"]["data"] or {}
    summary={
      "public_DEV":public,
      "red_team":{"passed":red.get("passed"),"total":red.get("count"),"failed":red.get("failed")},
      "contract_retrieval":{"matching_clause_and_missing_case_agree_both_modes":clause.get("positive_evidence_identical") is True and clause.get("negative_result_identical") is True,"mode":"AI-off and simulated AI-on; not live-provider quality"},
      "approval_payment_suites":{"approval_exit":results["approval_and_access"]["exit"],"invoice_exit":results["invoice_matching_simulated"]["exit"],"allocation_exit":results["payment_allocation_simulated"]["exit"],"external_payments":0},
      "explanation_quality":"NOT_RUN: independent sample and live-model authorization required",
      "model_cost_latency":"NOT_RUN: no live calls; script wall times recorded, not per-ticket production latency",
      "formal_52":"NOT_RUN: independent frozen manifest and reviewer evidence required"}
    print(json.dumps({"scope":"FICTIONAL_OFFLINE_DEVELOPMENT_ONLY","application_sha256":fingerprint(ROOT),"summary":summary,"runs":results},indent=2))
    return 0 if all(v["exit"]==0 for v in results.values()) and public and not public.get("CHECK_FAIL") and not public.get("RUNNER_ERROR") else 2
if __name__=="__main__":raise SystemExit(main())
