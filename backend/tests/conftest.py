import base64
import json

import boto3
import pytest
from moto import mock_aws

from heartbeat import ingest, store, sweeper
from tables import create_tables

T0 = 1_800_000_000_000
MIN = 60_000
HOUR = 60 * MIN


@pytest.fixture
def aws(monkeypatch):
    for key, value in {
        "AWS_DEFAULT_REGION": "ap-northeast-1",
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "DEVICES_TABLE": "devices",
        "EVENTS_TABLE": "events",
        "DEFAULT_INTERVAL_SEC": "3600",
        "DEFAULT_MISS_COUNT": "2",
        "REMIND_AFTER_HOURS": "6",
        "CHANNELS_PARAMETER": "/heartbeat/channels",
        "DASHBOARD_URL": "https://dash.example",
        "IOT_ENDPOINT": "iot.example",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    with mock_aws():
        monkeypatch.setattr(store, "_dynamodb", None)
        create_tables(boto3.resource("dynamodb"))
        yield


class World:
    """デバイスとクラウドの動きを短く書くための道具。"""

    def add(self, device_id="d1", interval=3600, miss=2, **settings):
        store.devices().put_item(Item=store.new_device(device_id, T0, interval_sec=interval, miss_count=miss, **settings))

    def beat(self, at, device_id="d1", payload=b"{}"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        ingest.handler({"device_id": device_id, "received_at": at, "payload": base64.b64encode(body).decode()}, None)

    def connection(self, kind, at, version=0, device_id="d1"):
        ingest.handler({"clientId": device_id, "eventType": kind, "versionNumber": version, "received_at": at, "timestamp": at - 90_000}, None)

    def sweep(self, at):
        return sweeper.sweep(at)

    def get(self, device_id="d1"):
        return store.get_device(device_id)

    def types(self, device_id="d1"):
        return [e["type"] for e in reversed(store.device_events(device_id, 0))]

    def last(self, device_id="d1"):
        return store.device_events(device_id, 0)[0]


@pytest.fixture
def world(aws):
    return World()
