"""Read-only employee conversation recap; never queries tickets or executes actions."""
import json
import re

from .advisor_chat import SENSITIVE
from .prompt_loader import prompt


def recap(question, turns, use_gemini):
    base = {"agent": "Facilities Request Assistant", "source": "records"}
    safe_turns = []
    from .context_budget import bounded_turns
    for turn in bounded_turns(turns):
        speaker = turn.get("speaker")
        text = turn.get("text", "").strip()
        if speaker not in {"user", "assistant"} or not text or SENSITIVE.search(text):
            continue
        if text.startswith("[Private or unsupported text omitted") or text.casefold() == question.casefold():
            continue
        safe_turns.append({"speaker": speaker, "text": text})
    if not safe_turns:
        return {**base, "reply": "I don't have any earlier messages in this chat to recap yet."}
    if use_gemini and not SENSITIVE.search(question):
        from .gemini_contract import _explain
        try:
            reply = _explain(json.dumps({"question": question, "saved_chat": safe_turns}, ensure_ascii=False),
                             system_instruction=prompt("conversation_recap")).strip()
            if reply and len(reply) <= 650 and not "\n" in reply and not SENSITIVE.search(reply) and not re.match(r"[-*#]|\d+[.)]\s", reply):
                return {**base, "source": "gemini", "reply": reply}
        except Exception:
            pass
    return {**base, "reply": "I can see the saved messages above, but I can't put together a reliable recap right now."}
