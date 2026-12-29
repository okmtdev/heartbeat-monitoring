# heartbeat-monitoring

IoTデバイスが動いているかを見張り、応答がなくなったらSlackやWebhookに知らせるサービスです。自分のAWSアカウントに、Terraformで一度にデプロイできます。GitHub Actionsからの自動デプロイにも対応しています。

![タイル表示のダッシュボード](docs/tiles.png)

- デバイスは、決まった間隔でMQTTのメッセージ（heartbeat）を送るだけです。届かなくなると異常として扱います
- 送信間隔はデバイスごとに30秒から7日まで選べます。つなぎっぱなしの機器にも、1時間に1回だけ起きる電池駆動の機器にも使えます
- 使った分だけの料金で動きます。100台が1時間ごとに送る場合、AWSの料金は月0.5ドルほどです

> [!NOTE]
> 開発時の確認は、AWSを模したサーバー（moto）と手元のMQTTブローカーで行っています。実際のAWSアカウントへのデプロイと、ESP32の実機での動作は未確認です。うまくいかない点があればIssueで教えてください。

## できること

| | |
|---|---|
| **異常の検知** | 「2回続けて届かなければ異常」のように、デバイスごとに条件を決められます。MQTTの接続が切れたことを条件に加えると、つなぎっぱなしの機器の異常に数分で気づけます |
| **通知** | SlackとWebhook。異常と復旧を知らせ、停止が続けば6時間ごとにもう一度知らせます。同時に起きた異常は1通にまとめます |
| **値の警告** | heartbeatに電池残量などを添えると、しきい値を外れたときに知らせます |
| **ダッシュボード** | 一覧しやすいタイル表示と、24時間の波形が並ぶ記録表示を切り替えられます。稼働率（24時間・7日・30日）と履歴も見られます |
| **遠隔での設定変更** | 送信間隔を画面で変えると、次に接続したときにデバイスへ伝わります |
| **監視の一時停止** | メンテナンス中の通知を止められます。時間を決めておけば自動で再開します |
| **毎朝のまとめ** | 全体の状態と、過去24時間に起きた停止の数をSlackに送ります |
| **監視そのものの監視** | 監視の仕組みが止まったときは、Slackとは別の経路（メール）で知らせます |

![記録表示のダッシュボード](docs/record.png)

## 仕組み

```mermaid
flowchart LR
  device[デバイス] -- MQTT --> iot[AWS IoT Core]
  iot --> ingest[Lambda<br>受信]
  ingest --> db[(DynamoDB<br>状態と履歴)]
  timer[EventBridge<br>毎分] --> sweeper[Lambda<br>届かないデバイスを探す]
  sweeper --> db
  db -- 履歴の追加 --> notifier[Lambda<br>通知]
  notifier --> slack[Slack / Webhook]
  browser[ブラウザ] --> cf[CloudFront]
  cf --> files[S3<br>画面]
  cf --> api[API Gateway<br>+ Lambda]
  api --> db
  api -. 送信間隔の変更 .-> iot
```

常に動いているサーバーはありません。Lambdaは追加のライブラリを使わず、画面もビルドが要りません。

## はじめかた

### 1. 用意するもの

- AWSアカウント
- Slackに通知する場合は、[Incoming Webhook](https://api.slack.com/messaging/webhooks)のURL

### 2. デプロイする

方法は2つあります。迷ったら、手元に何も入れなくてよい方法Aがおすすめです。

| | 方法A: GitHub Actionsから | 方法B: 手元から |
|---|---|---|
| 必要なもの | ブラウザだけ | Terraform 1.11以上とAWS CLI |
| 更新のしかた | `main`に入ると自動でデプロイ | そのつど`terraform apply` |
| Terraformの状態ファイル | 自分のAWSアカウントのS3 | 手元のPC |

#### 方法A: GitHub Actionsから自動でデプロイする

このリポジトリをフォークして使う場合は、先にフォーク先の**Actions**タブを開いて有効にしてください。

**① AWS側の準備（1回だけ）**

AWSの管理画面で[CloudShell](https://console.aws.amazon.com/cloudshell/)を開き、次を実行します。`<ユーザー名>`は自分のGitHubのものに変えてください。

```bash
git clone https://github.com/<ユーザー名>/heartbeat-monitoring.git && cd heartbeat-monitoring
```

```bash
./scripts/setup-deploy.sh <ユーザー名>/heartbeat-monitoring
```

状態ファイルの置き場（S3）と、GitHubに渡す権限（IAMロール）ができます。東京以外のリージョンを使うときは、先に`export HEARTBEAT_REGION=us-west-2`のように指定します。

**② GitHubに3つの値を設定する**

リポジトリの**Settings → Secrets and variables → Actions**で設定します。

| 種類 | 名前 | 値 |
|---|---|---|
| Secrets | `AWS_ROLE_ARN` | ①の最後に表示された値 |
| Secrets | `TERRAFORM_TFVARS` | [`terraform.tfvars.example`](terraform/terraform.tfvars.example)を書き換えたもの。ファイルの中身をそのまま貼り付けます |
| Variables | `HEARTBEAT_REGION` | `ap-northeast-1`など。これを設定すると自動デプロイが有効になります |

**③ デプロイする**

**Actions → CI → Run workflow**を押します。テストが通るとデプロイが始まります。次からは、`main`に変更が入るたびに自動で行われます。

AWSの鍵はGitHubに保存しません。実行のたびに、`main`ブランチからだけ使える短時間の権限を受け取ります（OIDC）。

#### 方法B: 手元からデプロイする

[Terraform](https://developer.hashicorp.com/terraform/install)と[AWS CLI](https://aws.amazon.com/cli/)を入れ、AWSにログインしておきます。

```bash
git clone https://github.com/okmtdev/heartbeat-monitoring.git && cd heartbeat-monitoring
```

```bash
cp terraform/terraform.tfvars.example terraform/terraform.tfvars
```

`terraform/terraform.tfvars`を開き、メールアドレスとSlackのURLを書き換えます。

```bash
terraform -chdir=terraform init
```

```bash
terraform -chdir=terraform apply
```

`terraform/`にできる`terraform.tfstate`は、何を作ったかの記録です。なくすと更新も削除もできなくなるため、消さないでください。

後から方法Aに切り替えるときは、①を済ませてから、同じPCで一度だけ`./scripts/deploy.sh`を実行してください。手元の状態ファイルをS3に移します。

### 3. ログインする

CloudFrontの作成があるため、デプロイには数分かかります。終わるとメールが2通届きます。

- **ログインの案内**: ダッシュボードのURLと仮パスワードが書かれています。最初のログインで新しいパスワードを決めます
- **AWS Notificationsの確認**: `alarm_email`を設定した場合に届きます。「Confirm subscription」を押すまで、監視が止まったときのメールは届きません

### 4. デバイスを登録する

AWS CLIが使える場所で実行します。方法Aで使ったCloudShellでも構いません。

```bash
./scripts/device.sh add greenhouse-01 --interval 3600 --name "第1ハウス 温湿度計" --place 農場
```

証明書と秘密鍵が`devices/greenhouse-01/`にできます。このフォルダの中身をデバイスに入れてください。秘密鍵は再発行できず、コミットもされません。

CloudShellで登録したときは、`zip -r greenhouse-01.zip devices/greenhouse-01`でまとめ、右上の**Actions → Download file**から取り出せます。取り出したら、CloudShellに残ったファイルは消してください。

### 5. heartbeatを送る

まずPCをデバイスに見立てて試せます。

```bash
pip install paho-mqtt
```

```bash
python examples/python/heartbeat.py devices/greenhouse-01
```

ダッシュボードのタイルが「未接続」から「たった今」に変われば成功です。止めたまま待つと、異常の通知が届きます（早く試すには、登録のときに`--interval 60`を付けます）。

デバイス用のサンプルは2つあります。

- [`examples/python`](examples/python/heartbeat.py): Raspberry PiなどのLinux機器
- [`examples/esp32`](examples/esp32/heartbeat/heartbeat.ino): 送るときだけ起きるESP32（Arduino）

登録したデバイスの一覧と削除にも、同じスクリプトを使います。

```bash
./scripts/device.sh list
```

```bash
./scripts/device.sh remove greenhouse-01
```

## デバイス側の決まりごと

MQTTで接続できれば、どの言語や機器でも使えます。

| 項目 | 内容 |
|---|---|
| 接続先 | `config.json`の`endpoint`、ポート8883（TLS、証明書による認証） |
| クライアントID | デバイスID。ほかの名前では接続を断られます |
| 送信先 | `heartbeat/<デバイスID>` |
| 内容 | 自由です。空でも構いません。JSONの数値や短い文字列は、合わせて256バイトまでダッシュボードに表示されます |
| 送信間隔の指示 | `heartbeat/<デバイスID>/config`を購読すると、変更があったときに`{"interval_sec": 3600}`が届きます。使わなくても構いません |

時刻はAWSが受け取ったときのものを使うため、デバイスの時計は合っていなくても構いません。

### 異常とみなすまでの時間

```
送信間隔 × 届かない回数 + 余裕（送信間隔の1/5。30秒〜10分の範囲）
```

確認は毎分行うため、気づくまでにさらに最長1分ほどかかります。

| 送信間隔 | 2回届かなければ異常とする場合 |
|---|---|
| 1分 | 約3.5分 |
| 5分 | 約12分 |
| 1時間 | 約2時間11分 |
| 1日 | 約2日と11分 |

つなぎっぱなしの機器では、画面の「MQTT接続が切れたとき」を設定すると、接続が切れてから指定した時間で気づけます。電源が突然切れた場合、AWS IoTが切断と判断するまでに、デバイスが指定したkeepaliveの1.5倍の時間がかかります。

## 携帯回線で使うときの通信量

1回の送信で最も多いのは、データではなくTLSの接続にかかる通信です。手元で計測した値から計算すると、次のようになります。

| 使い方 | 1か月の通信量 |
|---|---|
| 1時間ごとに接続して送る | 約5〜8MB |
| 1日1回 接続して送る | 約0.2〜0.4MB |
| 5分ごとに接続し直して送る | 約62〜98MB |
| 接続を保って5分ごとに送る | 約3MB |
| 接続を保って1分ごとに送る | 約12MB |

送信が20分に1回より少なければ送るときだけ接続し、多ければ接続を保つ方が通信量を抑えられます。Pythonのサンプルは自動で切り替えます。画面で送信間隔を選ぶと、通信量の目安も表示されます。

IoT向けのSIMには、[1NCE](https://www.1nce.com/ja-jp/softbank-iot-sim-card)（10年間・500MBで2,000円の前払い）や[SORACOM](https://soracom.jp/store/13380/)があります。1時間ごとの送信なら、1NCEの500MBで5年から8年ほど使える計算です。料金は2026年12月に調べたものなので、契約の前に確かめてください。

<details>
<summary>計算に使った値</summary>

TCP/IPのヘッダーを含めて、手元のMQTTブローカーとの通信を計測しました。

- 接続から切断まで1回: 約6.5KB（TLS 1.2、マイコンに近い設定）〜約10.4KB（Python）。AWSの証明書の大きさなどの違いを見込み、計算では7.2〜11.3KBを使っています
- 接続を保ったままの送信1回: 261バイト

基地局とのやり取りや、電波が悪いときの再送は含みません。

</details>

## 設定

方法Aではシークレットの`TERRAFORM_TFVARS`に、方法Bでは`terraform/terraform.tfvars`に書きます。変えたら、もう一度デプロイしてください。

| 変数 | 既定値 | 内容 |
|---|---|---|
| `dashboard_users` | `[]` | ダッシュボードにログインする人のメールアドレス |
| `require_mfa` | `false` | ログインに認証アプリを必須にする |
| `slack_webhook_url` | なし | SlackのIncoming WebhookのURL |
| `webhook_url` | なし | JSONを送る先のURL |
| `webhook_secret` | なし | Webhookの署名に使う文字列 |
| `remind_after_hours` | `6` | 停止が続くとき、何時間ごとに再び知らせるか。`0`で再通知なし |
| `daily_summary_time` | `"9:00"` | 毎日のまとめを送る時刻。空で送らない |
| `timezone` | `"Asia/Tokyo"` | 上の時刻のタイムゾーン |
| `alarm_email` | なし | 監視の仕組みが止まったときの連絡先 |
| `default_interval_sec` | `3600` | 送信間隔の既定値（秒） |
| `default_miss_count` | `2` | 何回届かなければ異常とみなすかの既定値 |
| `event_retention_days` | `90` | 履歴を残す日数（31以上） |
| `region` | `"ap-northeast-1"` | デプロイ先のリージョン。方法Aでは代わりに変数`HEARTBEAT_REGION`で指定します |
| `name` | `"heartbeat"` | リソース名の先頭に付ける文字列。方法Aでは変えられません |

送信間隔や異常の条件は、登録した後に画面からデバイスごとに変えられます。

### Webhookで届く内容

```json
{
  "version": 1,
  "dashboard_url": "https://xxxx.cloudfront.net",
  "events": [
    {
      "id": "greenhouse-03/1798540000000#down",
      "type": "down",
      "device_id": "greenhouse-03",
      "name": "第3ハウス 温湿度計",
      "place": "農場",
      "at": "2026-12-29T10:26:40Z",
      "down_since": "2026-12-29T09:13:20Z",
      "last_seen": "2026-12-29T08:13:20Z",
      "reason": "no_heartbeat",
      "detail": null
    }
  ]
}
```

- `type`: `down`（応答なし）、`still_down`（停止が続いている）、`recovered`（復旧）、`value_alert`（値の警告）
- `reason`: `no_heartbeat`（heartbeatが届かない）、`disconnected`（MQTTの接続が切れた）
- 2xx以外を返すと再試行します。同じ通知が2回届くことがあるため、`id`で重複を除いてください

`webhook_secret`を設定すると、送信元を確かめるためのヘッダーが付きます。

```python
expected = hmac.new(secret, timestamp + b"." + body, hashlib.sha256).hexdigest()
hmac.compare_digest(f"sha256={expected}", headers["X-Heartbeat-Signature"])
# timestamp は X-Heartbeat-Timestamp の値。古すぎるものは拒否すると、使い回しを防げる
```

## AWSの料金の目安

東京リージョンの定価から計算した概算です。無料枠と、ダッシュボードを開いている間の通信は含みません。

| 台数と送信間隔 | 1か月 |
|---|---|
| 10台、1時間ごと | 約0.1ドル |
| 100台、1時間ごと | 約0.5ドル |
| 1,000台、1時間ごと | 約5ドル |
| 100台、5分ごと（接続を保つ） | 約3ドル |
| 100台、1分ごと（接続を保つ） | 約12ドル |

`alarm_email`を設定するとCloudWatchのアラームが7個できます。アカウント全体で10個までは無料で、超えた分は1個あたり月0.1ドルです。

## セキュリティ

- デバイスごとに別の証明書を発行します。1台の秘密鍵が漏れても、ほかのデバイスになりすますことはできません
- ダッシュボードに自分で利用登録することはできません。`dashboard_users`に書いた人だけが使えます
- ログインした人は全員、すべてのデバイスの設定を変えられます。閲覧だけの権限はありません
- **Terraformの状態ファイルには、SlackのURLなどがそのまま入ります。** 方法Aでは、暗号化した非公開のS3に置きます。方法Bでは手元の`terraform.tfstate`にあるため、人に渡さないでください
- 方法Aを使うと、**`main`に書き込める人は、AWS上のこのサービスを自由に変えられます。** IAMロールの権限も書き換えられるため、書き込み権限は信頼できる人だけに渡してください
- 公開リポジトリでは、GitHub Actionsのログを誰でも見られます。メールアドレス・通知先のURL・AWSアカウントIDは伏せ字にし、変更の詳しい中身は出しません

## 削除する

先に、登録したデバイスを`./scripts/device.sh remove`ですべて削除します。デバイスの証明書はTerraformの管理外にあり、残っているとポリシーを削除できません。

方法Bでデプロイした場合:

```bash
terraform -chdir=terraform destroy
```

方法Aでデプロイした場合は、手元にTerraformとAWS CLIを入れ、`TERRAFORM_TFVARS`と同じ内容の`terraform/terraform.tfvars`を置いてから実行します。先にGitHubの変数`HEARTBEAT_REGION`を消すと、自動デプロイで作り直されるのを防げます。

```bash
./scripts/deploy.sh destroy
```

```bash
aws cloudformation delete-stack --stack-name heartbeat-deploy-setup --region ap-northeast-1
```

状態ファイルを置いたS3バケット（`heartbeat-tfstate-`で始まるもの）だけは、誤って消えないように残ります。不要なら管理画面から削除してください。

履歴を含め、すべてのデータが消えます。

## 知っておいてほしいこと

- トピック名が固定のため、同じアカウントの同じリージョンに2つはデプロイできません
- 毎分、全デバイスの行を読みます。数千台までを想定していて、それより多い場合は設計の見直しが必要です
- AWSのリージョン全体が止まると、この監視も止まります。そのことを知らせる仕組みは、AWSの外には用意していません
- 画面と通知は日本語だけです

## 開発

AWSがなくても、架空のデータでダッシュボードを動かせます。

```bash
pip install -r backend/requirements-dev.txt
```

```bash
python dev/local.py
```

`http://localhost:8080`を開きます。本番と同じLambdaのコードが、メモリ上のDynamoDBにつながって動きます。

テスト:

```bash
(cd backend && pytest) && (cd dashboard && node --test)
```

| フォルダ | 内容 |
|---|---|
| `backend/` | Lambda（Python）。判定のルールは`heartbeat/model.py`にまとまっています |
| `dashboard/` | 画面（HTMLとJavaScript、ビルド不要） |
| `terraform/` | AWSの構成 |
| `scripts/` | デバイスの登録と、自動デプロイ |
| `examples/` | デバイス側のサンプル |

## ライセンス

[MIT](LICENSE)。フォントの[Barlow](https://github.com/jpt/barlow)は[SIL Open Font License](dashboard/fonts/OFL.txt)です。
