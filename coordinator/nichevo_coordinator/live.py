"""Advisories (madferry.com/weather-alerts) and current service status."""

import datetime as dt
import re
from typing import Dict, List, Optional, Set, Tuple

from . import notices

BOILERPLATE = [
    re.compile(r"no active alerts", re.I),
    re.compile(r"texting madferry", re.I),
]
ALERTS_URL = "https://madferry.com/weather-alerts"
TEXT_ALERTS = "Text MADFERRY to 715-200-9057 for schedule changes and cancellations."
DISRUPTION = re.compile(r"cancel|suspend|delay|not running|no service|closed", re.I)
WINDSLED_HOTLINE = "715-747-5400"
HISTORY_DAYS = 370  # The app shows a year of past days.


def advisories(paragraphs: List[str]) -> List[Dict[str, str]]:
    return [{"text": p} for p in paragraphs if not any(rx.search(p) for rx in BOILERPLATE)]


def season_for(schedule: Dict, day: dt.date) -> Optional[Dict]:
    """Ferry season covering `day`. Open-ended seasons run until the next season starts."""
    ferry = sorted(
        (s for s in schedule.get("seasons", []) if s["kind"] == "ferry"), key=lambda s: s["startDate"]
    )
    iso = day.isoformat()
    for i, s in enumerate(ferry):
        end = s.get("endDate")
        if end is None and i + 1 < len(ferry):
            end = (dt.date.fromisoformat(ferry[i + 1]["startDate"]) - dt.timedelta(days=1)).isoformat()
        if s["startDate"] <= iso and (end is None or iso <= end):
            return s
    return None


def status(schedule: Dict, items: List[Dict[str, str]], override: Optional[Dict], today: dt.date) -> Dict:
    if override and (not override.get("until") or override["until"] >= today.isoformat()):
        return {
            "mode": override["mode"],
            "disrupted": bool(override.get("disrupted", False)),
            "message": override.get("message"),
            "source": "override",
        }

    found = [c for i in items for c in notices.clauses(i["text"])]
    mode, source = _mode(notices.summarize(found), season_for(schedule, today) is not None)
    message = items[0]["text"] if items else None
    return {"mode": mode, "disrupted": _disrupted(found, mode), "message": message, "source": source}


def _mode(said: Dict[str, Set[str]], ferry_scheduled: bool) -> Tuple[str, str]:
    ferry, windsled, ice_road = said["ferry"], said["windsled"], said["ice_road"]
    if ice_road == {notices.ON}:
        return "ice_road", "advisory"
    # An interruption ("no windsled today due to wind") means it is otherwise in season.
    if windsled and notices.OFF not in windsled and (notices.ON in windsled or notices.ON not in ferry):
        return "windsled", "advisory"
    # The last ferry season is published without an end date, so only a notice can end it. "Unknown"
    # makes the app hide next departures and point to official sources; "closed" would claim that
    # nothing crosses, which the end of the ferry season alone doesn't tell us.
    if notices.OFF in ferry:
        return "unknown", "advisory"
    if ferry_scheduled:
        return "ferry", "schedule"
    return "unknown", "schedule"


def _disrupted(found: List[notices.Clause], mode: str) -> bool:
    """Whether a notice reports a problem, other than a service being out of season."""
    def seasonal(clause: notices.Clause) -> bool:
        replaced = mode in ("windsled", "ice_road") and clause.services == {"ferry"}
        return clause.says == notices.OFF or (replaced and clause.says == notices.PAUSED)

    return any(DISRUPTION.search(c.text) and not seasonal(c) for c in found)


def history(previous: Optional[Dict], mode: str, today: dt.date) -> List[Dict[str, str]]:
    """Which mode applied from which day on, oldest first. Each one lasts until the next one starts.

    A mode starts on the day a check first finds it. Days without a check keep the mode before them.
    The latest check of a day decides that day.
    """
    previous = previous or {}
    periods = previous.get("history")
    if not periods and previous.get("status"):  # Published before there was a history.
        periods = [{"mode": previous["status"]["mode"], "startDate": previous["generatedAt"][:10]}]
    periods = [p for p in periods or [] if p["startDate"] < today.isoformat()]
    if not periods or periods[-1]["mode"] != mode:
        periods.append({"mode": mode, "startDate": today.isoformat()})
    cutoff = (today - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    ended = sum(1 for following in periods[1:] if following["startDate"] <= cutoff)
    return periods[ended:]
