variable "region" {
  description = "デプロイ先のリージョン"
  type        = string
  default     = "ap-northeast-1"
}

variable "name" {
  description = "作成するリソースの名前の先頭に付ける文字列"
  type        = string
  default     = "heartbeat"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,23}$", var.name))
    error_message = "name は英小文字で始まる 2〜24 文字の英小文字・数字・ハイフンにしてください。"
  }
}

# ---- ダッシュボード

variable "dashboard_users" {
  description = "ダッシュボードにログインする人のメールアドレス。仮パスワードがメールで届く"
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for email in var.dashboard_users : can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", email))])
    error_message = "dashboard_users にはメールアドレスを指定してください。"
  }
}

variable "require_mfa" {
  description = "ログインに認証アプリ（TOTP）を必須にする"
  type        = bool
  default     = false
}

# ---- 通知

variable "slack_webhook_url" {
  description = "Slack の Incoming Webhook の URL。空なら Slack に送らない"
  type        = string
  default     = ""
  sensitive   = true

  validation {
    condition     = var.slack_webhook_url == "" || startswith(var.slack_webhook_url, "https://")
    error_message = "slack_webhook_url は https:// で始まる URL にしてください。"
  }
}

variable "webhook_url" {
  description = "状態が変わったときに JSON を POST する URL。空なら送らない"
  type        = string
  default     = ""
  sensitive   = true

  validation {
    condition     = var.webhook_url == "" || startswith(var.webhook_url, "https://")
    error_message = "webhook_url は https:// で始まる URL にしてください。"
  }
}

variable "webhook_secret" {
  description = "Webhook の署名に使う秘密の文字列。空なら署名を付けない"
  type        = string
  default     = ""
  sensitive   = true
}

variable "remind_after_hours" {
  description = "停止が続いているとき、何時間ごとに再び通知するか。0 なら再通知しない"
  type        = number
  default     = 6

  validation {
    condition     = var.remind_after_hours >= 0 && floor(var.remind_after_hours) == var.remind_after_hours
    error_message = "remind_after_hours は 0 以上の整数にしてください。"
  }
}

variable "daily_summary_time" {
  description = "毎日のまとめを Slack に送る時刻（例 \"9:00\"）。空なら送らない"
  type        = string
  default     = "9:00"

  validation {
    condition     = var.daily_summary_time == "" || can(regex("^([01]?[0-9]|2[0-3]):[0-5][0-9]$", var.daily_summary_time))
    error_message = "daily_summary_time は \"9:00\" の形で指定してください。"
  }
}

variable "timezone" {
  description = "daily_summary_time のタイムゾーン"
  type        = string
  default     = "Asia/Tokyo"
}

variable "alarm_email" {
  description = "監視の仕組み自体が止まったときに知らせるメールアドレス。空ならアラームを作らない"
  type        = string
  default     = ""
}

# ---- 監視の既定値。デバイスごとの値はダッシュボードから変えられる

variable "default_interval_sec" {
  description = "送信間隔の既定値（秒）"
  type        = number
  default     = 3600

  validation {
    condition     = var.default_interval_sec >= 30 && var.default_interval_sec <= 604800
    error_message = "default_interval_sec は 30〜604800 にしてください。"
  }
}

variable "default_miss_count" {
  description = "何回続けて届かなければ異常とみなすかの既定値"
  type        = number
  default     = 2

  validation {
    condition     = var.default_miss_count >= 1 && var.default_miss_count <= 10
    error_message = "default_miss_count は 1〜10 にしてください。"
  }
}

variable "event_retention_days" {
  description = "停止や復旧の履歴を残す日数。稼働率は最長 30 日分を計算するため、31 日以上にする"
  type        = number
  default     = 90

  validation {
    condition     = var.event_retention_days >= 31
    error_message = "event_retention_days は 31 以上にしてください。"
  }
}
