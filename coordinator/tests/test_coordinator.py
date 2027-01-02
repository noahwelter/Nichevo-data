import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from nichevo_coordinator import CROSSING_MINUTES, SCHEMA_VERSION, TIME_ZONE, TERMINALS
from nichevo_coordinator import __main__ as cli
from nichevo_coordinator import build, extract, fetch, holidays, live, validate

FIX = Path(__file__).parent / "fixtures"
EXPECTED = FIX / "expected"


def expected(name):
    return build.normalize_season(json.loads((EXPECTED / f"{name}.json").read_text()))


def record(h, season, first_seen="2026-01-01", url=None):
    return {"sourceHash": h, "sourceUrl": url or f"https://x/{h}.jpg", "firstSeen": first_seen, "season": season}


def ferry(start, end, end_note=None, label=None):
    return build.normalize_season({
        "kind": "ferry", "label": label or start, "startDate": start, "endDate": end, "endNote": end_note,
        "departures": [{"from": "bayfield", "time": "08:00", "days": [1, 2, 3, 4, 5, 6, 7]},
                       {"from": "lapointe", "time": "08:30", "days": [1, 2, 3, 4, 5, 6, 7]}],
    })


def schedule_document(seasons):
    return {
        "schemaVersion": SCHEMA_VERSION,
        "timeZone": TIME_ZONE,
        "crossingMinutes": CROSSING_MINUTES,
        "terminals": TERMINALS,
        "seasons": seasons,
    }


class FetchTests(unittest.TestCase):
    def test_schedule_images_resolve_original_upload_urls_in_page_order(self):
        content = (
            '<img src="https://i0.wp.com/example.test/wp-content/uploads/first.jpg?w=100">'
            '<img data-orig-file="https://example.test/wp-content/uploads/second.jpg" src="thumbnail.jpg">'
            '<img src="https://example.test/wp-content/uploads/first.jpg">'
        )
        urls = [i["url"] for i in fetch.schedule_images(content)]
        self.assertEqual(urls, [
            "https://example.test/wp-content/uploads/first.jpg",
            "https://example.test/wp-content/uploads/second.jpg",
        ])

    def test_alerts_boilerplate_is_not_an_advisory(self):
        self.assertEqual(live.advisories(fetch.paragraphs("<p>No active alerts</p>")), [])


class ExtractTests(unittest.TestCase):
    def test_chat_sends_bearer_api_key(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = (
            b'{"choices":[{"message":{"content":"{}"}}]}'
        )
        with patch.object(extract, "_config", return_value=("https://example.test", "test-key", "test-model")):
            with patch.object(extract.urllib.request, "urlopen", return_value=response) as urlopen:
                self.assertEqual(extract._chat([]), {})

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")


class ValidateTests(unittest.TestCase):
    def test_hand_transcribed_fixtures_are_valid(self):
        for path in EXPECTED.glob("*.json"):
            with self.subTest(path.name):
                self.assertEqual(validate.validate_season(expected(path.stem)), [])

    def test_detects_bad_times_days_and_duplicates(self):
        season = ferry("2026-05-01", "2026-06-01")
        season["departures"] += [
            {"from": "bayfield", "time": "8:00", "days": [1], "note": None, "restricted": False},
            {"from": "lapointe", "time": "08:30", "days": [1], "note": None, "restricted": False},
            {"from": "lapointe", "time": "09:30", "days": [0, 8], "note": None, "restricted": False},
        ]
        errors = " ".join(validate.validate_season(season))
        self.assertIn("HH:MM", errors)
        self.assertIn("duplicate", errors)
        self.assertIn("ISO weekdays", errors)

    def test_rejects_noncanonical_dates_and_non_json_boolean_fields(self):
        season = ferry("2026-05-01", "2026-06-01")
        season["startDate"] = "2026-5-01"
        season["departures"][0]["days"] = [True]
        season["departures"][1]["restricted"] = "false"
        errors = " ".join(validate.validate_season(season))
        self.assertIn("invalid date", errors)
        self.assertIn("ISO weekdays", errors)
        self.assertIn("restricted must be a boolean", errors)

    def test_schedule_validator_reports_invalid_container_shapes(self):
        self.assertEqual(validate.validate_schedule([]), ["schedule is not an object"])
        errors = validate.validate_schedule({"seasons": {}})
        self.assertIn("seasons must be a list", errors)

    def test_schedule_validator_checks_envelope_and_handles_malformed_nested_values(self):
        season = ferry("2026-05-01", "2026-06-01")
        season.update(id=[])
        season["kind"] = []
        season["startDate"] = []
        season["departures"][0]["from"] = []
        season["departures"][1]["days"] = [[1]]
        document = schedule_document([season])
        document["schemaVersion"] = True
        document["timeZone"] = "Not/A_Timezone"
        document["crossingMinutes"] = False
        errors = validate.validate_schedule(document)
        self.assertIn("schemaVersion must be 1", errors)
        self.assertTrue(any("timeZone" in error for error in errors))
        self.assertIn("crossingMinutes must be a positive integer", errors)
        self.assertIn("every season must have a non-empty string id", errors)
        self.assertTrue(any("kind must be one of" in error for error in errors))
        self.assertTrue(any("days must be" in error for error in errors))

    def test_open_ended_needs_end_note_and_wrong_year_is_flagged(self):
        self.assertTrue(validate.validate_season(ferry("2026-11-30", None)))
        self.assertTrue(validate.plausibility_errors(ferry("2028-05-01", "2028-06-01"), dt.date(2026, 10, 23)))

    def test_open_ended_season_followed_by_later_season_is_allowed(self):
        sched = schedule_document([
            dict(ferry("2026-11-30", None, "Until heavy ice"), id="a"),
            dict(ferry("2027-04-01", "2027-06-01"), id="b"),
        ])
        self.assertEqual(validate.validate_schedule(sched), [])


class MergeTests(unittest.TestCase):
    today = dt.date(2026, 10, 23)

    def test_archived_seasons_are_kept_after_images_leave_the_site(self):
        records = {"old": record("old", ferry("2026-05-15", "2026-09-07")),
                   "cur": record("cur", ferry("2026-09-08", "2026-11-01"))}
        seasons = build.merge_seasons(records, {"cur": {}}, self.today)
        self.assertEqual([(s["startDate"], s["source"]["onSiteNow"]) for s in seasons],
                         [("2026-05-15", False), ("2026-09-08", True)])

    def test_on_site_images_supersede_overlapping_archived_seasons(self):
        records = {"old": record("old", ferry("2026-09-01", "2026-11-15")),
                   "cur": record("cur", ferry("2026-09-08", "2026-11-01"))}
        seasons = build.merge_seasons(records, {"cur": {}}, self.today)
        self.assertEqual([(s["startDate"], s["endDate"]) for s in seasons],
                         [("2026-09-01", "2026-09-07"), ("2026-09-08", "2026-11-01")])

    def test_archived_open_ended_season_ends_before_next_season(self):
        records = {"ice": record("ice", ferry("2026-11-30", None, "Until heavy ice")),
                   "spring": record("spring", ferry("2027-04-01", "2027-06-01"))}
        seasons = build.merge_seasons(records, {"spring": {}}, dt.date(2027, 3, 1))
        self.assertEqual(seasons[0]["endDate"], "2027-03-31")
        self.assertIsNone(seasons[0]["endNote"])

    def test_seasons_of_past_years_are_kept(self):
        records = {"old": record("old", ferry("2016-05-01", "2016-06-01")), "cur": record("cur", ferry("2026-09-08", "2026-11-01"))}
        seasons = build.merge_seasons(records, {"cur": {}}, self.today)
        self.assertEqual([s["startDate"] for s in seasons], ["2016-05-01", "2026-09-08"])

    def test_uncovered_ranges_report_missing_future_schedule(self):
        records = {"cur": record("cur", ferry("2026-09-08", "2026-11-01"))}
        sched = build.build_schedule(records, {"cur": {}}, None, None, self.today)
        self.assertEqual(build.uncovered_ranges(sched, self.today, 20),
                         [(dt.date(2026, 11, 2), dt.date(2026, 11, 12))])


class HolidayTests(unittest.TestCase):
    today = dt.date(2026, 12, 28)
    ice = {"ice": record("ice", ferry("2026-11-30", None, "Until heavy ice", "Nov 30 – heavy ice"))}
    new_year = {"name": "New Year’s Day", "date": "2027-01-01", "bayfield": ["09:00", "15:00"], "lapointe": ["15:30"]}

    def build(self, records, *holidays):
        store = {"source": "https://x/holidays", "holidays": list(holidays)}
        schedule = build.build_schedule(records, {h: {} for h in records}, None, None, self.today, store)
        self.assertEqual(validate.validate_schedule(schedule), [])
        return schedule

    def test_holiday_replaces_one_day_of_an_open_ended_season(self):
        schedule = self.build(self.ice, self.new_year)
        self.assertEqual([(s["label"], s["startDate"], s["endDate"], s["endNote"]) for s in schedule["seasons"]], [
            ("Nov 30 – Dec 31", "2026-11-30", "2026-12-31", None),
            ("New Year’s Day", "2027-01-01", "2027-01-01", None),
            ("Jan 2 – heavy ice", "2027-01-02", None, "Until heavy ice"),
        ])
        holiday = live.season_for(schedule, dt.date(2027, 1, 1))
        self.assertEqual([(d["from"], d["time"], d["days"]) for d in holiday["departures"]],
                         [("bayfield", "09:00", [5]), ("bayfield", "15:00", [5]), ("lapointe", "15:30", [5])])
        self.assertEqual(build.uncovered_ranges(schedule, self.today, 60), [])

    def test_holidays_at_the_edges_and_side_by_side_leave_no_empty_seasons(self):
        records = {"a": record("a", ferry("2026-12-24", "2026-12-26", label="Dec 24 – Dec 26"))}
        days = [dict(self.new_year, name=n, date=d) for n, d in
                (("Eve", "2026-12-24"), ("Christmas", "2026-12-25"))]
        self.assertEqual([(s["label"], s["startDate"], s["endDate"]) for s in self.build(records, *days)["seasons"]], [
            ("Eve", "2026-12-24", "2026-12-24"),
            ("Christmas", "2026-12-25", "2026-12-25"),
            ("Dec 26", "2026-12-26", "2026-12-26"),
        ])


class HolidayPageTests(unittest.TestCase):
    today = dt.date(2026, 12, 28)
    text = ("Christmas Day, Friday, December 25, 2026\nNew Year's Day, Friday, January 1, 2027\n"
            "To Island: 9am, 10 am & 3:00 PM (last trip)\nTo Bayfield: 9:30am, 12 Noon & 3:30pm")
    times = {"bayfield": ["09:00", "10:00", "15:00"], "lapointe": ["09:30", "12:00", "15:30"]}
    found = {"holidays": [dict(times, name="Christmas Day", date="2026-12-25"),
                          dict(times, name="New Year's Day", date="2027-01-01")]}

    def update(self, store, found, text=None):
        return holidays.update(store, found, text or self.text, "https://x/holidays", self.today)

    def test_new_holidays_replace_upcoming_ones_and_keep_past_ones(self):
        store = {"holidays": [dict(self.times, name="Thanksgiving Day", date="2026-11-26"),
                              dict(self.times, name="Old", date="2027-01-01")]}
        updated, problems, warnings = self.update(store, self.found)
        self.assertEqual((problems, warnings), ([], []))
        self.assertEqual([h["name"] for h in updated["holidays"]], ["Thanksgiving Day", "New Year’s Day"])

    def test_times_that_are_not_on_the_page_stop_the_update(self):
        wrong = {"holidays": [dict(self.found["holidays"][1], bayfield=["09:00", "10:15"])]}
        updated, problems, _ = self.update({"holidays": []}, wrong)
        self.assertEqual(problems, ["holidays: 10:15 isn’t on the page"])

    def test_skipped_times_and_dropped_holidays_are_pointed_out(self):
        fewer = {"holidays": [dict(self.found["holidays"][0], bayfield=["09:00", "10:00"])]}
        store = {"holidays": [dict(self.times, name="New Year’s Day", date="2027-01-01")]}
        _, problems, warnings = self.update(store, fewer)
        self.assertEqual(problems, [])
        self.assertEqual(warnings, ["The holiday page mentions 15:00, which no holiday uses",
                                    "New Year’s Day (2027-01-01) is no longer on the holiday page"])

    def test_unreadable_or_implausible_answers_stop_the_update(self):
        for bad in ({}, {"holidays": [{"name": "X"}]}, {"holidays": [dict(self.times, name="X", date="soon")]},
                    {"holidays": [dict(self.times, name="X", date="2031-01-01")]},
                    {"holidays": [self.found["holidays"][1]] * 2}):
            with self.subTest(bad=bad):
                store = {"holidays": []}
                updated, problems, _ = self.update(store, bad)
                self.assertTrue(problems)
                self.assertIs(updated, store)

    def test_daily_run_reads_the_page_once_and_splits_the_season(self):
        ice = record("ice", ferry("2026-11-30", None, "Until heavy ice", "Nov 30 – heavy ice"))
        ice["sourceHash"] = fetch.sha256(b"image")
        page = {"title": {"rendered": "Schedule"}, "link": "https://x/holidays",
                "content": {"rendered": '<img src="https://x/wp-content/uploads/ice.jpg">'}}
        holiday_page = dict(page, content={"rendered": f"<p>{self.text}</p>"})
        now = dt.datetime(2026, 12, 28, 4, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(cli, "now_local", return_value=now), patch("builtins.print"), \
                patch.object(fetch, "get_page", return_value=page), \
                patch.object(fetch, "find_page", return_value=holiday_page), \
                patch.object(fetch, "fetch_image", return_value=b"image"), \
                patch.object(extract, "extract_windsled_text", return_value=dict(ferry("2026-01-01", None), kind="windsled")), \
                patch.object(extract, "extract_holiday_text", return_value=self.found) as read:
            data = Path(tmp)
            build.save_record(data / "extractions", ice)
            for _ in range(2):
                self.assertEqual(cli.run(data, data / "out", True), 0)
            self.assertEqual(read.call_count, 1)
            labels = [s["label"] for s in build.read_json(data / "v1" / "schedule.json")["seasons"]]
            history = build.read_json(data / "v1" / "live.json")["history"]
        self.assertEqual(labels[:3], ["Nov 30 – Dec 31", "New Year’s Day", "Jan 2 – heavy ice"])
        self.assertEqual(history, [{"mode": "ferry", "startDate": "2026-12-28"}])


class LiveTests(unittest.TestCase):
    sched = {"seasons": [dict(ferry("2026-11-30", None, "Until heavy ice"), id="ice")]}

    def test_status_from_schedule_and_advisories(self):
        today = dt.date(2027, 1, 20)
        self.assertEqual(live.status(self.sched, [], None, today)["mode"], "ferry")
        st = live.status(self.sched, [{"text": "The windsled is now running. Ferry service has ended."}], None, today)
        self.assertEqual(st["mode"], "windsled")
        st = live.status(self.sched, [{"text": "The ice road is open to vehicles."}], None, today)
        self.assertEqual(st["mode"], "ice_road")
        self.assertEqual(live.status({"seasons": []}, [], None, today)["mode"], "unknown")

    def assert_modes(self, mode, *notices, disrupted=False):
        for text in notices:
            with self.subTest(text):
                st = live.status(self.sched, [{"text": text}], None, dt.date(2027, 1, 5))
                self.assertEqual((st["mode"], st["disrupted"]), (mode, disrupted))
                self.assertEqual(st["message"], text)

    def test_ended_ferry_season_is_unknown_rather_than_ferry(self):
        self.assert_modes(
            "unknown",
            "Ferry service has ended for the season",
            "The ferry season is over.",
            "The ferries are done for the winter.",
            "The Madeline Island Ferry is closed for the season.",
            "Ferry service is suspended until spring.",
            "As of last weekend, the Madeline Island Ferries are no longer running.",
            "Due to ice, the ferry will not be running for the rest of the season. Ferry service has ended.",
            "The last ferry of the season was Sunday.",
            "The ferry has made its last run of the season.",
            "Ferry service has been discontinued for the winter.",
            "The ferry season has come to an end.",
            "The ferry will not run again until spring.",
            "Service has ended for the season.",
            "Ferry service has ended for the season. The windsled has not started yet.",
            "Ferry service has ended and the windsled will start Monday.",
            "The ferry and windsled are done for the season.",
        )
        st = live.status(self.sched, [{"text": "Ferry service has ended."}], None, dt.date(2027, 1, 5))
        self.assertEqual(st["source"], "advisory")

    def test_services_that_have_not_started_do_not_replace_the_ferry(self):
        self.assert_modes(
            "ferry",
            "Windsled has not started yet",
            "The windsled hasn’t started.",
            "The wind sled is not running yet.",
            "The windsled is not up and running yet.",
            "The windsled has yet to begin.",
            "No windsled yet.",
            "Windsled service will begin Monday.",
            "Windsled starts January 10.",
            "The windsled is expected to be running soon.",
            "The windsled may start today.",
            "The start of the windsled is delayed.",
            "The windsled will start when the ferry season has ended.",
            "The ferry is running until the windsled starts.",
            "For windsled information call 715-747-5400.",
            "The windsled season is over.",
            "The windsled is done and the ferry is running again.",
            "Neither the windsled nor the ice road is open.",
            "The ice road is not open.",
            "The ice road isn't open yet.",
            "The ice road is expected to open next week.",
            "The ice road is closed.",
        )

    def test_ferry_season_that_has_not_ended_stays_ferry(self):
        self.assert_modes(
            "ferry",
            "Ferry service has not ended for the season.",
            "The ferry season isn't over yet.",
            "Ferry service will end for the season on Friday.",
            "Today's trips will likely be the last of the season.",
            "Ferry service has ended for the day.",
            "The holiday ferry schedule has ended.",
            "The fall ferry season has ended.",
            "Ferry repairs are complete.",
            "The ferry is no longer running late.",
            "Ferry service has resumed after ending for the season.",
        )
        self.assert_modes("ferry", "The ferry terminal office is closed for the season.", disrupted=True)
        self.assert_modes(
            "ferry", "The ferry is not running today due to high winds.", "All ferry trips are cancelled.",
            "Ferry service is suspended until further notice.", disrupted=True)

    def test_running_winter_services_are_recognized(self):
        self.assert_modes(
            "windsled",
            "The windsled has started.",
            "Windsled service starts today.",
            "The windsled is running until the ice road opens.",
            "The windsled season has not ended.",
            "The windsled will be running today.",
            "Ferry service has ended for the season and the windsled is now running.",
            "The windsled is running now that the ferry is closed for the season.",
            "The ferry is not running. The windsled is running.",
            "The windsled is running but not on Sundays.",
            "The ferry line says the windsled is running.",
        )
        self.assert_modes(
            "windsled", "The windsled is not running today due to wind.", "Windsled trips are cancelled this morning.",
            "The ferry has ended for the season. The windsled is running with delays.", disrupted=True)
        self.assert_modes(
            "ice_road", "The ice road has opened.", "Ice road open", "The ice road is now open. The windsled is done.",
            "The ferry and windsled are done for the season. The ice road is open.")
        self.assert_modes("ice_road", "The ice road is open to cars but closed to trucks.", disrupted=True)

    def test_separate_notices_are_read_together(self):
        def mode(*texts):
            return live.status(self.sched, [{"text": t} for t in texts], None, dt.date(2027, 1, 5))["mode"]

        self.assertEqual(mode("Ferry service has ended for the season", "The windsled is running"), "windsled")
        self.assertEqual(mode("The windsled is running", "Ferry service has ended for the season"), "windsled")
        self.assertEqual(mode("Ferry service has ended for the season", "Windsled has not started yet"), "unknown")
        self.assertEqual(mode("Ferry service has ended for the season", "The ferry has resumed"), "ferry")

    def test_override_wins_until_expiry(self):
        override = {"mode": "closed", "message": "Freeze-up", "until": "2027-01-21"}
        self.assertEqual(live.status(self.sched, [], override, dt.date(2027, 1, 21))["mode"], "closed")
        self.assertEqual(live.status(self.sched, [], override, dt.date(2027, 1, 22))["mode"], "ferry")


class HistoryTests(unittest.TestCase):
    def after(self, *checks, start=None):
        """The history after checks on (date, mode), as (mode, start date) pairs."""
        doc = start
        for day, mode in checks:
            doc = {"history": live.history(doc, mode, dt.date.fromisoformat(day))}
            self.assertEqual(validate.validate_history(doc["history"]), [])
        return [(p["mode"], p["startDate"]) for p in doc["history"]]

    def test_services_can_take_turns(self):
        self.assertEqual(
            self.after(("2027-01-05", "ferry"), ("2027-01-06", "windsled"), ("2027-01-07", "windsled"),
                       ("2027-01-10", "ice_road"), ("2027-01-11", "windsled"), ("2027-01-12", "ferry")),
            [("ferry", "2027-01-05"), ("windsled", "2027-01-06"), ("ice_road", "2027-01-10"),
             ("windsled", "2027-01-11"), ("ferry", "2027-01-12")])

    def test_the_latest_check_decides_the_day(self):
        self.assertEqual(self.after(("2027-01-05", "ferry"), ("2027-01-06", "closed"), ("2027-01-06", "ice_road")),
                         [("ferry", "2027-01-05"), ("ice_road", "2027-01-06")])
        self.assertEqual(self.after(("2027-01-05", "ferry"), ("2027-01-06", "closed"), ("2027-01-06", "ferry"),
                                    ("2027-01-07", "ferry")), [("ferry", "2027-01-05")])

    def test_a_file_without_a_history_starts_one(self):
        old = {"generatedAt": "2026-12-29T04:21:11-06:00", "status": {"mode": "ferry"}}
        self.assertEqual(self.after(("2026-12-31", "ice_road"), start=old),
                         [("ferry", "2026-12-29"), ("ice_road", "2026-12-31")])
        self.assertEqual(self.after(("2026-12-31", "ice_road")), [("ice_road", "2026-12-31")])

    def test_only_periods_over_for_a_year_are_dropped(self):
        checks = ("2026-01-05", "windsled"), ("2026-01-20", "ice_road"), ("2026-04-01", "ferry")
        self.assertEqual(self.after(*checks, ("2027-02-01", "ferry")), [("ice_road", "2026-01-20"), ("ferry", "2026-04-01")])
        self.assertEqual(self.after(*checks, ("2028-02-01", "ferry")), [("ferry", "2026-04-01")])

    def test_mistakes_made_by_hand_are_found(self):
        for bad in ({}, ["ferry"], [{"mode": "ferry"}], [{"mode": "sled", "startDate": "2027-01-05"}],
                    [{"mode": "ferry", "startDate": "2027-1-5"}],
                    [{"mode": "ferry", "startDate": "2027-01-05"}, {"mode": "windsled", "startDate": "2027-01-05"}]):
            with self.subTest(bad=bad):
                self.assertTrue(validate.validate_history(bad))


if __name__ == "__main__":
    unittest.main()
