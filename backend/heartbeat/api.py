"""ダッシュボード用の HTTP API。認証は API Gateway の JWT オーソライザーが済ませている。"""

import json
import math
import os
from decimal import Decimal

import boto3
from botocore.config import Config

from . import model, store

HOUR_MS = 3600 * 1000
HISTORY_MS = 25 * HOUR_MS
UPTIME_DAYS = (1, 7, 30)
MAX_PAUSE_MS = 30 * 24 * HOUR_MS
MAX_RULES = 5
TEXT_LIMITS = {"name": 80, "place": 40}
NUMBER_RANGES = {
    "interval_sec": model.INTERVAL_RANGE,
    "miss_count": model.MISS_RANGE,
    "disconnect_grace_sec": model.GRACE_RANGE,
}


class BadRequest(Exception):
    pass


def _reply(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"},
        "body": json.dumps(body, ensure_ascii=False, default=lambda v: int(v) if isinstance(v, Decimal) else str(v)),
    }


DEVICE_FIELDS = (
    "device_id", "name", "place", "interval_sec", "miss_count", "disconnect_grace_sec", "paused", "paused_at", "paused_until",
    "status", "status_since", "down_reason", "last_seen", "last_payload", "warnings", "connected", "created_at", "first_seen_at",
)  # fmt: skip
EVENT_FIELDS = ("device_id", "event_id", "type", "at", "from", "reason", "detail", "interval_sec")


def device_view(device, now):
    view = {k: device.get(k) for k in DEVICE_FIELDS}
    view["active_interval_sec"] = model.active_interval(device)
    view["timeout_sec"] = model.timeout_sec(model.active_interval(device), device["miss_count"])
    view["rules"] = json.loads(device.get("rules") or "[]")
    view["gap_from"] = device.get("gap_from") or model.missed_from(device, now)
    return view


def event_view(event):
    return {k: event[k] for k in EVENT_FIELDS if k in event}


def read_rules(value):
    if not isinstance(value, list) or len(value) > MAX_RULES:
        raise BadRequest(f"値の警告は{MAX_RULES}件まで設定できます")
    rules = []
    for rule in value:
        if not isinstance(rule, dict) or set(rule) != {"key", "op", "value"}:
            raise BadRequest("値の警告の形式が正しくありません")
        key, op, limit = rule["key"], rule["op"], rule["value"]
        if not isinstance(key, str) or not 0 < len(key.strip()) <= 40 or op not in ("<", ">"):
            raise BadRequest("値の警告の項目名か条件が正しくありません")
        if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not math.isfinite(limit):
            raise BadRequest("値の警告のしきい値は数値で指定してください")
        rules.append({"key": key.strip(), "op": op, "value": limit})
    return json.dumps(rules, ensure_ascii=False)


def read_changes(body, now):
    try:
        given = json.loads(body or "")
    except ValueError:
        raise BadRequest("JSONを読み取れません") from None
    if not isinstance(given, dict) or not given:
        raise BadRequest("変更する項目がありません")
    changes = {}
    for key, value in given.items():
        if key in TEXT_LIMITS:
            if not isinstance(value, str) or len(value.strip()) > TEXT_LIMITS[key]:
                raise BadRequest(f"{key}は{TEXT_LIMITS[key]}文字以内で入力してください")
            changes[key] = value.strip()
        elif key == "paused":
            if not isinstance(value, bool):
                raise BadRequest("pausedはtrueかfalseで指定してください")
            changes[key] = value
        elif key == "rules":
            changes[key] = read_rules(value)
        elif key == "paused_until":
            if value is not None and (type(value) is not int or not now < value <= now + MAX_PAUSE_MS):
                raise BadRequest("監視を再開する時刻は30日以内で指定してください")
            changes[key] = value
        elif key == "disconnect_grace_sec" and value is None:
            changes[key] = None
        elif key in NUMBER_RANGES:
            low, high = NUMBER_RANGES[key]
            if type(value) is not int or not low <= value <= high:
                raise BadRequest(f"{key}は{low}から{high}の整数で指定してください")
            changes[key] = value
        else:
            raise BadRequest(f"{key}は変更できません")
    if changes.get("paused_until") and not changes.get("paused"):
        raise BadRequest("再開する時刻は、監視を停止するときに指定してください")
    if changes.get("paused"):
        changes.setdefault("paused_until", None)
    return changes


def device_history(device_id, now):
    device = store.get_device(device_id)
    if not device:
        return _reply(404, {"message": "デバイスが見つかりません"})
    # 30 日より前に始まった停止も数えられるよう、復旧が期間内のイベントをすべて読む。
    events = store.device_events(device_id, now - max(UPTIME_DAYS) * 24 * HOUR_MS)
    return _reply(200, {
        "events": [event_view(e) for e in events[:50]],
        "uptime": {str(days): model.uptime(device, events, now, days) for days in UPTIME_DAYS},
    })  # fmt: skip


def publish_interval(device_id, interval_sec):
    """新しい送信間隔を保持メッセージとして送る。デバイスは次に接続したときに受け取る。"""
    config = Config(connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 2})
    client = boto3.client("iot-data", endpoint_url=f"https://{os.environ['IOT_ENDPOINT']}", config=config)
    client.publish(topic=f"heartbeat/{device_id}/config", qos=1, retain=True, payload=json.dumps({"interval_sec": interval_sec}))


def update_device(device_id, body, now):
    changes = read_changes(body, now)
    device = store.get_device(device_id)
    if not device:
        return _reply(404, {"message": "デバイスが見つかりません"})
    if changes.get("name") == "":
        changes["name"] = device_id
    updated = store.update_settings(device, changes, now)
    if updated is None:
        return _reply(409, {"message": "ほかの人が同時に変更しました。もう一度お試しください"})
    delivered = True
    if updated["interval_sec"] != device["interval_sec"]:
        try:
            publish_interval(device_id, int(updated["interval_sec"]))
        except Exception as error:  # 設定は保存済みなので、伝わらなかったことだけを返す
            print(json.dumps({"device_id": device_id, "publish_failed": str(error)}))
            delivered = False
    return _reply(200, {"device": device_view(updated, now), "interval_delivered": delivered})


def handler(event, _context):
    now = store.now_ms()
    route = event["routeKey"]
    device_id = (event.get("pathParameters") or {}).get("device_id", "")
    try:
        if route == "GET /api/state":
            return _reply(200, {
                "now": now,
                "devices": [device_view(d, now) for d in store.all_devices()],
                "events": [event_view(e) for e in store.recent_events(now - HISTORY_MS)],
            })  # fmt: skip
        if route == "GET /api/devices/{device_id}/events":
            return device_history(device_id, now)
        if route == "PATCH /api/devices/{device_id}":
            return update_device(device_id, event.get("body"), now)
    except BadRequest as error:
        return _reply(400, {"message": str(error)})
    return _reply(404, {"message": "見つかりません"})
