"""What the ferry line's notices say about each winter service: running, out of season or interrupted.

A notice only counts when it plainly says something about today. Plans ("the windsled will start
Monday"), conditions ("until the ice road opens") and passing mentions ("windsled hotline") say
nothing. Every rule works on one clause, so "the ferry has ended and the windsled is running" is
read as two separate statements.
"""

import re
from typing import Dict, List, NamedTuple, Optional, Set

ON, OFF, PAUSED, RESUMED = "on", "off", "paused", "resumed"

SERVICES = {
    "ferry": r"\b(?:ferry|ferries)\b",
    "windsled": r"\bwindsleds?\b",
    "ice_road": r"\bice road\b",
}
ANY_SERVICE = "|".join(SERVICES.values())
DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|" \
        r"jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b"

# ---------- splitting a notice into clauses ----------

JOINERS = r"[,;:()]|\s[-–—]+\s|\b(?:and|or|but|so|however|then|while|because|since|now that)\b|\b(?=nor\b)"
CONDITION = r"(?:until|when|once|if|before|unless|after|as soon as)"
# "Until spring" belongs to its clause; "until the ice road opens" is a clause of its own.
CLAUSE_BREAK = re.compile(rf"{JOINERS}|\b(?={CONDITION}\b[^.,;:!?]*(?:{ANY_SERVICE}))")
CONDITIONAL = re.compile(rf"^{CONDITION}\b")
# "The ferry" in "the ferry and windsled are not running": it shares the next clause's verb.
BARE_SUBJECT = re.compile(
    rf"^(?:(?:the|both|neither|nor|either|no|all)\s+)*(?:{ANY_SERVICE})(?:\s+(?:service|trips))?$"
)

# ---------- what a clause says ----------

NEGATIVE = r"(?:\bnot|\bno|\bnever|\bneither|\bnor|n't|\byet to)\b"
PLANNED = (r"\b(?:will|may|might|could|should|would|can|expect\w*|anticipat\w*|plan\w*|hop(?:e|es|ing)|likely|"
           r"possibl[ey]|going to|(?:scheduled|about|set|due|ready) to)\b")
LATER = re.compile(
    rf"\b(?:soon|tomorrow|next (?:week|month|{DAY}))\b|"
    rf"\b(?:starting|beginning|effective|by)\s+(?:on\s+)?(?:{DAY}|{MONTH}|\d)"
)
TODAY = re.compile(r"\b(?:today|now|currently|this (?:morning|afternoon))\b")
NEAR = r"\W+(?:[\w/']+\W+){0,3}?"  # at most three words in between

RESTARTED = r"\b(?:resumed|restarted|reopened|(?:running|operating|open|started) again|back in (?:service|operation))\b"
STARTED = r"\b(?:started|begun|began|commenced|launched|opened|open)\b"
STARTING = r"\b(?:starts?|starting|begins?|beginning|opens|opening|resum(?:e|es|ing)|reopens?)\b"
RUNNING = (r"\b(?:running|operating|in (?:service|operation|effect)|available|underway|switched to)\b|"
           r"\bcontinu(?:es?|ing) to (?:run|operate)\b")
RUNS = r"\b(?:run|runs|operates?)\b"
ENDED = (r"\b(?:ended|done|finished|concluded|completed?|wrapped up|come to an end|"
         r"no longer (?:runs?|running(?! late| behind)|operat(?:es?|ing)|in service|open))\b|"
         r"\bover\b(?=\W*$|\s+(?:for|until)\b)")
STOPPED = r"\b(?:stopped|ceased|shut down|discontinued|suspended|cancell?ed|closed|off)\b"

# These make a stop seasonal, or show that it is only an interruption.
FOR_SEASON = re.compile(
    r"\b(?:for|of) (?:the|this) (?:\w+ )?(?:season|winter|year)\b|"
    r"\buntil (?:the |next |early |late )*(?:spring|season|year|march|april)\b"
)
FOR_NOW = re.compile(
    r"\b(?:today|tonight|tomorrow|this (?:morning|afternoon|evening)|(?:the|rest of the) (?:day|night|evening)|"
    r"temporar\w*|winds?|windy|weather|fog|storms?|waves?|visibility|mechanical|medical|until further notice)\b"
)
LAST_TRIP = re.compile(r"\b(?:made|had) (?:its|their|the) last\b.*\bseason\b|"
                       r"\blast\b.*\bseason\b.*\b(?:was|were|ran|left|departed)\b|"
                       r"\blast\b.*\b(?:was|were|ran|left|departed)\b.*\bseason\b")
# The end of these is not the end of the service itself.
SOMETHING_ELSE = re.compile(
    r"\b(?:office|terminal|store|shop|dock|parking|lot|restrooms?|repairs?|maintenance|work|construction|"
    r"inspections?|project|schedules?|hours|delays?|cancellations?|disruptions?|sales?)\b|"
    r"\b(?:summer|fall|autumn|spring|holiday)\s+(?:ferry\s+)?(?:season|service|trips)\b"
)
FACILITY = re.compile(r"\b(?:office|terminal|store|shop|dock|parking|lot|restrooms?|hotline)\b")
LATE_START = re.compile(r"\b(?:start|opening|launch)\b.*\b(?:delayed|postponed)\b|"
                        r"\b(?:delayed|postponed)\b.*\b(?:start|opening|launch)\b")
SOME_VEHICLES = re.compile(r"\bclosed to (?:\w+ )?(?:trucks|semis|vehicles over)\b")
INTERRUPTED = re.compile(r"\b(?:cancell?ed|suspended|delayed)\b")


class Clause(NamedTuple):
    text: str
    services: Set[str]
    says: Optional[str]  # ON, OFF (out of season), PAUSED (interrupted), RESUMED or None


def _said(pattern: str, clause: str) -> Optional[str]:
    """How the clause uses the pattern: "yes", "no" (negated), "planned", or None if it doesn't."""
    if not re.search(pattern, clause):
        return None
    if re.search(rf"{NEGATIVE}{NEAR}(?:{pattern})|^(?:neither|nor)\b", clause):
        return "no"
    if re.search(rf"{PLANNED}{NEAR}(?:{pattern})", clause) or LATER.search(clause):
        return "planned"
    return "yes"


def _ending(clause: str, seasonal: bool) -> Optional[str]:
    if LAST_TRIP.search(clause):
        return OFF
    ended = _said(ENDED, clause)
    if ended == "no":
        return ON
    if ended == "yes":
        return PAUSED if FOR_NOW.search(clause) and not seasonal else OFF
    return OFF if seasonal and _said(STOPPED, clause) == "yes" else None


def _says(clause: str, service: str, named: bool) -> Optional[str]:
    if CONDITIONAL.search(clause) or FACILITY.search(clause):
        return None
    seasonal = bool(FOR_SEASON.search(clause))
    if LATE_START.search(clause):
        return OFF
    if not SOMETHING_ELSE.search(clause):
        ending = _ending(clause, seasonal)
        if ending:
            return ending

    started = {_said(p, clause) for p in (RESTARTED, STARTED, STARTING)}
    running = {_said(p, clause) for p in (RUNNING, RUNS)}
    if "no" in started:
        return OFF
    if "no" in running or (named and re.search(rf"\b(?:no|not)\s+(?:the\s+)?(?:{SERVICES[service]})", clause)):
        if seasonal:
            return OFF
        # Only the ferry has a schedule of its own to fall back on, so a bare "not running" means an
        # interruption for the ferry, but "not in season" for the windsled and the ice road.
        return PAUSED if service == "ferry" or FOR_NOW.search(clause) else OFF
    if _said(RESTARTED, clause) == "yes":
        return RESUMED
    if INTERRUPTED.search(clause) and _said(INTERRUPTED.pattern, clause) == "yes":
        return PAUSED
    if service == "ice_road" and _said(STOPPED, clause) == "yes" and not SOME_VEHICLES.search(clause):
        return OFF
    if "yes" in (_said(STARTED, clause), _said(RUNNING, clause)):
        return ON
    today = TODAY.search(clause) and not LATER.search(clause)
    if today and (_said(STARTING, clause) or _said(RUNS, clause) or _said(RUNNING, clause)):
        return None if re.search(r"\b(?:may|might|could|hop(?:e|es|ing))\b", clause) else ON
    if _said(RUNS, clause) == "yes" and not re.search(rf"\b(?:{CONDITION}|usually|typically|during)\b", clause):
        return ON
    return None


def _normalize(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"\bwind[ -]sled", "windsled", text)
    text = re.sub(r"\bice[ -]?road\b", "ice road", text)
    text = re.sub(r"\bcannot\b", "can not", text)
    return re.sub(r"\bup and running\b", "running", text)


def _named(clause: str) -> List[str]:
    """Services in the clause, in order. The ferry line may be speaking about another service."""
    found = {s: re.search(p, clause) for s, p in SERVICES.items()}
    names = sorted((s for s in found if found[s]), key=lambda s: found[s].start())
    if len(names) > 1 and re.search(r"\bferry line\b", clause):
        names.remove("ferry")
    return names


def clauses(text: str) -> List[Clause]:
    out: List[Clause] = []
    subject: Set[str] = set()
    for sentence in re.split(r"[.!?]+(?:\s+|$)|\n+", _normalize(text)):
        if not re.match(r"\s*(?:it|they)\b", sentence):
            subject = set()
        waiting, waiting_for = "", set()
        for part in CLAUSE_BREAK.split(sentence):
            part = part.strip()
            if not part:
                continue
            names = _named(part)
            if names and BARE_SUBJECT.match(part):
                waiting, waiting_for = f"{waiting} {part}".strip(), waiting_for | {names[0]}
                continue
            if names:
                subject = {names[0]}
            elif not subject and not waiting_for and re.search(r"\b(?:service|trips|crossings|we)\b", part):
                subject = {"ferry"}  # The notices are the ferry line's own.
            services = subject | waiting_for if names or not waiting_for else waiting_for
            subject = services
            part = f"{waiting} {part}".strip()
            waiting, waiting_for = "", set()
            out += [Clause(part, {s}, _says(part, s, bool(names))) for s in sorted(services)] or [
                Clause(part, set(), None)]
        if waiting:
            out += [Clause(waiting, {s}, _says(waiting, s, True)) for s in sorted(waiting_for)]
    return out


def summarize(found: List[Clause]) -> Dict[str, Set[str]]:
    """Everything said about each service. News that a service resumed replaces the rest."""
    said = {s: {c.says for c in found if s in c.services and c.says} for s in SERVICES}
    return {s: {ON} if RESUMED in v else v for s, v in said.items()}
