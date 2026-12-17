from pathlib import Path


MODEL_ID = "gemini-3.5-flash-lite"


def _explain(prompt: str) -> str:
    """Call Gemini with curated fictional tool facts, never raw submissions."""
    from google import genai
    from google.genai import types

    env_file = Path(__file__).with_name(".env")
    key = ""
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "GEMINI_API_KEY":
            key = value.strip().strip('"').strip("'")
            break
    if not key:
        raise RuntimeError("Gemini API key is not configured")

    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=20000, retry_options=types.HttpRetryOptions(attempts=1)))
    response = client.models.generate_content(
        model=MODEL_ID,
        contents=prompt,
    )
    return (response.text or "").strip()


def explain_contract(answer: str, citation: str) -> str:
    return _explain(
        "Explain this fictional contract finding in one sentence using only these facts. "
        "Do not add terms, dates, or amounts.\n"
        f"Finding: {answer}\nSource: {citation}"
    )


def explain_maintenance(asset: str, lookup_status: str, coverage: str, minimum: str, source: str, stage: str = "Manager approval not yet recorded.", finding: str = "") -> str:
    return _explain(
        "Suggest one non-operational coordination next step for a fictional Facilities request. "
        "Use only the facts below. Do not invent a diagnosis, contract coverage, fee, "
        "schedule, approval, or completed action. No technical repair instructions.\n"
        f"Category: {asset}\nSaved reference status: {lookup_status}\n"
        f"Contract treatment: {coverage}\nLabor-only minimum USD (blank means unknown): {minimum}\n"
        f"Verified contract evidence: {source}\n"
        f"Contract Specialist finding: {finding}\n"
        f"Current workflow stage: {stage}\n"
        "Recommend the next step for this stage, not an earlier step. For diagnosis-only approval, "
        "recommend arranging diagnosis, then obtaining written findings and a separate itemized "
        "repair quote. Never imply repair authorization, dispatch, booking, or payment."
    )


def explain_invoice(approved, invoiced, difference, status: str, source: str) -> str:
    return _explain(
        "Explain this fictional invoice comparison in one short sentence. "
        "Copy the exact amounts and variance. Do not recalculate, authorize payment, "
        "or claim that an expense was posted.\n"
        f"Approved USD: {approved}\nInvoiced USD: {invoiced}\n"
        f"Difference USD (invoiced minus approved): {difference}\n"
        f"Status: {status}\nSources: {source}"
    )
