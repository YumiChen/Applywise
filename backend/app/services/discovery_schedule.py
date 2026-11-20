"""When a user's next discovery run is due.

Runs happen every ``interval_hours`` on a grid anchored at ``preferred_time`` in the user's
timezone (e.g. every 6h from 08:00 -> 02:00, 08:00, 14:00, 20:00 local). Times are computed in
local wall-clock time, so the grid stays put across daylight-saving changes.
"""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo


def next_run_after(
    now: datetime, interval_hours: int, preferred_time: time, tz_name: str
) -> datetime:
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)
    candidates: list[datetime] = []
    for day_offset in (-1, 0, 1):
        day = local_now.date() + timedelta(days=day_offset)
        base = datetime.combine(day, preferred_time)
        for k in range(24 // interval_hours):
            wall = base + timedelta(hours=k * interval_hours)
            candidates.append(wall.replace(tzinfo=tz).astimezone(UTC))
    return min(c for c in candidates if c > now)
