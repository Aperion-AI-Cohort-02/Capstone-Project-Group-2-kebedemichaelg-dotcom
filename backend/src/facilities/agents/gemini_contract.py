import os
from time import monotonic, sleep

from .prompt_loader import prompt
from ..config import runtime_variables


MODEL_ID = "gemini-3.5-flash-lite"


def _explain(prompt: str, *, system_instruction: str | None = None) -> str:
    """Call Gemini for fictional demo content; no tools are attached."""
    from google import genai
    from google.genai import errors, types

    key = runtime_variables().get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Gemini API key is not configured")

    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=20000, retry_options=types.HttpRetryOptions(attempts=1)))
    config = types.GenerateContentConfig(system_instruction=system_instruction) if system_instruction else None
    started = monotonic()
    try:
        response = client.models.generate_content(model=MODEL_ID, contents=prompt, config=config)
    except errors.APIError as error:
        # Never loop on quota exhaustion. Only retry a short wait Google explicitly gave us.
        if os.getenv("FACILITIES_SPLIT_MODE") != "1" or error.code != 429:
            raise
        headers = getattr(error.response, "headers", {})
        try:
            delay = float(headers.get("Retry-After", ""))
        except (TypeError, ValueError):
            delay = -1
        # Leave time for one more 20-second call inside the frontend's 28-second window.
        if not (0 <= delay <= 2 and monotonic() - started + delay <= 5):
            raise
        sleep(delay)
        response = client.models.generate_content(model=MODEL_ID, contents=prompt, config=config)
    return (response.text or "").strip()


def explain_contract(answer: str, citation: str) -> str:
    return _explain(prompt("explain_contract", answer=answer, citation=citation))


def explain_maintenance(asset: str, lookup_status: str, coverage: str, minimum: str, source: str, stage: str = "Manager approval not yet recorded.", finding: str = "") -> str:
    return _explain(prompt("explain_maintenance", **locals()))


def explain_invoice(approved, invoiced, difference, status: str, source: str) -> str:
    return _explain(prompt("explain_invoice", **locals()))
