"""heartbeat を送り続けるサンプル。

    pip install paho-mqtt
    python heartbeat.py ../../devices/my-device-01

送信間隔が 20 分以上なら送るときだけ接続し、短ければ接続を保つ。通信量が少なくなる方を選んでいる。
ダッシュボードで変えた送信間隔は、次に接続したときに受け取って config.json に保存する。
"""

import json
import os
import random
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

STAY_CONNECTED_BELOW_SEC = 20 * 60
TIMEOUT_SEC = 30


def read_values():
    """heartbeat に添える値。ダッシュボードに表示され、しきい値の警告にも使える。空でもよい。"""
    values = {}
    if hasattr(os, "getloadavg"):
        values["load"] = round(os.getloadavg()[0], 2)
    return values


class Device:
    def __init__(self, folder):
        self.config_file = folder / "config.json"
        self.config = json.loads(self.config_file.read_text())
        self.topic = f"heartbeat/{self.config['device_id']}"
        self.ready = threading.Event()  # 接続し、設定の購読も済んだ

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.config["device_id"])
        self.client.tls_set(folder / "AmazonRootCA1.pem", folder / "certificate.pem", folder / "private.key")
        self.client.reconnect_delay_set(min_delay=1, max_delay=300)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = lambda *_: self.ready.clear()
        self.client.on_subscribe = lambda *_: self.ready.set()
        self.client.on_message = self.on_config

    @property
    def interval(self):
        return self.config["interval_sec"]

    @property
    def stays_connected(self):
        return self.interval < STAY_CONNECTED_BELOW_SEC

    def on_connect(self, client, userdata, flags, reason, properties):
        if reason.is_failure:
            log(f"接続を断られました: {reason}")
        else:
            client.subscribe(f"{self.topic}/config", qos=1)

    def on_config(self, client, userdata, message):
        try:
            interval = json.loads(message.payload)["interval_sec"]
        except (ValueError, KeyError, TypeError):
            return
        if type(interval) is not int or not 30 <= interval <= 7 * 86400 or interval == self.interval:
            return
        log(f"送信間隔を {self.interval} 秒から {interval} 秒に変えます")
        self.config["interval_sec"] = interval
        temporary = self.config_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.config, indent=2) + "\n")
        temporary.replace(self.config_file)

    def send(self):
        """1 回送る。届いたことをサーバーが確認するまで待ち、だめなら例外を投げる。"""
        if not self.client.is_connected():
            self.client.loop_stop()
            self.ready.clear()
            self.client.connect(self.config["endpoint"], 8883, keepalive=1200)
            self.client.loop_start()
        if not self.ready.wait(TIMEOUT_SEC):
            raise TimeoutError("接続できませんでした")
        message = self.client.publish(self.topic, json.dumps(read_values()), qos=1)
        message.wait_for_publish(TIMEOUT_SEC)
        if not message.is_published():
            raise TimeoutError("届いたことを確認できませんでした")

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    device = Device(Path(sys.argv[1]))
    due = time.monotonic()
    failures = 0
    while True:
        try:
            device.send()
        except (OSError, ValueError, RuntimeError) as error:
            # 復旧した瞬間に全台が一斉につながないよう、待つ時間をばらつかせる。
            failures += 1
            wait = min(300, 5 * 2**failures) * random.uniform(0.5, 1)
            log(f"送れませんでした（{error}）。{wait:.0f} 秒後にやり直します")
            device.close()
            time.sleep(wait)
            continue
        failures = 0
        log(f"送りました。次は {device.interval} 秒後です")
        if not device.stays_connected:
            device.close()
        # 前の予定から数えることで、送信にかかった時間のぶんずれていくのを防ぐ。
        due += device.interval
        if due < time.monotonic():
            due = time.monotonic() + device.interval
        while (left := due - time.monotonic()) > 0:
            before = device.interval
            time.sleep(min(left, 1))
            if device.interval != before:
                due = min(due, time.monotonic() + device.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
