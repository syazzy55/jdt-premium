import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import textwrap
import unittest
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import sportsapi_guard as guard

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_cwd = Path.cwd()
        os.chdir(self.temp.name)
        Path("www").mkdir()
        self.env = patch.dict(os.environ, {"SPORTSAPI_KEY": "dummy-test-key",
                                          "GITHUB_EVENT_NAME": "schedule",
                                          "GITHUB_STEP_SUMMARY": ""})
        self.env.start()
        self.req = guard.urllib.request.Request("https://api.sportsapi.app/v2/test")

    def tearDown(self):
        os.chdir(self.previous_cwd)
        self.env.stop()
        self.temp.cleanup()

    def error(self, code, headers=None):
        return urllib.error.HTTPError(self.req.full_url, code, "test", headers or {}, None)

    def fail(self, code, headers=None):
        with patch.object(guard.urllib.request, "urlopen", side_effect=self.error(code, headers)) as call:
            with self.assertRaises(urllib.error.HTTPError):
                guard.request_json(self.req)
            self.assertEqual(call.call_count, 1)
        return json.loads(guard.COOLDOWN_FILE.read_text())

    def test_payment_failure_pauses_and_manual_recovery(self):
        state = self.fail(402)
        self.assertEqual(state["httpStatus"], 402)
        self.assertGreater(state["until"], guard.time.time() + 86000)
        with self.assertRaises(SystemExit) as err:
            guard.check_access()
        self.assertEqual(err.exception.code, 0)
        with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch"}):
            guard.check_access()
            with patch.object(guard.urllib.request, "urlopen", return_value=io.BytesIO(b'{"data": []}')):
                self.assertEqual(guard.request_json(self.req), {"data": []})
        self.assertEqual(json.loads(guard.COOLDOWN_FILE.read_text())["until"], 0)
        guard.check_access()

    def test_rate_limit_is_not_overridden_by_manual(self):
        state = self.fail(429, {"Retry-After": "7200"})
        self.assertGreaterEqual(state["until"], guard.time.time() + 7199)
        with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch"}):
            with self.assertRaises(SystemExit) as err:
                guard.check_access()
        self.assertEqual(err.exception.code, 0)

    def test_non_global_403_does_not_block_other_endpoints(self):
        with patch.object(guard.urllib.request, "urlopen", side_effect=self.error(403)):
            with self.assertRaises(urllib.error.HTTPError):
                guard.request_json(self.req)
        self.assertFalse(guard.COOLDOWN_FILE.exists())

    def test_expired_state_and_missing_key(self):
        guard.COOLDOWN_FILE.write_text('{"until": 1}\\n')
        guard.check_access()
        with patch.dict(os.environ, {"SPORTSAPI_KEY": ""}):
            with self.assertRaises(SystemExit) as err:
                guard.check_access()
        self.assertEqual(err.exception.code, 1)

    def test_402_leaves_match_data_exactly_unchanged(self):
        path = Path("www/matches.json")
        original = b'{"fixtures": [], "results": [], "updatedAt": "2026-12-07"}\n'
        path.write_bytes(original)
        with patch.object(guard.urllib.request, "urlopen", side_effect=self.error(402)) as call:
            with self.assertRaises(urllib.error.HTTPError):
                runpy.run_path(str(ROOT / "scripts/sportsapi-update.py"), run_name="__main__")
            self.assertEqual(call.call_count, 1)
        self.assertEqual(path.read_bytes(), original)
        with patch.object(guard.urllib.request, "urlopen") as call:
            with self.assertRaises(SystemExit) as err:
                runpy.run_path(str(ROOT / "scripts/sportsapi-update.py"), run_name="__main__")
            self.assertEqual(err.exception.code, 0)
            call.assert_not_called()

    def test_valid_api_result_moves_fixture_to_results(self):
        path=Path("www/matches.json")
        path.write_text(json.dumps({"fixtures":[{"id":12,"date":"2026-12-10","opponent":"Shan United","competition":"Shopee Cup"}],
                                    "results":[],"historyRecoveryForbidden":True}))
        row={"id":12,"home":{"id":210860,"name":"JDT"},"away":{"id":262415,"name":"Shan United"},
             "startTime":"2026-12-10T12:00:00Z","league":{"id":860531,"name":"Shopee Cup"},
             "status":{"type":"finished"},"homeScore":{"current":2},"awayScore":{"current":1}}
        responses=[io.BytesIO(b'{"data": [], "meta": {}}'),io.BytesIO(json.dumps({"data":[row]}).encode())]
        with patch.object(guard.urllib.request,"urlopen",side_effect=responses), patch("time.sleep"):
            runpy.run_path(str(ROOT / "scripts/sportsapi-update.py"),run_name="__main__")
        updated=json.loads(path.read_text())
        self.assertEqual(updated["fixtures"],[])
        self.assertEqual(updated["results"][0]["jdtScore"],2)

    def test_details_402_retains_cache_without_fake_timestamp(self):
        Path("www/matches.json").write_text(json.dumps({"fixtures":[{"id":12,"status":"notstarted"}],"results":[]}))
        path=Path("www/details.json")
        original=b'{"12":{"fixture":{"status":{"type":"notstarted"}},"updated":"2026-12-07"}}'
        path.write_bytes(original)
        with patch.object(guard.urllib.request,"urlopen",side_effect=self.error(402)) as call, patch("time.sleep"):
            with self.assertRaises(SystemExit) as err:
                runpy.run_path(str(ROOT / "scripts/match-details.py"),run_name="__main__")
            self.assertEqual(err.exception.code,1)
            self.assertEqual(call.call_count,1)
        self.assertEqual(path.read_bytes(),original)

    def test_player_402_stops_and_retains_cache(self):
        Path("www/details.json").write_text('{"12":{"lineups":{"home":{"players":[{"player":{"id":1}}]} }}}')
        path=Path("www/player-profiles.json")
        original=b'{"1":{"profile":{"name":"Original"},"updated":1}}'
        path.write_bytes(original)
        workflow=(ROOT / ".github/workflows/player-profiles.yml").read_text()
        script=textwrap.dedent(workflow.split("python - <<'PY'\n",1)[1].split("\n          PY",1)[0])
        with patch.object(guard.urllib.request,"urlopen",side_effect=self.error(402)) as call, patch("time.sleep"):
            with self.assertRaises(SystemExit) as err:
                exec(compile(script,"profiles","exec"),{})
            self.assertEqual(err.exception.code,1)
            self.assertEqual(call.call_count,1)
        self.assertEqual(path.read_bytes(),original)

    def test_standings_stops_after_one_402_and_retains_cache(self):
        path = Path("www/standings.json")
        original = b'{"Liga Super":{"groups":[],"updated":"2026-12-07"}}\n'
        path.write_bytes(original)
        with patch.object(guard.urllib.request, "urlopen", side_effect=self.error(402)) as call:
            with self.assertRaises(RuntimeError):
                runpy.run_path(str(ROOT / "scripts/standings-update.py"), run_name="__main__")
            self.assertEqual(call.call_count, 1)
        self.assertEqual(path.read_bytes(), original)

if __name__ == "__main__":
    unittest.main()
