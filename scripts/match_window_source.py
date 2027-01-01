"""Read the latest published fixtures without adding official-site requests."""

from __future__ import annotations

import http.client
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

PUBLISHED_URL = "https://steelcityhockey.app/data/app-data.json"
LOCAL_PATH = Path(__file__).resolve().parents[1] / "data" / "app-data.json"
MAX_AGE = timedelta(hours=4)
MAX_BYTES = 2 * 1024 * 1024


def timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("fixture timestamp must include timezone")
    return result.astimezone(timezone.utc)


def validate(payload: dict) -> datetime:
    if not isinstance(payload, dict):
        raise ValueError("expected fixture payload")
    for key in ("all_upcoming", "results"):
        if not isinstance(payload.get(key), list):
            raise ValueError(f"missing fixture list: {key}")
    games = [payload.get("live_game"), payload.get("next_game"),
             *payload["all_upcoming"], *payload["results"]]
    for game in games:
        if game is None:
            continue
        if not isinstance(game, dict) or not game.get("id"):
            raise ValueError("invalid fixture")
        timestamp(game["starts_at"])
    return timestamp(payload["generated_at"])


def select_schedule(local: dict, published: dict | None, now: datetime) -> tuple[dict, bool]:
    """Prefer newer valid data and retain bounded fallback for missing fixtures."""
    local_at = validate(local)
    now = now.astimezone(timezone.utc)
    selected = local
    selected_at = local_at
    try:
        published_at = validate(published)
        if local_at <= published_at <= now + timedelta(minutes=5):
            # A moved fixture must override its old start, including if it
            # has already moved from upcoming into the live or results lists.
            published_games = [published.get("live_game"), published.get("next_game"),
                               *published["all_upcoming"], *published["results"]]
            published_ids = {game["id"] for game in published_games if game}
            fallback = [
                game for game in (local.get("live_game"), local.get("next_game"),
                                  *local["all_upcoming"])
                if game and game["id"] not in published_ids
            ]
            by_id = {game["id"]: game for game in fallback}
            selected = {**published, "all_upcoming": [
                *published["all_upcoming"], *by_id.values()
            ]}
            selected_at = published_at
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    degraded = not timedelta(minutes=-5) <= now - selected_at <= MAX_AGE
    return selected, degraded


def fetch_published() -> dict:
    request = urllib.request.Request(PUBLISHED_URL, headers={
        "Cache-Control": "no-cache",
        "User-Agent": "SteelCityMatchCentre/1.0 (schedule gate)",
    })
    with urllib.request.urlopen(request, timeout=8) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("published fixture payload exceeded limit")
    return json.loads(data)


def load_schedule(now: datetime) -> tuple[dict, bool]:
    local = json.loads(LOCAL_PATH.read_text(encoding="utf-8"))
    try:
        published = fetch_published()
    except (OSError, ValueError, http.client.HTTPException) as error:
        print(f"Published schedule unavailable ({type(error).__name__}); using local schedule", file=sys.stderr)
        published = None
    selected, degraded = select_schedule(local, published, now)
    print(f"Schedule timestamp: {selected['generated_at']}; degraded={degraded}", file=sys.stderr)
    return selected, degraded
