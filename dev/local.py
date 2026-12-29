"""AWS を使わずに、手元でダッシュボードを動かす。

    uv run --with boto3 --with 'moto[dynamodb]' dev/local.py

本番と同じ Lambda のコードを、メモリ上の DynamoDB（moto）につないで動かす。表示するデータは架空のもの。
"""

import argparse
import base64
import json
import os
import random
import re
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests")]
os.environ.update(
    AWS_DEFAULT_REGION="ap-northeast-1", AWS_ACCESS_KEY_ID="local", AWS_SECRET_ACCESS_KEY="local",
    DEVICES_TABLE="devices", EVENTS_TABLE="events",
)  # fmt: skip

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

from heartbeat import api, ingest, store, sweeper  # noqa: E402
from tables import create_tables  # noqa: E402

MIN, HOUR = 60_000, 3_600_000
# terraform/dashboard.tf と同じ内容。違反があれば手元で気づけるようにする。
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
LOCK = threading.Lock()  # moto は並行アクセスを想定していない

# id, 表示名, 場所, 間隔(秒), 最後の heartbeat(分前), 添える値, 過去の停止 [(開始, 復旧) 時間前], 設定
FLEET = [
    ("greenhouse-01", "第1ハウス 温湿度計", "農場", 3600, 15, {"battery": 84, "temp": 21.4}, [], {}),
    ("greenhouse-02", "第2ハウス 温湿度計", "農場", 3600, 15, {"battery": 17, "temp": 20.9}, [], {"rules": [{"key": "battery", "op": "<", "value": 20}]}),
    ("greenhouse-03", "第3ハウス 温湿度計", "農場", 3600, 135, {"battery": 11, "rssi": -88}, [], {}),
    ("weather-01", "気象ステーション", "農場", 3600, None, {}, [], {}),
    ("river-level-01", "西水路 水位計", "水路", 3600, 72, {"level": 0.82}, [], {}),
    ("river-level-02", "東水路 水位計", "水路", 3600, 12, {"level": 0.77}, [(21.4, 17.2)], {}),
    ("pump-01", "用水ポンプ 1号", "水路", 3600, 8, {"rpm": 1450}, [], {}),
    ("pump-02", "用水ポンプ 2号", "水路", 3600, 8, {"rpm": 1448}, [], {}),
    ("pump-03", "用水ポンプ 3号", "水路", 3600, 1560, {"rpm": 0}, [], {"paused": True, "paused_at": 25}),
    ("cold-storage-gw", "ゲートウェイ", "倉庫", 60, 0, {"fw": "1.9.0"}, [(11.4, 10.2)], {}),
    ("cold-storage-01", "冷蔵庫1", "倉庫", 60, 0, {"temp": 3.8}, [(11.4, 10.2)], {}),
    ("cold-storage-02", "冷蔵庫2", "倉庫", 60, 0, {"temp": 4.1}, [(11.4, 10.2)], {}),
    ("shop-signage-01", "サイネージ左", "本店", 60, 0, {"fw": "2.4.1"}, [], {}),
    ("shop-signage-02", "サイネージ右", "本店", 60, 96, {"fw": "2.4.1"}, [], {"disconnect_grace_sec": 60}),
    ("shop-counter-01", "来客カウンター", "本店", 60, 0, {"count": 128}, [(4.1, 4.0)], {}),
]  # fmt: skip


def beat(device_id, at, values):
    payload = base64.b64encode(json.dumps(values).encode()).decode()
    ingest.handler({"device_id": device_id, "received_at": at, "payload": payload}, None)


def show_interval(device_id, interval_sec):
    print(f"（本番ではここで MQTT を送ります）heartbeat/{device_id}/config ← {interval_sec}秒", flush=True)


def seed(now):
    for device_id, name, place, interval, last, values, outages, settings in FLEET:
        settings = dict(settings)
        rules = json.dumps(settings.pop("rules", []))
        paused_at = settings.pop("paused_at", None)
        device = store.new_device(device_id, now - 12 * 24 * HOUR, name=name, place=place, interval_sec=interval, rules=rules, **settings)
        if paused_at:
            device["paused_at"] = now - paused_at * HOUR
        if last is None:
            store.devices().put_item(Item=device)
            continue
        seen = now - last * MIN
        device |= {"status": "up", "first_seen_at": now - 12 * 24 * HOUR, "active_interval_sec": interval, "last_seen": seen - 1}
        device["status_since"] = device["first_seen_at"]
        store.devices().put_item(Item=device)
        for start, end in outages:
            begin, finish = int(now - start * HOUR), int(now - end * HOUR)
            store.events().put_item(Item=store._event(device, "down", begin + 2 * MIN, notify=False, reason="no_heartbeat"))
            store.events().put_item(Item=store._event(device, "recovered", finish, notify=False, **{"from": begin}))
        beat(device_id, seen, values)
        if device_id == "greenhouse-03":
            sweeper.sweep(seen + 131 * MIN)
        if device_id == "shop-signage-02":
            ingest.handler({"clientId": device_id, "eventType": "disconnected", "versionNumber": 1, "received_at": seen + 1000}, None)
            sweeper.sweep(seen + 2 * MIN)
    sweeper.sweep(now)


def keep_beating():
    while True:
        time.sleep(20)
        with LOCK:
            for device_id, _, _, interval, last, values, _, _ in FLEET:
                if interval == 60 and last == 0 and random.random() < 0.7:
                    beat(device_id, store.now_ms(), values)
            sweeper.sweep(store.now_ms())


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "dashboard"), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def call_api(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        path, device_id = re.fullmatch(r"(/api/devices/)([^/]+)(.*)", self.path), ""
        route = f"{self.command} {self.path}"
        if path:
            device_id = path[2]
            route = f"{self.command} {path[1]}{{device_id}}{path[3]}"
        with LOCK:
            reply = api.handler({"routeKey": route, "pathParameters": {"device_id": device_id}, "body": body}, None)
        self.answer(reply["statusCode"], reply["body"])

    def do_GET(self):
        if self.path == "/config.json":
            return self.answer(200, '{"auth": null}')
        if self.path.startswith("/api/"):
            return self.call_api()
        return super().do_GET()

    do_PATCH = call_api

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--empty", action="store_true", help="デバイスが 1 台もない状態で始める")
    args = parser.parse_args()
    api.publish_interval = show_interval
    with mock_aws():
        create_tables(boto3.resource("dynamodb"))
        if not args.empty:
            seed(store.now_ms())
            threading.Thread(target=keep_beating, daemon=True).start()
        print(f"http://localhost:{args.port} で開けます（終了は Ctrl+C）", flush=True)
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
