import datetime as dt
import unittest
import urllib.error
from unittest.mock import patch

from nichevo_coordinator import extract


def http_error(code):
    error = RuntimeError(f"LLM HTTP {code}")
    error.__cause__ = urllib.error.HTTPError("https://x", code, "", {}, None)
    return error


class BusyServiceTests(unittest.TestCase):
    def read(self, answers):
        """(result or error, seconds waited before each new try)"""
        with patch.object(extract.time, "sleep") as sleep, patch.object(extract, "_chat", side_effect=answers):
            try:
                result = extract.extract_holiday_text("page", dt.date(2026, 12, 29))
            except RuntimeError as exc:
                result = exc
        return result, [call.args[0] for call in sleep.call_args_list]

    def test_a_busy_service_is_tried_again(self):
        self.assertEqual(self.read([http_error(503), http_error(429), {"holidays": []}]),
                         ({"holidays": []}, list(extract.RETRY_WAITS[:2])))

    def test_it_gives_up_after_the_last_wait(self):
        errors = [http_error(503) for _ in range(len(extract.RETRY_WAITS) + 1)]
        self.assertEqual(self.read(errors), (errors[-1], list(extract.RETRY_WAITS)))

    def test_other_errors_are_not_retried(self):
        for error in (http_error(401), RuntimeError("Set LLM_API_KEY to run extraction")):
            with self.subTest(error=error):
                self.assertEqual(self.read([error]), (error, []))


if __name__ == "__main__":
    unittest.main()
