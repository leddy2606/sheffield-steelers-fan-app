"""Check the match window using recently published fixture data."""

from datetime import datetime, timedelta, timezone

if __package__:
    from .match_window_source import load_schedule, timestamp
else:
    from match_window_source import load_schedule, timestamp


def match_active(payload: dict, now: datetime, degraded: bool = False) -> bool:
    candidates = [payload.get("live_game"), payload.get("next_game"),
                  *(payload.get("all_upcoming") or []), *(payload.get("results") or [])[:1]]
    # If the published feed is stale or inaccessible, allow an extra
    # 90 minutes before the known start so a moved fixture can recover.
    lead = timedelta(minutes=110 if degraded else 20)
    for game in candidates:
        if not game or not game.get("starts_at"):
            continue
        starts = timestamp(game["starts_at"])
        if starts - lead <= now <= starts + timedelta(hours=5):
            return True
    return False


def main() -> None:
    now = datetime.now(timezone.utc)
    payload, degraded = load_schedule(now)
    active = match_active(payload, now, degraded)
    print(f"active={str(active).lower()}")


if __name__ == "__main__":
    main()
