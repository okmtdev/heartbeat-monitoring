"""AWS IoT のルールから呼ばれ、heartbeat と MQTT の接続・切断を記録する。"""

import base64
import json

from . import model, store

# デバイスの項目を 1KB に収めておくと、heartbeat 1 回の書き込みが最小料金で済む。
MAX_PAYLOAD_BYTES = 256


def summarize(encoded):
    """heartbeat に添えられた JSON から、画面に出せる単純な値だけを取り出す。

    中身が JSON でなくても heartbeat としては有効なので、エラーにはしない。
    """
    try:
        body = json.loads(base64.b64decode(encoded or ""))
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    kept = {}
    for key, value in body.items():
        if not isinstance(value, (str, int, float, bool)):
            continue
        candidate = {**kept, key: value}
        if len(json.dumps(candidate, ensure_ascii=False).encode()) > MAX_PAYLOAD_BYTES:
            break
        kept = candidate
    return json.dumps(kept, ensure_ascii=False) if kept else ""


def handler(event, _context):
    is_presence = event.get("eventType") in ("connected", "disconnected")
    device_id = event.get("clientId") if is_presence else event.get("device_id")
    if not isinstance(device_id, str) or not model.DEVICE_ID.fullmatch(device_id):
        print(json.dumps({"ignored": "invalid device id"}))
        return

    at = int(event["received_at"])
    if is_presence:
        store.record_connection(device_id, event["eventType"] == "connected", int(event.get("versionNumber", 0)), at)
        return

    changes = store.record_heartbeat(device_id, at, summarize(event.get("payload")))
    if changes:
        print(json.dumps({"device_id": device_id, "changes": changes}))
