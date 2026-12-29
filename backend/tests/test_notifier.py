import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import boto3
import pytest

from conftest import HOUR, T0
from heartbeat import digest, notifier, store


class Receiver:
    def __init__(self):
        self.requests, self.statuses = [], []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                receiver.requests.append((self.path, dict(self.headers), body))
                self.send_response(receiver.statuses.pop(0) if receiver.statuses else 200)
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def paths(self):
        return [path for path, _, _ in self.requests]


@pytest.fixture
def receiver(monkeypatch):
    monkeypatch.setattr(notifier.time, "sleep", lambda _: None)
    receiver = Receiver()
    yield receiver
    receiver.server.shutdown()


def stream_of(*device_ids):
    keys = [{"device_id": {"S": d}, "event_id": {"S": store.device_events(d, 0)[0]["event_id"]}} for d in device_ids]
    return {"Records": [{"eventName": "INSERT", "dynamodb": {"Keys": k}} for k in keys]}


def set_channels(**channels):
    boto3.client("ssm").put_parameter(Name="/heartbeat/channels", Value=json.dumps(channels), Type="SecureString", Overwrite=True)


def take_down(world, *names, **settings):
    for name in names:
        world.add(name, **settings)
        world.beat(T0, name)
    world.sweep(T0 + 3 * HOUR)


def test_simultaneous_outages_become_one_slack_message(world, receiver):
    set_channels(slack_url=receiver.url + "/slack")
    take_down(world, "a", "b", "c")
    notifier.handler(stream_of("a", "b", "c"), None)
    assert len(receiver.requests) == 1
    [attachment] = json.loads(receiver.requests[0][2])["attachments"]
    assert "*3台が応答していません*" in attachment["text"]
    assert "https://dash.example" in attachment["text"]


def test_device_names_cannot_inject_slack_markup(world, receiver):
    set_channels(slack_url=receiver.url)
    take_down(world, "a", name="<!channel> & co")
    notifier.handler(stream_of("a"), None)
    text = json.loads(receiver.requests[0][2])["attachments"][0]["text"]
    assert "&lt;!channel&gt; &amp; co" in text
    assert "<!channel>" not in text


def test_retry_does_not_repeat_the_channel_that_succeeded(world, receiver):
    set_channels(slack_url=receiver.url + "/slack", webhook_url=receiver.url + "/hook")
    take_down(world, "a")
    receiver.statuses = [200, 503, 503, 503, 503]
    with pytest.raises(RuntimeError, match="will retry"):
        notifier.handler(stream_of("a"), None)
    assert receiver.paths() == ["/slack"] + ["/hook"] * 4
    receiver.requests.clear()
    notifier.handler(stream_of("a"), None)
    assert receiver.paths() == ["/hook"]


def test_revoked_url_raises_once_and_then_stops(world, receiver):
    set_channels(slack_url=receiver.url)
    take_down(world, "a")
    receiver.statuses = [404]
    with pytest.raises(RuntimeError, match="gave up: slack: HTTP 404"):
        notifier.handler(stream_of("a"), None)
    notifier.handler(stream_of("a"), None)
    assert len(receiver.requests) == 1


def test_error_messages_do_not_leak_the_webhook_url(world, receiver):
    set_channels(slack_url="http://127.0.0.1:9/secret-token")
    take_down(world, "a")
    with pytest.raises(RuntimeError) as caught:
        notifier.handler(stream_of("a"), None)
    assert "secret-token" not in str(caught.value)


def test_webhook_body_and_signature(world, receiver):
    set_channels(webhook_url=receiver.url, webhook_secret="s3cret")
    take_down(world, "a", place="農場")
    notifier.handler(stream_of("a"), None)
    _, headers, body = receiver.requests[0]
    expected = hmac.new(b"s3cret", headers["X-Heartbeat-Timestamp"].encode() + b"." + body, hashlib.sha256).hexdigest()
    assert headers["X-Heartbeat-Signature"] == f"sha256={expected}"
    [event] = json.loads(body)["events"]
    assert (event["type"], event["place"], event["reason"], event["at"]) == ("down", "農場", "no_heartbeat", "2027-01-15T11:00:00Z")


def test_silent_events_are_never_sent(world, receiver):
    set_channels(slack_url=receiver.url)
    world.beat(T0, "a")
    notifier.handler(stream_of("a"), None)
    assert receiver.requests == []


def test_every_notified_type_renders(world):
    base = {"device_id": "a", "name": "n", "place": "", "at": T0, "from": T0 - HOUR, "last_seen": T0 - HOUR}
    base |= {"interval_sec": 3600, "miss_count": 2, "reason": "no_heartbeat", "detail": "battery 12", "warnings": ["battery < 20"]}
    kinds = ["down", "still_down", "value_alert", "recovered"]
    for count in (1, 25):
        items = [{**base, "type": kind} for kind in kinds for _ in range(count)]
        message = notifier.slack_message(items, "https://dash.example")
        assert len(message["attachments"]) == 4
        assert all("ほか5台" in a["text"] for a in message["attachments"]) is (count == 25)


def test_digest_counts_every_state(world, receiver, monkeypatch):
    set_channels(slack_url=receiver.url)
    take_down(world, "a", name="第3ハウス")
    world.beat(T0 + 3 * HOUR, "b")
    world.add("c")
    monkeypatch.setattr(store, "now_ms", lambda: T0 + 4 * HOUR)
    digest.handler({}, None)
    text = json.loads(receiver.requests[0][2])["attachments"][0]["text"]
    assert "1台が応答していません（1台は応答中）" in text
    assert "応答なし：第3ハウス" in text
    assert "未接続：c" in text
    assert "過去24時間に起きた停止：1回" in text
