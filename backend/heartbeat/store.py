"""DynamoDB の読み書き。

状態の変化とイベントの記録は必ず 1 つのトランザクションで行う。通知はイベントテーブルの
ストリームから送るので、「状態は変わったのに通知が出ない」ことが起きない。
"""

import json
import os
import time

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from . import model

_dynamodb = None


def _resource():
    global _dynamodb
    if _dynamodb is None:
        _dynamodb = boto3.resource("dynamodb")
    return _dynamodb


def devices():
    return _resource().Table(os.environ["DEVICES_TABLE"])


def events():
    return _resource().Table(os.environ["EVENTS_TABLE"])


def now_ms():
    return int(time.time() * 1000)


def _is(error, code):
    return error.response["Error"]["Code"] == code


def new_device(device_id, now, **settings):
    return {
        "device_id": device_id,
        "name": device_id,
        "place": "",
        "interval_sec": int(os.environ.get("DEFAULT_INTERVAL_SEC", 3600)),
        "miss_count": int(os.environ.get("DEFAULT_MISS_COUNT", 2)),
        "status": "pending",
        "status_since": now,
        "paused": False,
        "created_at": now,
        **settings,
    }


def _event(device, type_, at, notify, **extra):
    retention = int(os.environ.get("EVENT_RETENTION_DAYS", 90)) * 86400
    return {
        "device_id": device["device_id"],
        "event_id": f"{at:013d}#{type_}",
        "feed": "all",
        "type": type_,
        "at": at,
        "name": device.get("name") or device["device_id"],
        "place": device.get("place") or "",
        "interval_sec": model.active_interval(device),
        "expires_at": at // 1000 + retention,
        # ストリームのフィルターがこの値を見て、通知するイベントだけを notifier に渡す。
        "notify": "1" if notify and not device.get("paused") else "0",
        **{k: v for k, v in extra.items() if v is not None},
    }


def _change(device_id, update, event):
    """デバイスの更新とイベントの記録をまとめて行う。先を越されていたら False を返す。"""
    try:
        _resource().meta.client.transact_write_items(
            TransactItems=[
                {"Update": {"TableName": devices().name, "Key": {"device_id": device_id}, **update}},
                {"Put": {"TableName": events().name, "Item": event}},
            ]
        )
        return True
    except ClientError as error:
        if _is(error, "TransactionCanceledException"):
            reasons = [r.get("Code") for r in error.response.get("CancellationReasons", [])]
            if "ConditionalCheckFailed" in reasons:
                return False
        raise


def record_heartbeat(device_id, at, payload=""):
    """heartbeat を記録し、それによって起きた変化の名前を並べて返す。"""
    for _ in range(2):
        try:
            before = devices().update_item(
                Key={"device_id": device_id},
                UpdateExpression="SET last_seen = :at, active_interval_sec = interval_sec, last_payload = :p",
                ConditionExpression=Attr("device_id").exists()
                & (Attr("last_seen").not_exists() | Attr("last_seen").lte(at)),
                ExpressionAttributeValues={":at": at, ":p": payload},
                ReturnValues="ALL_OLD",
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )["Attributes"]
            break
        except ClientError as error:
            if not _is(error, "ConditionalCheckFailedException"):
                raise
            if error.response.get("Item"):
                return []  # 遅れて届いた古い heartbeat
            _register(device_id, at)
    else:
        raise RuntimeError(f"could not register {device_id}")

    changes = []
    if before["status"] == "pending":
        event = _event(before, "first_seen", at, notify=False)
        changes += _mark_up(before, at, event)
    elif before["status"] == "down":
        event = _event(before, "recovered", at, notify=True, **{"from": before.get("gap_from")})
        changes += _mark_up(before, at, event)
    else:
        missed = model.missed_from(before, at)
        if missed:
            events().put_item(Item=_event(before, "missed", at, notify=False, **{"from": missed}))
            changes.append("missed")
    return changes + _check_values(before, at, payload)


def _check_values(device, at, payload):
    was = device.get("warnings") or []
    rules = json.loads(device.get("rules") or "[]")
    if not rules and not was:
        return []
    values = json.loads(payload or "{}")
    warnings = model.breached(rules, values, was)
    if warnings == was:
        return []
    added = [label for label in warnings if label not in was]
    keys = {rule["key"] for rule in rules if model.rule_label(rule) in added}
    detail = ", ".join(f"{k} {values[k]}" for k in sorted(keys))
    event = _event(device, "value_alert" if added else "value_ok", at, notify=bool(added), detail=detail or None, warnings=added or None)
    changed = _change(
        device["device_id"],
        {
            "UpdateExpression": "SET warnings = :w",
            "ConditionExpression": "attribute_not_exists(warnings) OR warnings = :was",
            "ExpressionAttributeValues": {":w": warnings, ":was": was},
        },
        event,
    )
    return [event["type"]] if changed else []


def _register(device_id, now):
    """登録スクリプトを通していないデバイスも、最初の heartbeat で監視対象にする。"""
    try:
        devices().put_item(Item=new_device(device_id, now), ConditionExpression=Attr("device_id").not_exists())
    except ClientError as error:
        if not _is(error, "ConditionalCheckFailedException"):
            raise


def _mark_up(device, at, event):
    changed = _change(
        device["device_id"],
        {
            "UpdateExpression": "SET #s = :up, status_since = :at, first_seen_at = if_not_exists(first_seen_at, :at) REMOVE down_reason, gap_from, last_alert_at",
            "ConditionExpression": "#s = :before",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {":up": "up", ":at": at, ":before": device["status"]},
        },
        event,
    )
    return [event["type"]] if changed else []


# これより古い接続情報は、順序を気にせず新しいイベントで上書きする。versionNumber は約 1 時間
# 切断が続くと 0 に戻るため、番号だけで比べると復帰後のイベントを捨ててしまう。
CONNECTION_STALE_MS = 10 * 60 * 1000


def record_connection(device_id, connected, version, at):
    """MQTT の接続・切断を記録する。順序の入れ替わりと重複は versionNumber で見分ける。"""
    same_connection_ended = Attr("connection_version").lt(version) if connected else Attr("connection_version").lte(version)
    try:
        devices().update_item(
            Key={"device_id": device_id},
            UpdateExpression="SET connected = :c, connection_at = :at, connection_version = :v",
            ConditionExpression=Attr("device_id").exists()
            & (Attr("connection_at").not_exists() | Attr("connection_at").lt(at - CONNECTION_STALE_MS) | same_connection_ended),
            ExpressionAttributeValues={":c": connected, ":at": at, ":v": version},
        )
        return True
    except ClientError as error:
        if _is(error, "ConditionalCheckFailedException"):
            return False
        raise


def mark_down(device, reason, gap_from, now):
    """判定に使った値が変わっていないときだけ「応答なし」にする。"""
    values = {":down": "down", ":up": "up", ":now": now, ":reason": reason, ":gap": gap_from, ":no": False, ":seen": device["last_seen"]}
    condition = "#s = :up AND paused = :no AND last_seen = :seen"
    if reason == "disconnected":
        condition += " AND connection_at = :dropped"
        values[":dropped"] = device["connection_at"]
    return _change(
        device["device_id"],
        {
            "UpdateExpression": "SET #s = :down, status_since = :now, down_reason = :reason, gap_from = :gap, last_alert_at = :now",
            "ConditionExpression": condition,
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": values,
        },
        _event(device, "down", now, notify=True, reason=reason, last_seen=device["last_seen"], miss_count=device["miss_count"], **{"from": gap_from}),
    )


def remind(device, now):
    return _change(
        device["device_id"],
        {
            "UpdateExpression": "SET last_alert_at = :now",
            "ConditionExpression": "#s = :down AND paused = :no AND last_alert_at = :last",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {":now": now, ":down": "down", ":no": False, ":last": device["last_alert_at"]},
        },
        _event(device, "still_down", now, notify=True, last_seen=device["last_seen"], **{"from": device.get("gap_from")}),
    )


def all_devices(**scan):
    items, start = [], {}
    while True:
        page = devices().scan(**scan, **start)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}


def get_device(device_id):
    return devices().get_item(Key={"device_id": device_id}, ConsistentRead=True).get("Item")


def recent_events(since):
    items, start = [], {}
    while True:
        page = events().query(
            IndexName="feed",
            KeyConditionExpression=Key("feed").eq("all") & Key("event_id").gte(f"{since:013d}"),
            **start,
        )
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}


def device_events(device_id, since):
    """新しい順に返す。"""
    items, start = [], {}
    while True:
        page = events().query(
            KeyConditionExpression=Key("device_id").eq(device_id) & Key("event_id").gte(f"{since:013d}"),
            ScanIndexForward=False,
            **start,
        )
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}


def update_settings(device, changes, now):
    """設定を保存して、更新後のデバイスを返す。監視の停止と再開は履歴にも残す。"""
    after = {**device, **changes}
    pausing = after["paused"] != device["paused"]
    if pausing and after["paused"]:
        after["paused_at"] = now
        event = _event(device, "paused", now, notify=False)
    elif pausing:
        # 停止していた間の空白を異常と数えないよう、再開した時刻から待ち直す。
        after["watch_from"] = now
        after["paused_until"] = None
        event = _event(device, "resumed", now, notify=False, **{"from": device.get("paused_at")})

    changed = {k: v for k, v in after.items() if device.get(k) != v}
    removed = [k for k, v in changed.items() if v is None]
    kept = {k: v for k, v in changed.items() if v is not None}
    if not changed:
        return device

    names = {f"#{k}": k for k in changed} | {"#paused": "paused"}
    values = {f":{k}": v for k, v in kept.items()} | {":was_paused": device["paused"]}
    expression = []
    if kept:
        expression.append("SET " + ", ".join(f"#{k} = :{k}" for k in kept))
    if removed:
        expression.append("REMOVE " + ", ".join(f"#{k}" for k in removed))
    update = {
        "UpdateExpression": " ".join(expression),
        "ConditionExpression": "#paused = :was_paused",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }
    if pausing:
        if not _change(device["device_id"], update, event):
            return None
    else:
        try:
            devices().update_item(Key={"device_id": device["device_id"]}, **update)
        except ClientError as error:
            if _is(error, "ConditionalCheckFailedException"):
                return None
            raise
    return get_device(device["device_id"])
