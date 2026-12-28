"""Keeps data/holidays.json in step with the ferry line's holiday page."""

import datetime as dt
import re
from typing import Dict, List, Tuple

from . import build, validate

CLOCK = re.compile(r"(?<![\d:.])(\d{1,2})(?:[:.](\d{2}))?(?![\d:])")
CLOCK_WITH_HALF = re.compile(CLOCK.pattern + r"\s*([ap])\.?m\b", re.I)


def update(store: Dict, found: Dict, text: str, page_url: str, today: dt.date) -> Tuple[Dict, List[str], List[str]]:
    """The new store, problems that must stop it from being used, and warnings for the reviewer.

    `found` was read from the page's text by AI, so its times are checked against that text.
    Holidays that are over stay as they were: the page drops them, but the app still shows past days.
    """
    try:
        listed = [{"name": str(h["name"]).replace("'", "’"), "date": h["date"],
                   "bayfield": sorted(set(h["bayfield"])), "lapointe": sorted(set(h["lapointe"]))}
                  for h in found["holidays"]]
        seasons = build.holiday_seasons({"source": page_url, "holidays": listed})
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        return store, [f"holidays: unreadable answer ({exc!r})"], []

    problems = []
    dates = [h["date"] for h in listed]
    if len(dates) != len(set(dates)):
        problems.append("holidays: the same date is listed twice")
    for season in seasons:
        errors = validate.validate_season(season) + validate.plausibility_errors(season, today)
        problems += [f"{season['label']}: {e}" for e in errors]
    if problems:
        return store, problems, []

    on_page = {(int(h), m or "00") for h, m in CLOCK.findall(text)}
    if re.search(r"\bnoon\b", text, re.I):
        on_page.add((12, "00"))
    used = {t for h in listed for t in h["bayfield"] + h["lapointe"]}
    problems = [f"holidays: {t} isn’t on the page" for t in sorted(used)
                if (int(t[:2]) % 12 or 12, t[3:]) not in on_page]
    unused = sorted({f"{int(h) % 12 + (12 if half.lower() == 'p' else 0):02d}:{m or '00'}"
                     for h, m, half in CLOCK_WITH_HALF.findall(text)} - used)
    warnings = [f"The holiday page mentions {t}, which no holiday uses" for t in unused]

    upcoming = [h for h in listed if h["date"] >= today.isoformat()]
    past = [h for h in store.get("holidays", []) if h["date"] < today.isoformat()]
    for h in store.get("holidays", []):
        if h["date"] >= today.isoformat() and h["date"] not in dates:
            warnings.append(f"{h['name']} ({h['date']}) is no longer on the holiday page")
    return {"source": page_url, "holidays": sorted(past + upcoming, key=lambda h: h["date"])}, problems, warnings
