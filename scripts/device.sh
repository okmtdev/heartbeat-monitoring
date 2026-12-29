#!/usr/bin/env bash
# デバイスを 1 台ずつ登録・削除する。必要なのは AWS CLI だけ。
set -euo pipefail

usage() {
  cat <<'TEXT'
使い方:
  scripts/device.sh add <デバイスID> [--interval 秒] [--miss 回数] [--name 表示名] [--place 場所]
  scripts/device.sh remove <デバイスID> [--yes]
  scripts/device.sh list

add は証明書と秘密鍵を発行し、devices/<デバイスID>/ に置きます。デバイスIDには英数字と - _ が使えます。
例: scripts/device.sh add greenhouse-01 --interval 3600 --name "第1ハウス 温湿度計" --place 農場

デプロイ先が東京リージョン以外のときは、環境変数 HEARTBEAT_REGION にリージョンを指定してください。
TEXT
}

fail() {
  echo "エラー: $*" >&2
  exit 1
}

ROOT=$(cd "$(dirname "$0")/.." && pwd)
export AWS_PAGER=""

load_settings() {
  command -v aws >/dev/null || fail "AWS CLI が見つかりません。https://aws.amazon.com/cli/ から入れてください。"
  export AWS_REGION=${HEARTBEAT_REGION:-ap-northeast-1}
  export AWS_DEFAULT_REGION=$AWS_REGION
  local settings key value
  settings=$(aws ssm get-parameter --name "/${HEARTBEAT_NAME:-heartbeat}/device-script" --query Parameter.Value --output text 2>&1) || {
    [[ $settings != *ParameterNotFound* ]] || fail "$AWS_REGION に監視サービスが見つかりません。先にデプロイしてください。別のリージョンにあるときは、環境変数 HEARTBEAT_REGION で指定します。"
    fail "AWS から設定を読めませんでした。$settings"
  }
  while IFS='=' read -r key value; do
    case $key in
      IOT_ENDPOINT | IOT_POLICY | DEVICES_TABLE | DEFAULT_INTERVAL_SEC | DEFAULT_MISS_COUNT | DASHBOARD_URL) printf -v "$key" '%s' "$value" ;;
    esac
  done <<<"$settings"
}

check_id() {
  [[ ${1:-} =~ ^[a-zA-Z0-9_-]{1,64}$ ]] || fail "デバイスIDは 1〜64 文字の英数字と - _ で指定してください。"
}

check_number() { # 名前 値 最小 最大
  if [[ ! $2 =~ ^[0-9]{1,6}$ ]] || ((10#$2 < $3 || 10#$2 > $4)); then
    fail "$1 には $3〜$4 の整数を指定してください。"
  fi
}

check_text() { # 名前 値 最大文字数
  [[ $2 != *[\"\\]* && $2 != *[[:cntrl:]]* ]] || fail "$1 に \" と \\ と改行は使えません。"
  ((${#2} <= $3)) || fail "$1 は $3 文字以内にしてください。"
}

# 証明書を無効にして消し、AWS IoT からデバイスを消す。途中まで作った状態でも動く。
delete_thing() {
  local id=$1 arn certificate policy
  for arn in $(aws iot list-thing-principals --thing-name "$id" --query 'principals[]' --output text 2>/dev/null); do
    certificate=${arn##*/}
    aws iot update-certificate --certificate-id "$certificate" --new-status INACTIVE
    aws iot detach-thing-principal --thing-name "$id" --principal "$arn"
    for policy in $(aws iot list-attached-policies --target "$arn" --query 'policies[].policyName' --output text); do
      aws iot detach-policy --policy-name "$policy" --target "$arn"
    done
    aws iot delete-certificate --certificate-id "$certificate"
  done
  aws iot delete-thing --thing-name "$id"
}

add() {
  local id=${1:-} name="" place="" interval="" misses=""
  check_id "$id"
  shift
  while (($#)); do
    (($# >= 2)) || fail "$1 の値がありません。"
    case $1 in
      --interval) interval=$2 ;;
      --miss) misses=$2 ;;
      --name) name=$2 ;;
      --place) place=$2 ;;
      *) fail "知らない指定です: $1" ;;
    esac
    shift 2
  done

  load_settings
  interval=${interval:-$DEFAULT_INTERVAL_SEC} misses=${misses:-$DEFAULT_MISS_COUNT} name=${name:-$id}
  check_number --interval "$interval" 30 604800
  check_number --miss "$misses" 1 10
  check_text --name "$name" 80
  check_text --place "$place" 40

  local folder="$ROOT/devices/$id"
  [[ ! -e $folder ]] || fail "devices/$id がすでにあります。登録し直すときは、先に remove を実行してください。"
  if aws iot describe-thing --thing-name "$id" >/dev/null 2>&1; then
    fail "$id はすでに登録されています。登録し直すときは、先に remove を実行してください。"
  fi

  # 途中で失敗したら、作りかけの証明書などを残さない。
  CREATED_ID=$id CREATED_FOLDER=$folder
  trap 'echo "登録に失敗したため、作りかけのものを消しています。" >&2; delete_thing "$CREATED_ID" || true; rm -rf "$CREATED_FOLDER"' EXIT

  aws iot create-thing --thing-name "$id" >/dev/null
  mkdir -p "$ROOT/devices"
  (umask 077 && mkdir "$folder")
  local arn
  arn=$(umask 077 && aws iot create-keys-and-certificate --set-as-active \
    --certificate-pem-outfile "$folder/certificate.pem" --private-key-outfile "$folder/private.key" \
    --query certificateArn --output text)
  aws iot attach-thing-principal --thing-name "$id" --principal "$arn"
  aws iot attach-policy --policy-name "$IOT_POLICY" --target "$arn"

  cp "$ROOT/scripts/AmazonRootCA1.pem" "$folder/AmazonRootCA1.pem"
  printf '{\n  "device_id": "%s",\n  "endpoint": "%s",\n  "interval_sec": %d\n}\n' "$id" "$IOT_ENDPOINT" "$interval" >"$folder/config.json"
  (umask 077 && write_header "$id" "$interval" "$folder")

  local now error
  now=$(date +%s)000
  if ! error=$(aws dynamodb put-item --table-name "$DEVICES_TABLE" --condition-expression 'attribute_not_exists(device_id)' --item "{
    \"device_id\": {\"S\": \"$id\"}, \"name\": {\"S\": \"$name\"}, \"place\": {\"S\": \"$place\"},
    \"interval_sec\": {\"N\": \"$interval\"}, \"miss_count\": {\"N\": \"$misses\"},
    \"status\": {\"S\": \"pending\"}, \"status_since\": {\"N\": \"$now\"}, \"created_at\": {\"N\": \"$now\"}, \"paused\": {\"BOOL\": false}
  }" 2>&1); then
    [[ $error == *ConditionalCheckFailed* ]] || fail "$error"
    echo "$id の行がすでにあるため、監視の設定はそのまま使います。変えるときはダッシュボードから行ってください。"
  fi
  trap - EXIT

  cat <<TEXT
$id を登録しました。接続に必要なものは devices/$id/ にあります。

  config.json        接続先と送信間隔
  certificate.pem    証明書
  private.key        秘密鍵（再発行はできません。他の人に渡さないでください）
  AmazonRootCA1.pem  接続先を確かめるための証明書
  secrets.h          上の内容をまとめたもの（ESP32 用）

手元で試すには:
  pip install paho-mqtt
  python examples/python/heartbeat.py devices/$id

ダッシュボード: $DASHBOARD_URL
TEXT
}

write_header() { # ESP32 のサンプルが読み込むヘッダーファイル
  {
    echo '#pragma once'
    echo "#define DEVICE_ID \"$1\""
    echo "#define MQTT_ENDPOINT \"$IOT_ENDPOINT\""
    echo "#define DEFAULT_INTERVAL_SEC $2"
    local pair
    for pair in ROOT_CA:AmazonRootCA1.pem DEVICE_CERTIFICATE:certificate.pem DEVICE_PRIVATE_KEY:private.key; do
      echo "static const char ${pair%%:*}[] = R\"PEM("
      cat "$3/${pair#*:}"
      echo ')PEM";'
    done
  } >"$3/secrets.h"
}

remove() {
  local id=${1:-}
  check_id "$id"
  load_settings
  if [[ ${2:-} != --yes ]]; then
    echo "$id の証明書を無効にし、監視の対象から外します。devices/$id/ の秘密鍵も消え、元に戻せません。"
    echo "デバイスが動いていると、消した後もしばらく送信が続いて再び一覧に現れることがあります。先に止めてください。"
    read -r -p "削除するには、デバイスIDをもう一度入力してください: " answer
    [[ $answer == "$id" ]] || fail "一致しなかったため、何も削除していません。"
  fi

  if aws iot describe-thing --thing-name "$id" >/dev/null 2>&1; then
    delete_thing "$id"
  else
    echo "$id は AWS IoT にはありませんでした。監視の一覧からだけ外します。"
  fi
  # 残っている送信間隔の指示を消す。同じIDで登録し直したときに、古い指示が届くのを防ぐ。
  aws iot-data publish --endpoint-url "${AWS_ENDPOINT_URL:-https://$IOT_ENDPOINT}" \
    --topic "heartbeat/$id/config" --qos 1 --retain --payload '' ||
    echo "警告: heartbeat/$id/config に残っている送信間隔の指示を消せませんでした。" >&2
  aws dynamodb delete-item --table-name "$DEVICES_TABLE" --key "{\"device_id\": {\"S\": \"$id\"}}"
  rm -rf "${ROOT:?}/devices/$id"
  echo "$id を削除しました。"
}

list() {
  load_settings
  aws dynamodb scan --table-name "$DEVICES_TABLE" --output table \
    --query 'sort_by(Items, &device_id.S)[].{"1_ID": device_id.S, "2_状態": status.S, "3_名前": name.S, "4_場所": place.S, "5_間隔(秒)": interval_sec.N}'
  echo "ダッシュボード: $DASHBOARD_URL"
}

command=${1:-}
(($#)) && shift
case $command in
  add) add "$@" ;;
  remove) remove "$@" ;;
  list) list ;;
  -h | --help | help) usage ;;
  *)
    usage >&2
    exit 2
    ;;
esac
