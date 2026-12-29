"""毎日決まった時刻に、全体の状況を Slack へ 1 通だけ送る。

異常がない日にも届くので、「通知が来ない」のが正常なのか故障なのかを見分けられる。
"""

import json
import os

from . import notifier, store


def summary(devices, events, dashboard_url):
    def labels(items):
        shown = [notifier.escape(notifier.label(i)) for i in items[: notifier.MAX_LISTED]]
        rest = len(items) - len(shown)
        return "、".join(shown) + (f" ほか{rest}台" if rest else "")

    watched = [d for d in devices if not d["paused"]]
    down = [d for d in watched if d["status"] == "down"]
    up = [d for d in watched if d["status"] == "up"]
    warned = [d for d in up if d.get("warnings")]
    pending = [d for d in watched if d["status"] == "pending"]
    outages = [e for e in events if e["type"] == "down"]
    title = f"{len(down)}台が応答していません（{len(up)}台は応答中）" if down else f"{len(up)}台すべて応答しています"
    if not up and not down:
        title = "監視中のデバイスはまだありません"
    lines = [f"*今日の状況：{title}*"]
    if down:
        lines.append(f"応答なし：{labels(down)}")
    if warned:
        lines.append(f"値の警告：{labels(warned)}")
    if pending:
        lines.append(f"未接続：{labels(pending)}")
    if len(watched) < len(devices):
        lines.append(f"監視を停止中：{len(devices) - len(watched)}台")
    lines.append(f"過去24時間に起きた停止：{len(outages)}回")
    lines.append(f"<{dashboard_url}|ダッシュボードで見る>")
    color = notifier.RED if down else notifier.AMBER if warned else notifier.GREEN
    return {"attachments": [{"color": color, "fallback": title, "mrkdwn_in": ["text"], "text": "\n".join(lines)}]}


def handler(_event, _context):
    channels = notifier.load_channels()
    if not channels.get("slack_url"):
        return
    now = store.now_ms()
    message = summary(store.all_devices(), store.recent_events(now - 24 * 3600 * 1000), os.environ["DASHBOARD_URL"])
    notifier.post(channels["slack_url"], json.dumps(message, ensure_ascii=False).encode())
