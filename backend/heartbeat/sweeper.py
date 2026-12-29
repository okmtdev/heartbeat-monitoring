"""1 分ごとに起動し、heartbeat が途切れたデバイスを見つける。期限つきの監視停止もここで解除する。"""

import json
import os

from boto3.dynamodb.conditions import Attr

from . import model, store


def sweep(now):
    remind_after = int(os.environ.get("REMIND_AFTER_HOURS", 6)) * 3600 * 1000
    failures = []
    changed = 0
    being_watched = Attr("status").is_in(["up", "down"]) & Attr("paused").eq(False)
    pause_ended = Attr("paused").eq(True) & Attr("paused_until").lte(now)
    watched = store.all_devices(FilterExpression=being_watched | pause_ended)
    for device in watched:
        try:
            if device["paused"]:
                changed += store.update_settings(device, {"paused": False}, now) is not None
                continue
            if device["status"] == "down":
                if remind_after and now - device["last_alert_at"] >= remind_after:
                    changed += store.remind(device, now)
                continue
            found = model.find_down(device, now)
            if found:
                changed += store.mark_down(device, *found, now)
        except Exception as error:  # 1 台の失敗で残りの判定を止めない
            failures.append(f"{device['device_id']}: {error}")
    print(json.dumps({"watched": len(watched), "changed": int(changed), "failures": failures}, ensure_ascii=False))
    if failures:
        raise RuntimeError(f"{len(failures)} device(s) could not be checked")
    return int(changed)


def handler(_event, _context):
    sweep(store.now_ms())
