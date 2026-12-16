"""Shared SportsAPI billing/rate-limit backoff for scheduled updaters."""
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

COOLDOWN_FILE = Path("www/api-cooldown.json")
BILLING_CODES = {401, 402}
BLOCKING_CODES = BILLING_CODES | {429}

def _state():
    if not COOLDOWN_FILE.exists():
        return {}
    raw = COOLDOWN_FILE.read_text(encoding="utf-8").strip()
    if raw.endswith("\\n"):  # compatibility with early cooldown files
        raw = raw[:-2].rstrip()
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or not isinstance(value["until"], (int, float)):
            raise ValueError("invalid cooldown")
        return value
    except (ValueError, KeyError, TypeError):
        _notice("Invalid API cooldown file. Requests paused; inspect www/api-cooldown.json.", error=True)
        raise SystemExit(1)

def _write(value):
    tmp = COOLDOWN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(COOLDOWN_FILE)

def _utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()

def _notice(message, error=False):
    print(("::error::" if error else "::notice::") + message)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### SportsAPI status\n\n" + message + "\n\n")

def _retry_delay(exc):
    # Billing/auth blocks have a slow, bounded probe schedule. A manual
    # dispatch after the account is restored can recheck these immediately.
    delay = 86400 if exc.code in BILLING_CODES else 3600
    header = (exc.headers or {}).get("Retry-After")
    if header:
        try:
            requested = int(header)
        except ValueError:
            try:
                requested = (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds()
            except (ValueError, TypeError, OverflowError):
                requested = delay
        # Never cut short a provider-specified Retry-After.
        delay = max(60, requested, delay if exc.code in BILLING_CODES else 0)
    return delay

def record_block(exc):
    reason = {401: "unauthorized", 402: "payment_required", 429: "rate_limited"}[exc.code]
    until = int(time.time() + _retry_delay(exc) + 1)
    _write({"until": until, "httpStatus": exc.code, "reason": reason})
    if exc.code == 402:
        action = "SportsAPI billing/trial access ended. Activate a plan, then run the workflow manually. See https://sportsapi.app/pricing."
    elif exc.code == 401:
        action = "SportsAPI API key was refused. Check the SPORTSAPI_KEY GitHub secret, then run the workflow manually."
    else:
        action = "SportsAPI rate or quota limit. Respecting Retry-After."
    _notice(f"HTTP {exc.code}: {action} Existing data retained. Scheduled recheck after {_utc(until)}.", error=True)

def check_access():
    state = _state()
    if state.get("until", 0) > time.time():
        manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        # An operator may recheck after fixing billing or credentials.
        # Rate-limit cooldown is never bypassed.
        if manual and state.get("httpStatus") in BILLING_CODES:
            print("Manual SportsAPI access recheck requested.")
        else:
            _notice(f"SportsAPI update skipped: {state.get('reason', 'rate_limited')} until {_utc(state['until'])}. Cached data retained; no refresh performed.")
            raise SystemExit(0)
    if not os.environ.get("SPORTSAPI_KEY", "").strip():
        _notice("SPORTSAPI_KEY is missing. Configure the GitHub Actions secret.", error=True)
        raise SystemExit(1)

def request_json(req, timeout=30):
    """Never repeatedly retry blocked access; report failure and retain cache."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code in BLOCKING_CODES:
            record_block(exc)
        raise
    state = _state()
    if (state.get("httpStatus") in BILLING_CODES or
            (state.get("until", 0) and state["until"] <= time.time())):
        _write({"until": 0})
        print("SportsAPI access restored; shared cooldown cleared.")
    return data
