import pytest
from botocore.exceptions import ClientError

from conftest import HOUR, MIN, T0
from heartbeat import store


def test_first_heartbeat_starts_watching_without_a_notification(world):
    world.add()
    assert world.sweep(T0 + 100 * HOUR) == 0, "一度も接続していないデバイスは異常にしない"
    world.beat(T0)
    assert world.get()["status"] == "up"
    assert world.types() == ["first_seen"]
    assert world.last()["notify"] == "0"


def test_goes_down_only_after_the_configured_number_of_misses(world):
    world.add(interval=3600, miss=2)
    world.beat(T0)
    assert world.sweep(T0 + 2 * HOUR + 10 * MIN) == 0
    assert world.sweep(T0 + 2 * HOUR + 11 * MIN) == 1
    device = world.get()
    assert (device["status"], device["down_reason"]) == ("down", "no_heartbeat")
    assert device["gap_from"] == T0 + HOUR, "停止の開始は、最初に届かなかった予定時刻"
    assert world.last()["notify"] == "1"
    assert world.sweep(T0 + 2 * HOUR + 12 * MIN) == 0, "同じ停止を二度知らせない"


def test_recovery_records_how_long_it_was_down(world):
    world.add()
    world.beat(T0)
    world.sweep(T0 + 3 * HOUR)
    world.beat(T0 + 4 * HOUR)
    event = world.last()
    assert (event["type"], event["notify"], event["from"], event["at"]) == ("recovered", "1", T0 + HOUR, T0 + 4 * HOUR)
    device = world.get()
    assert device["status"] == "up"
    assert not {"gap_from", "down_reason", "last_alert_at"} & set(device)


def test_retried_heartbeat_still_recovers_when_the_first_attempt_died_halfway(world, monkeypatch):
    world.add()
    world.beat(T0)
    world.sweep(T0 + 3 * HOUR)
    real = store._change

    def crash(*_):
        raise RuntimeError("lambda died")

    monkeypatch.setattr(store, "_change", crash)
    with pytest.raises(RuntimeError):
        world.beat(T0 + 4 * HOUR)
    assert world.get()["status"] == "down"
    monkeypatch.setattr(store, "_change", real)
    world.beat(T0 + 4 * HOUR)
    assert world.get()["status"] == "up"
    assert world.types().count("recovered") == 1


def test_duplicate_and_late_heartbeats_change_nothing(world):
    world.add()
    world.beat(T0 + HOUR)
    world.beat(T0 + HOUR)
    world.beat(T0)
    assert world.get()["last_seen"] == T0 + HOUR
    assert world.types() == ["first_seen"]


def test_heartbeat_arriving_during_the_sweep_wins(world):
    world.add()
    world.beat(T0)
    seen_by_sweeper = world.get()
    world.beat(T0 + 3 * HOUR)
    assert store.mark_down(seen_by_sweeper, "no_heartbeat", T0 + HOUR, T0 + 3 * HOUR) is False
    assert world.get()["status"] == "up"
    assert "down" not in world.types()


def test_single_miss_is_recorded_but_not_notified(world):
    world.add()
    world.beat(T0)
    world.beat(T0 + 2 * HOUR)
    event = world.last()
    assert (event["type"], event["notify"], event["from"]) == ("missed", "0", T0 + HOUR)


def test_small_drift_of_an_hourly_device_is_not_a_miss(world):
    world.add()
    for n in range(48):
        world.beat(T0 + n * (HOUR + 20_000))
    assert world.types() == ["first_seen"]


def test_unregistered_device_is_added_with_defaults(world):
    world.beat(T0, device_id="stranger")
    device = world.get("stranger")
    assert (device["status"], device["interval_sec"], device["name"]) == ("up", 3600, "stranger")


@pytest.mark.parametrize("payload", [b"", b"alive", b"\xff\x00\x01", b"[1,2]", b"{broken"])
def test_any_payload_counts_as_a_heartbeat(world, payload):
    world.beat(T0, payload=payload)
    assert world.get()["last_seen"] == T0
    assert world.get()["last_payload"] == ""


def test_payload_is_trimmed_to_keep_the_item_small(world):
    world.beat(T0, payload={"battery": 82, "nested": {"x": 1}, "note": "あ" * 200, "rssi": -60})
    assert world.get()["last_payload"] == '{"battery": 82}'


def test_malformed_ids_are_ignored(world):
    world.beat(T0, device_id="bad id/../x")
    assert store.all_devices() == []


# ---- 送信間隔の変更


def test_shortened_interval_waits_until_the_device_learns_it(world):
    world.add(interval=3600)
    world.beat(T0)
    store.update_settings(world.get(), {"interval_sec": 300}, T0 + 5 * MIN)
    assert world.sweep(T0 + 50 * MIN) == 0, "デバイスはまだ 1 時間間隔で動いている"
    world.beat(T0 + HOUR)
    assert world.sweep(T0 + HOUR + 11 * MIN) == 0
    assert world.sweep(T0 + HOUR + 12 * MIN) == 1


# ---- MQTT の切断


def test_disconnect_is_ignored_unless_enabled(world):
    world.add()
    world.beat(T0)
    world.connection("disconnected", T0 + 1000)
    assert world.sweep(T0 + 30 * MIN) == 0


def test_disconnect_triggers_after_the_grace_period(world):
    world.add(disconnect_grace_sec=60)
    world.connection("connected", T0 - 1000, 3)
    world.beat(T0)
    world.connection("disconnected", T0 + 10_000, 3)
    assert world.sweep(T0 + 60_000) == 0
    assert world.sweep(T0 + 70_000) == 1
    assert world.get()["down_reason"] == "disconnected"
    assert world.get()["gap_from"] == T0 + 10_000


def test_quick_reconnect_is_not_an_outage(world):
    world.add(disconnect_grace_sec=60)
    world.beat(T0)
    world.connection("disconnected", T0 + 10_000, 3)
    world.connection("connected", T0 + 20_000, 4)
    assert world.sweep(T0 + 5 * MIN) == 0


def test_late_disconnect_of_an_older_connection_is_ignored(world):
    """同じクライアント ID で再接続すると、古い接続の切断が後から届くことがある。"""
    world.add(disconnect_grace_sec=60)
    world.beat(T0)
    world.connection("connected", T0 + 1000, 5)
    world.connection("disconnected", T0 + 2000, 4)
    assert world.get()["connected"] is True


def test_version_reset_after_a_long_outage_is_accepted(world):
    world.add(disconnect_grace_sec=60)
    world.beat(T0)
    world.connection("disconnected", T0 + 1000, 9)
    world.connection("connected", T0 + 2 * HOUR, 0)
    assert world.get()["connected"] is True


def test_presence_of_unknown_clients_is_not_registered(world):
    world.connection("connected", T0, device_id="iotconsole-123")
    assert store.all_devices() == []


# ---- 監視の停止


def test_paused_device_is_silent_and_gets_a_fresh_start(world):
    world.add()
    world.beat(T0)
    store.update_settings(world.get(), {"paused": True}, T0 + HOUR)
    assert world.sweep(T0 + 50 * HOUR) == 0
    store.update_settings(world.get(), {"paused": False}, T0 + 50 * HOUR)
    assert world.sweep(T0 + 52 * HOUR) == 0, "再開した時刻から待ち直す"
    assert world.sweep(T0 + 53 * HOUR) == 1


def test_pause_with_a_deadline_ends_by_itself(world):
    world.add()
    world.beat(T0)
    store.update_settings(world.get(), {"paused": True, "paused_until": T0 + 3 * HOUR}, T0 + HOUR)
    world.sweep(T0 + 2 * HOUR)
    assert world.get()["paused"] is True
    world.sweep(T0 + 3 * HOUR)
    device = world.get()
    assert device["paused"] is False
    assert "paused_until" not in device
    assert world.types()[-2:] == ["paused", "resumed"]


def test_recovery_while_paused_is_recorded_without_a_notification(world):
    world.add()
    world.beat(T0)
    world.sweep(T0 + 3 * HOUR)
    store.update_settings(world.get(), {"paused": True}, T0 + 4 * HOUR)
    world.beat(T0 + 5 * HOUR)
    assert (world.last()["type"], world.last()["notify"]) == ("recovered", "0")


# ---- 再通知


def test_long_outage_is_reported_again_every_six_hours(world):
    world.add()
    world.beat(T0)
    down_at = T0 + 3 * HOUR
    world.sweep(down_at)
    assert world.sweep(down_at + 6 * HOUR - 1) == 0
    assert world.sweep(down_at + 6 * HOUR) == 1
    assert world.sweep(down_at + 7 * HOUR) == 0
    assert world.types() == ["first_seen", "down", "still_down"]


def test_reminders_can_be_turned_off(world, monkeypatch):
    monkeypatch.setenv("REMIND_AFTER_HOURS", "0")
    world.add()
    world.beat(T0)
    world.sweep(T0 + 3 * HOUR)
    assert world.sweep(T0 + 300 * HOUR) == 0


def test_one_broken_device_does_not_hide_the_others(world, monkeypatch):
    for name in ("d1", "d2", "d3"):
        world.add(name)
        world.beat(T0, name)
    real = store.mark_down

    def flaky(device, *args):
        if device["device_id"] == "d2":
            raise ClientError({"Error": {"Code": "InternalServerError"}}, "TransactWriteItems")
        return real(device, *args)

    monkeypatch.setattr(store, "mark_down", flaky)
    with pytest.raises(RuntimeError, match="1 device"):
        world.sweep(T0 + 3 * HOUR)
    assert [world.get(n)["status"] for n in ("d1", "d2", "d3")] == ["down", "up", "down"]


# ---- 値のしきい値


def test_value_alert_fires_once_and_clears_with_hysteresis(world):
    world.add(rules='[{"key": "battery", "op": "<", "value": 20}]')
    for n, battery in enumerate([50, 19, 20, 19.5, 18]):
        world.beat(T0 + n * HOUR, payload={"battery": battery})
    assert world.types() == ["first_seen", "value_alert"], "境目で揺れても通知は 1 回"
    assert world.last()["notify"] == "1"
    assert world.last()["detail"] == "battery 19"
    assert world.get()["warnings"] == ["battery < 20"]
    world.beat(T0 + 9 * HOUR + 1, payload={"rssi": -50})
    assert world.get()["warnings"] == ["battery < 20"], "値が届かない回は状態を保つ"
    world.beat(T0 + 10 * HOUR, payload={"battery": 80})
    assert world.get()["warnings"] == []
    assert (world.last()["type"], world.last()["notify"]) == ("value_ok", "0")
