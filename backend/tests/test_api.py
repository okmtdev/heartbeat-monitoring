import json

import pytest

from conftest import HOUR, MIN, T0
from heartbeat import api, store


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(api, "publish_interval", lambda *args: sent.append(args))
    return sent


@pytest.fixture
def call(monkeypatch):
    def call(route, now=T0, device_id=None, body=None):
        monkeypatch.setattr(store, "now_ms", lambda: now)
        event = {"routeKey": route, "pathParameters": {"device_id": device_id}, "body": json.dumps(body) if body is not None else None}
        response = api.handler(event, None)
        return response["statusCode"], json.loads(response["body"])

    return call


PATCH = "PATCH /api/devices/{device_id}"


def test_state_has_everything_the_dashboard_needs(world, call):
    world.add(name="第3ハウス", place="農場", rules='[{"key": "battery", "op": "<", "value": 20.5}]')
    world.beat(T0, payload={"battery": 82.5})
    status, state = call("GET /api/state", T0 + HOUR + 15 * MIN)
    assert status == 200
    [device] = state["devices"]
    assert device["gap_from"] == T0 + HOUR, "1 回抜けた時点で、異常になる前でも分かる"
    assert device["timeout_sec"] == 7800
    assert device["rules"] == [{"key": "battery", "op": "<", "value": 20.5}]
    assert json.loads(device["last_payload"]) == {"battery": 82.5}
    assert [e["type"] for e in state["events"]] == ["first_seen"]


def test_changing_the_interval_is_sent_to_the_device(world, call, published):
    world.add()
    status, reply = call(PATCH, device_id="d1", body={"interval_sec": 300, "name": " 新しい名前 "})
    assert (status, reply["device"]["interval_sec"], reply["device"]["name"]) == (200, 300, "新しい名前")
    assert published == [("d1", 300)]
    call(PATCH, device_id="d1", body={"interval_sec": 300, "place": "農場"})
    assert len(published) == 1, "変わっていなければ送らない"


def test_failed_delivery_is_reported_but_settings_are_kept(world, call, monkeypatch):
    def fail(*_):
        raise RuntimeError("iot is down")

    monkeypatch.setattr(api, "publish_interval", fail)
    world.add()
    status, reply = call(PATCH, device_id="d1", body={"interval_sec": 300})
    assert (status, reply["interval_delivered"], reply["device"]["interval_sec"]) == (200, False, 300)


def test_grace_can_be_set_and_cleared(world, call):
    world.add()
    assert call(PATCH, device_id="d1", body={"disconnect_grace_sec": 60})[1]["device"]["disconnect_grace_sec"] == 60
    assert call(PATCH, device_id="d1", body={"disconnect_grace_sec": None})[1]["device"]["disconnect_grace_sec"] is None


def test_pause_until_and_resume(world, call):
    world.add()
    _, reply = call(PATCH, device_id="d1", body={"paused": True, "paused_until": T0 + HOUR})
    assert (reply["device"]["paused"], reply["device"]["paused_until"]) == (True, T0 + HOUR)
    _, reply = call(PATCH, device_id="d1", body={"paused": True})
    assert reply["device"]["paused_until"] is None, "期限なしに変えられる"
    _, reply = call(PATCH, device_id="d1", body={"paused": False})
    assert reply["device"]["paused"] is False


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        {"status": "up"},
        {"interval_sec": 5},
        {"interval_sec": "300"},
        {"interval_sec": True},
        {"interval_sec": 300.5},
        {"miss_count": 0},
        {"name": "x" * 81},
        {"paused": 1},
        {"paused_until": T0 + HOUR},
        {"paused": True, "paused_until": T0 - 1},
        {"rules": [{"key": "battery", "op": "==", "value": 1}]},
        {"rules": [{"key": "battery", "op": "<", "value": "20"}]},
        {"rules": [{"key": "", "op": "<", "value": 20}]},
        {"rules": [{"key": "k", "op": "<", "value": 1}] * 6},
    ],
)
def test_invalid_settings_are_rejected(world, call, body):
    world.add()
    before = world.get()
    status, reply = call(PATCH, device_id="d1", body=body)
    assert status == 400
    assert reply["message"]
    assert world.get() == before


def test_unknown_device_is_not_created(world, call):
    assert call(PATCH, device_id="ghost", body={"name": "x"})[0] == 404
    assert call("GET /api/devices/{device_id}/events", device_id="ghost")[0] == 404
    assert store.all_devices() == []


def test_history_includes_uptime(world, call):
    world.add()
    world.beat(T0)
    world.sweep(T0 + 3 * HOUR)
    world.beat(T0 + 5 * HOUR)
    status, history = call("GET /api/devices/{device_id}/events", T0 + 8 * HOUR, "d1")
    assert status == 200
    assert [e["type"] for e in history["events"]] == ["recovered", "down", "first_seen"]
    assert history["uptime"] == {"1": 50.0, "7": 50.0, "30": 50.0}
