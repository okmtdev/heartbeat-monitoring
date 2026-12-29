// ESP32 が目を覚ますたびに heartbeat を 1 回送り、次の時刻まで深く眠るサンプル（Arduino）。
//
// 準備:
//   1. ライブラリマネージャーで PubSubClient（Nick O'Leary）を入れる
//   2. scripts/device.sh が作った devices/<デバイスID>/secrets.h を、このファイルと同じフォルダに置く
//   3. 下の WIFI_SSID と WIFI_PASSWORD を書き換える
//
// 携帯回線のモジュールを使うときは、WiFiClientSecure を TinyGSM などの TLS 対応クライアントに替える。

#include <Preferences.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>

#include "secrets.h"

const char WIFI_SSID[] = "your-ssid";
const char WIFI_PASSWORD[] = "your-password";

const uint32_t RETRY_SEC = 60;                 // 送れなかったとき、最初に待つ時間
const uint32_t CONFIG_WAIT_MS = 1500;          // 送信間隔の指示が届くのを待つ時間
RTC_DATA_ATTR uint8_t failures = 0;            // 眠っている間も残る

const String topic = String("heartbeat/") + DEVICE_ID;
const String configTopic = topic + "/config";

Preferences preferences;
WiFiClientSecure network;
PubSubClient mqtt(network);
uint32_t intervalSec;

// {"interval_sec":3600} の形で届く。
void onConfig(char*, byte* payload, unsigned int length) {
  String text;
  for (unsigned int i = 0; i < length; i++) text += (char)payload[i];
  const int key = text.indexOf("\"interval_sec\"");
  const int colon = text.indexOf(':', key);
  if (key < 0 || colon < 0) return;
  const long value = text.substring(colon + 1).toInt();
  if (value < 30 || value > 604800 || (uint32_t)value == intervalSec) return;
  intervalSec = value;
  preferences.putUInt("interval", intervalSec);
}

bool sendHeartbeat() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  for (const uint32_t start = millis(); WiFi.status() != WL_CONNECTED; delay(100)) {
    if (millis() - start > 20000) return false;
  }

  network.setCACert(ROOT_CA);
  network.setCertificate(DEVICE_CERTIFICATE);
  network.setPrivateKey(DEVICE_PRIVATE_KEY);
  mqtt.setServer(MQTT_ENDPOINT, 8883);
  mqtt.setCallback(onConfig);
  if (!mqtt.connect(DEVICE_ID)) {
    Serial.printf("MQTT に接続できませんでした: %d\n", mqtt.state());
    return false;
  }

  mqtt.subscribe(configTopic.c_str(), 1);
  // ここに電池の電圧やセンサーの値を足すと、ダッシュボードに表示され、警告の条件にも使える。
  const String values = String("{\"rssi\":") + (int)WiFi.RSSI() + "}";
  const bool sent = mqtt.publish(topic.c_str(), values.c_str());

  bool connected = true;
  for (const uint32_t start = millis(); connected && millis() - start < CONFIG_WAIT_MS; delay(10)) connected = mqtt.loop();
  mqtt.disconnect();
  return sent && connected;
}

void setup() {
  Serial.begin(115200);
  preferences.begin("heartbeat");
  intervalSec = preferences.getUInt("interval", DEFAULT_INTERVAL_SEC);

  const bool sent = sendHeartbeat();
  uint32_t sleepSec = intervalSec;
  if (sent) {
    failures = 0;
  } else {
    // 60, 120, 240… 秒と間をあけてやり直す。電池を使い切らないよう、送信間隔より短くはしすぎない。
    sleepSec = min(intervalSec, RETRY_SEC << min<uint8_t>(failures, 6));
    if (failures < 255) failures++;
  }
  Serial.printf("%s。%u 秒眠ります\n", sent ? "送りました" : "送れませんでした", (unsigned)sleepSec);
  Serial.flush();

  // 起きていた時間のぶん早く起き、送信の時刻がずれていくのを抑える。
  const uint64_t awakeUs = (uint64_t)millis() * 1000;
  const uint64_t sleepUs = (uint64_t)sleepSec * 1000000;
  esp_sleep_enable_timer_wakeup(sleepUs > awakeUs + 1000000 ? sleepUs - awakeUs : 1000000);
  esp_deep_sleep_start();
}

void loop() {}
