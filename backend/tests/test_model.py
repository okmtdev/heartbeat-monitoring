from conftest import HOUR, T0
from heartbeat import model

DAY = 24 * HOUR


def device(**extra):
    return {"status": "up", "first_seen_at": T0, "paused": False, **extra}


def test_margin_stays_between_thirty_seconds_and_ten_minutes():
    assert [model.margin_sec(s) for s in (30, 60, 300, 3600, 86400)] == [30, 30, 60, 600, 600]


def test_uptime_counts_from_the_first_heartbeat():
    now = T0 + 10 * HOUR
    events = [{"type": "recovered", "from": T0 + HOUR, "at": T0 + 2 * HOUR}]
    assert model.uptime(device(), events, now, 1) == 90.0


def test_uptime_includes_the_current_outage_and_ignores_paused_time():
    now = T0 + 10 * HOUR
    down = device(status="down", gap_from=T0 + 9 * HOUR)
    assert model.uptime(down, [], now, 1) == 90.0
    paused = [
        {"type": "resumed", "from": T0, "at": T0 + 5 * HOUR},
        {"type": "recovered", "from": T0 + 4 * HOUR, "at": T0 + 6 * HOUR},
    ]
    assert model.uptime(device(), paused, now, 1) == 80.0


def test_uptime_clips_to_the_window():
    now = T0 + 3 * DAY
    events = [{"type": "recovered", "from": T0 + 1 * DAY, "at": T0 + 2 * DAY + 12 * HOUR}]
    assert model.uptime(device(), events, now, 1) == 50.0


def test_uptime_is_unknown_before_the_first_heartbeat():
    assert model.uptime({"status": "pending"}, [], T0, 1) is None
