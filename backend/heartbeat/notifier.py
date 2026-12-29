"""イベントテーブルのストリームから呼ばれ、Slack と汎用 Webhook に通知する。

送り終えた宛先はイベントに書き残す。片方だけ失敗して再試行になっても、成功した宛先には二重に送らない。
"""

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

import boto3
from boto3.dynamodb.types import TypeDeserializer

from . import model, store

RETRY_WAITS_SEC = (1, 3, 8)
MAX_LISTED = 20
RED, AMBER, GREEN = "#d41f2e", "#c77700", "#1c8a5a"


class Rejected(Exception):
    """宛先が受け取りを拒否した。URL の失効など、再試行しても直らない失敗。"""


def handler(event, _context):
    keys = [
        {k: TypeDeserializer().deserialize(v) for k, v in record["dynamodb"]["Keys"].items()}
        for record in event["Records"]
        if record["eventName"] == "INSERT"
    ]
    notify(keys, load_channels())


def load_channels():
    value = boto3.client("ssm").get_parameter(Name=os.environ["CHANNELS_PARAMETER"], WithDecryption=True)
    return json.loads(value["Parameter"]["Value"])


def notify(keys, channels):
    # 再試行のときに送信済みの印を読めるよう、ストリームの内容ではなくテーブルの最新の値を使う。
    items = [store.events().get_item(Key=key, ConsistentRead=True).get("Item") for key in keys]
    items = [item for item in items if item and item["notify"] == "1"]
    problems, retry = [], False
    for channel, send in (("slack", send_slack), ("webhook", send_webhook)):
        if not channels.get(f"{channel}_url"):
            continue
        pending = [item for item in items if channel not in item.get("handled", set())]
        if not pending:
            continue
        try:
            send(channels, pending)
        except Rejected as error:
            problems.append(f"{channel}: {error}")
        except OSError as error:
            problems.append(f"{channel}: {type(error).__name__}")
            retry = True
            continue
        for item in pending:
            store.events().update_item(
                Key={"device_id": item["device_id"], "event_id": item["event_id"]},
                UpdateExpression="ADD handled :c",
                ExpressionAttributeValues={":c": {channel}},
            )
    if problems:
        # 例外にして Lambda のエラーとして数えさせ、CloudWatch アラームで運用者に知らせる。
        # 拒否された宛先は処理済みにしてあるので、再試行では何も送らずに終わる。
        raise RuntimeError(("will retry: " if retry else "gave up: ") + "; ".join(problems))


def post(url, body, headers=None):
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json", "User-Agent": "heartbeat-monitoring", **(headers or {})}
    )
    for wait in (*RETRY_WAITS_SEC, None):
        try:
            with urllib.request.urlopen(request, timeout=10):
                return
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code not in (408, 429):
                raise Rejected(f"HTTP {error.code}") from None
            if wait is None:
                raise
        except OSError:
            if wait is None:
                raise
        time.sleep(wait)


# ---- Slack


def escape(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _duration(ms):
    minutes = max(0, int(ms) // 60000)
    if minutes < 1:
        return "1分未満"
    if minutes < 60:
        return f"{minutes}分"
    if minutes < 1440:
        return f"{minutes // 60}時間" + (f"{minutes % 60}分" if minutes % 60 else "")
    return f"{minutes // 1440}日" + (f"{minutes % 1440 // 60}時間" if minutes % 1440 >= 60 else "")


def label(item):
    return f"{item['place']} {item['name']}".strip()


def _slack_time(ms):
    seconds = int(ms) // 1000
    fallback = datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"<!date^{seconds}^{{date_short_pretty}} {{time}}|{fallback}>"


def _why(item):
    if item.get("reason") == "disconnected":
        return "MQTT接続が切れたまま戻っていません"
    waited = model.timeout_sec(int(item["interval_sec"]), int(item["miss_count"])) * 1000
    return f"heartbeatが{_duration(waited)}以上届いていません"


def _down_for(item):
    return _duration(item["at"] - item["from"]) if item.get("from") else "不明"


SLACK_GROUPS = (
    # type, 色, 1 台のときの見出し, 複数台のときの見出し, 1 台のときの説明, 一覧に添える説明
    ("down", RED, "応答なし：", "{n}台が応答していません", lambda i: f"{_why(i)}。最終受信 {_slack_time(i['last_seen'])}", None),
    ("still_down", RED, "まだ応答がありません：", "{n}台がまだ応答していません", lambda i: f"停止から{_down_for(i)}たちました", lambda i: f"停止から{_down_for(i)}"),
    ("value_alert", AMBER, "値がしきい値を外れました：", "{n}台で値がしきい値を外れました", lambda i: f"{escape(i['detail'])}（条件 {escape(', '.join(i['warnings']))}）", lambda i: escape(i["detail"])),
    ("recovered", GREEN, "復旧しました：", "{n}台が復旧しました", lambda i: f"{_down_for(i)}停止していました", lambda i: f"{_down_for(i)}停止"),
)


def slack_message(items, dashboard_url):
    attachments, summaries = [], []
    for type_, color, one, many, describe, note in SLACK_GROUPS:
        group = [item for item in items if item["type"] == type_]
        if not group:
            continue
        if len(group) == 1:
            item = group[0]
            summary = one + label(item)
            lines = [f"*{one}{escape(label(item))}*（{item['device_id']}）", describe(item)]
        else:
            summary = many.format(n=len(group))
            lines = [f"*{summary}*"]
            lines += [f"• {escape(label(i))}（{note(i) if note else i['device_id']}）" for i in group[:MAX_LISTED]]
            if len(group) > MAX_LISTED:
                lines.append(f"ほか{len(group) - MAX_LISTED}台")
        lines.append(f"<{dashboard_url}|ダッシュボードで見る>")
        summaries.append(summary)
        attachments.append({"color": color, "fallback": summary, "mrkdwn_in": ["text"], "text": "\n".join(lines)})
    return {"attachments": attachments}


def send_slack(channels, items):
    message = slack_message(items, os.environ["DASHBOARD_URL"])
    post(channels["slack_url"], json.dumps(message, ensure_ascii=False).encode())


# ---- 汎用 Webhook


def _iso(ms):
    return datetime.fromtimestamp(int(ms) / 1000, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def webhook_body(items, dashboard_url):
    return {
        "version": 1,
        "dashboard_url": dashboard_url,
        "events": [
            {
                "id": f"{item['device_id']}/{item['event_id']}",
                "type": item["type"],
                "device_id": item["device_id"],
                "name": item["name"],
                "place": item["place"],
                "at": _iso(item["at"]),
                "down_since": _iso(item["from"]) if item.get("from") else None,
                "last_seen": _iso(item["last_seen"]) if item.get("last_seen") else None,
                "reason": item.get("reason"),
                "detail": item.get("detail"),
            }
            for item in items
        ],
    }


def send_webhook(channels, items):
    body = json.dumps(webhook_body(items, os.environ["DASHBOARD_URL"]), ensure_ascii=False).encode()
    headers = {}
    if channels.get("webhook_secret"):
        timestamp = str(int(time.time()))
        signature = hmac.new(channels["webhook_secret"].encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        headers = {"X-Heartbeat-Timestamp": timestamp, "X-Heartbeat-Signature": f"sha256={signature}"}
    post(channels["webhook_url"], body, headers)
