"""Shared priority rules based on saved reports, not model output."""
import re

CLOSED_STATUSES = {"closed", "finished", "rejected", "work_verified", "closed_verified"}
ATTENTION_STATUSES = {"paused_for_approval", "quote_received", "diagnosis_to_schedule"}
HAZARD = re.compile(
    r"\b(?:sparking|smoke|on fire|fire\s+reported|immediate danger|flooding|"
    r"gas\s+(?:leak|odor|odour|smell)|(?:smell(?:s|ing|ed)?|odor|odour)\s+(?:of\s+|like\s+)?(?:natural\s+)?gas|"
    r"water(?:\s+\w+){0,3}\s+(?:pouring|gushing)(?:\s+\w+){0,3}\s+(?:ceiling|wall|overhead|light fixture)|"
    r"(?:ceiling|wall|light fixture)(?:\s+\w+){0,4}\s+(?:pouring|gushing)\s+water|"
    r"arcing|exposed\s+live\s+wir(?:e|es|ing)|"
    r"(?:carbon monoxide|co)\s+(?:alarm|detector)\s+(?:is\s+)?(?:going off|sounding|alarming))\b", re.I)
NEGATED = re.compile(r"\b(?:no|not|never|without|no longer|don.t|do not|can.t|cannot)\s+"
                     r"(?:(?:currently|any|visible|detect|notice|see|a|signs? of)\s+)*$", re.I)
HYPOTHETICAL = re.compile(r"^\s*(?:what if|suppose|hypothetically|fictional scenario)\b", re.I)
PAST = re.compile(r"\b(?:yesterday|last (?:night|week|shift)|earlier|previously)\b", re.I)
RESOLVED = re.compile(r"\b(?:now\s+(?:repaired|fixed|resolved|stopped)|(?:has|have)\s+(?:stopped|been repaired)|"
                      r"no longer\s+(?:sparking|smoking|flooding|leaking)|(?:was|were)\s+(?:repaired|fixed|resolved))\b", re.I)
CONTRADICTED = re.compile(r"\b(?:still|again|resumed|not\s+(?:fixed|repaired|resolved))\b", re.I)
SAFETY_EVIDENCE = "The open work order reports a potential immediate hazard; current conditions are not verified."
SAFETY_ACTION = ("Have onsite Facilities confirm the report from a safe location. "
                 "If anyone may be in immediate danger, follow site emergency procedures now; don't wait for verification.")


def employee_intake_guidance(description, *, access_issue=False):
    """Immediately useful guidance; it neither dispatches nor verifies an incident."""
    if urgency("new_request", description) == "urgent":
        return ("If there's an immediate danger, move to a safe area and follow your site's emergency procedures. "
                "Don't wait for this ticket to get help.")
    if access_issue:
        return ("If you need access now, contact onsite Security or the front desk so they can verify your identity and help. "
                "You don't need to wait for this ticket.")
    return None


def hazard_signal(description):
    report = str(description or "")
    if HYPOTHETICAL.search(report):
        return None
    matches = [match for match in HAZARD.finditer(report)
               if not NEGATED.search(report[max(0, match.start() - 65):match.start()])]
    if not matches:
        return None
    resolution = list(RESOLVED.finditer(report))
    if (len(matches) == 1 and resolution and resolution[-1].start() > matches[-1].start()
            and PAST.search(report[:resolution[-1].start()])
            and not CONTRADICTED.search(report[resolution[-1].end():])):
        return "reported_resolved"
    return "active_or_unverified"


def urgency(status, description):
    if status in CLOSED_STATUSES:
        return "none"
    signal = hazard_signal(description)
    if signal == "active_or_unverified":
        return "urgent"
    return "attention" if signal == "reported_resolved" or status in ATTENTION_STATUSES else "routine"
