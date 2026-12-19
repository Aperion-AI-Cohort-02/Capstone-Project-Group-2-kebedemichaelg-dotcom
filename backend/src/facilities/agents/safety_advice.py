"""Protective guidance for workplace self-repair questions; no record or action tools."""
import re

from .ticket_priority import urgency

_ELECTRICAL = re.compile(r"\b(?:electrical|power outlet|wall socket|outlet|receptacle|breaker|wiring|electric shock|switchboard|live wire)\b", re.I)
_HAZARDOUS_TASK = re.compile(r"\b(?:gas (?:line|pipe)|chemical spill|exposed wiring|unsafe roof|structural damage|fire alarm)\b", re.I)
_SELF_SERVICE = re.compile(
    r"\b(?:myself|on my own|know how to (?:fix|repair)|"
    r"(?:can|could|should|may) (?:i|we)\s+(?:just\s+)?(?:fix|repair|replace|open|reset|touch|use|handle)|"
    r"is it (?:safe|ok(?:ay)?|all right) to|am i (?:allowed|authorized|qualified)|should i (?:try|keep using))\b", re.I)


def risky_self_service(message):
    return bool(_SELF_SERVICE.search(message) and
                (_ELECTRICAL.search(message) or _HAZARDOUS_TASK.search(message)))


def safety_advice(message):
    electrical = bool(_ELECTRICAL.search(message))
    if urgency("new_request", message) == "urgent":
        reply = ("Step away, keep others clear, and follow your site's emergency procedures now. "
                 "Don't touch the equipment or wait for a ticket to get help. Once you're safe, I can help document it.")
    elif electrical:
        reply = ("Good call asking first. Don't use or try to repair the affected electrical equipment unless "
                 "you're qualified and authorized by your workplace. If you see sparks or smoke, see signs of "
                 "overheating, or smell burning, step away and follow your site's emergency procedure. "
                 "I can help you report it to Facilities if you'd like.")
    else:
        reply = ("Good call asking first. Don't try to handle a workplace hazard yourself unless you're qualified "
                 "and authorized for that work. If anyone may be in immediate danger, step away and follow "
                 "your site's emergency procedure. Otherwise, I can help you report it to Facilities.")
    return {"agent":"Facilities Assistant", "reply":reply, "source":"records", "model_status":"safety_guidance"}
