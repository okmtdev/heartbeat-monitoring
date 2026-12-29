"""死活判定のルール。AWS を呼ばない純粋な関数だけを置く。

時刻はすべて epoch ミリ秒、期間は秒で扱う。
"""

import re

DEVICE_ID = re.compile(r"[a-zA-Z0-9:_-]{1,128}")

INTERVAL_RANGE = (30, 7 * 86400)
MISS_RANGE = (1, 10)
GRACE_RANGE = (10, 86400)

# これより間隔が長いデバイスは、1 回ごとの抜けを履歴に残す。
# 短い間隔のデバイスで同じことをすると、わずかな揺らぎで履歴が埋まってしまう。
SPARSE_INTERVAL_SEC = 1800


def margin_sec(interval_sec):
    """送信時刻のずれや接続にかかる時間を吸収する余裕。"""
    return min(600, max(30, interval_sec // 5))


def timeout_sec(interval_sec, miss_count):
    return interval_sec * miss_count + margin_sec(interval_sec)


def active_interval(device):
    """デバイスがいま実際に使っている送信間隔。

    画面で変えた間隔は、デバイスが次に接続したときに伝わる。それまでは前の間隔で判定しないと、
    1 時間を 5 分に縮めた直後に誤って異常になる。
    """
    return device.get("active_interval_sec") or device["interval_sec"]


def _expected_since(device):
    """heartbeat を待ち始めた時刻。監視を再開した直後は、再開した時刻から数える。"""
    return max(device["last_seen"], device.get("watch_from") or 0)


def find_down(device, now):
    """応答中のデバイスが異常なら (理由, 停止の開始時刻) を、正常なら None を返す。"""
    if device["status"] != "up" or device.get("paused"):
        return None

    grace = device.get("disconnect_grace_sec")
    dropped_at = device.get("connection_at") or 0
    if (
        grace is not None
        and device.get("connected") is False
        and dropped_at >= _expected_since(device)
        and now - dropped_at >= grace * 1000
    ):
        return "disconnected", dropped_at

    interval = active_interval(device)
    since = _expected_since(device)
    if now - since > timeout_sec(interval, device["miss_count"]) * 1000:
        return "no_heartbeat", since + interval * 1000
    return None


def missed_from(device, now):
    """予定の時刻を過ぎても届いていなければ、その最初の予定時刻を返す。

    まだ「異常」ではない 1 回だけの抜けも対象にする。
    """
    if device.get("paused") or not device.get("last_seen"):
        return None
    interval = active_interval(device)
    if interval < SPARSE_INTERVAL_SEC:
        return None
    since = _expected_since(device)
    if now - since > (interval + margin_sec(interval)) * 1000:
        return since + interval * 1000
    return None


# ---- 値のしきい値


def rule_label(rule):
    return f"{rule['key']} {rule['op']} {rule['value']:g}"


def breached(rules, values, already):
    """しきい値を外れているルールの表示名を返す。

    一度警告したものは、しきい値から 5% 戻るまで解除しない。境目で値が揺れるたびに
    通知が出るのを防ぐため。値が届かなかった回は、前回の状態を引き継ぐ。
    """
    result = []
    for rule in rules:
        label = rule_label(rule)
        value = values.get(rule["key"])
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            hit = label in already
        else:
            slack = abs(rule["value"]) * 0.05 if label in already else 0
            hit = value < rule["value"] + slack if rule["op"] == "<" else value > rule["value"] - slack
        if hit:
            result.append(label)
    return result


# ---- 稼働率


def _clip(spans, start, end):
    return [(max(a, start), min(b, end)) for a, b in spans if b > start and a < end]


def _length(spans):
    return sum(b - a for a, b in spans)


def uptime(device, events, now, days):
    """監視していた時間のうち、応答していた割合（%）。まだ測れないときは None を返す。"""
    if not device.get("first_seen_at"):
        return None
    start, end = max(now - days * 86400_000, int(device["first_seen_at"])), now
    down = [(int(e["from"]), int(e["at"])) for e in events if e["type"] == "recovered" and e.get("from")]
    off = [(int(e["from"]), int(e["at"])) for e in events if e["type"] == "resumed" and e.get("from")]
    if device["status"] == "down" and device.get("gap_from"):
        down.append((int(device["gap_from"]), now))
    if device.get("paused") and device.get("paused_at"):
        off.append((int(device["paused_at"]), now))
    down, off = _clip(down, start, end), _clip(off, start, end)
    watched = end - start - _length(off)
    if watched <= 0:
        return None
    lost = _length(down) - sum(_length(_clip(down, a, b)) for a, b in off)
    return round(100 * (1 - lost / watched), 2)
