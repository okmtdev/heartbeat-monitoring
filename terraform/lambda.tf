data "archive_file" "backend" {
  type        = "zip"
  output_path = "${path.module}/.build/backend.zip"

  dynamic "source" {
    for_each = fileset("${path.module}/../backend/heartbeat", "*.py")

    content {
      filename = "heartbeat/${source.value}"
      content  = file("${path.module}/../backend/heartbeat/${source.value}")
    }
  }
}

locals {
  devices_arn  = aws_dynamodb_table.devices.arn
  events_arn   = aws_dynamodb_table.events.arn
  channels_arn = aws_ssm_parameter.channels.arn

  # 履歴を書き、デバイスの行を更新する。ingest / sweeper / api に共通
  write_state = [
    { actions = ["dynamodb:UpdateItem"], resources = [local.devices_arn] },
    { actions = ["dynamodb:PutItem"], resources = [local.events_arn] },
  ]

  functions = {
    ingest = {
      description = "heartbeat と接続の通知を受けて、デバイスの状態を更新する"
      timeout     = 15
      permissions = concat(local.write_state, [
        { actions = ["dynamodb:GetItem", "dynamodb:PutItem"], resources = [local.devices_arn] },
        { actions = ["sqs:SendMessage"], resources = [aws_sqs_queue.failed.arn] },
      ])
    }
    sweeper = {
      description = "届かなくなったデバイスを毎分探す"
      timeout     = 55
      permissions = concat(local.write_state, [
        { actions = ["dynamodb:Scan", "dynamodb:GetItem"], resources = [local.devices_arn] },
      ])
    }
    notifier = {
      description = "Slack と Webhook に知らせる"
      timeout     = 120
      permissions = [
        { actions = ["dynamodb:GetItem", "dynamodb:UpdateItem"], resources = [local.events_arn] },
        {
          actions   = ["dynamodb:DescribeStream", "dynamodb:GetRecords", "dynamodb:GetShardIterator", "dynamodb:ListStreams"]
          resources = [aws_dynamodb_table.events.stream_arn]
        },
        { actions = ["ssm:GetParameter"], resources = [local.channels_arn] },
        { actions = ["sqs:SendMessage"], resources = [aws_sqs_queue.failed.arn] },
      ]
    }
    digest = {
      description = "毎日のまとめを Slack に送る"
      timeout     = 60
      permissions = [
        { actions = ["dynamodb:Scan"], resources = [local.devices_arn] },
        { actions = ["dynamodb:Query"], resources = ["${local.events_arn}/index/feed"] },
        { actions = ["ssm:GetParameter"], resources = [local.channels_arn] },
      ]
    }
    api = {
      description = "ダッシュボードの API"
      timeout     = 20
      permissions = concat(local.write_state, [
        { actions = ["dynamodb:Scan", "dynamodb:GetItem"], resources = [local.devices_arn] },
        { actions = ["dynamodb:Query"], resources = [local.events_arn, "${local.events_arn}/index/feed"] },
        { actions = ["iot:Publish", "iot:RetainPublish"], resources = ["${local.iot_arn}:topic/heartbeat/*/config"] },
      ])
    }
  }

  environment = {
    DEVICES_TABLE        = aws_dynamodb_table.devices.name
    EVENTS_TABLE         = aws_dynamodb_table.events.name
    DEFAULT_INTERVAL_SEC = var.default_interval_sec
    DEFAULT_MISS_COUNT   = var.default_miss_count
    EVENT_RETENTION_DAYS = var.event_retention_days
    REMIND_AFTER_HOURS   = var.remind_after_hours
    CHANNELS_PARAMETER   = aws_ssm_parameter.channels.name
    DASHBOARD_URL        = local.dashboard_url
    IOT_ENDPOINT         = data.aws_iot_endpoint.data.endpoint_address
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each = local.functions

  name              = "/aws/lambda/${var.name}-${each.key}"
  retention_in_days = 30
}

resource "aws_iam_role" "lambda" {
  for_each = local.functions

  name = "${var.name}-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

data "aws_iam_policy_document" "lambda" {
  for_each = local.functions

  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda[each.key].arn}:*"]
  }

  dynamic "statement" {
    for_each = each.value.permissions

    content {
      actions   = statement.value.actions
      resources = statement.value.resources
    }
  }
}

resource "aws_iam_role_policy" "lambda" {
  for_each = local.functions

  name   = "access"
  role   = aws_iam_role.lambda[each.key].id
  policy = data.aws_iam_policy_document.lambda[each.key].json
}

resource "aws_lambda_function" "this" {
  for_each = local.functions

  function_name    = "${var.name}-${each.key}"
  description      = each.value.description
  role             = aws_iam_role.lambda[each.key].arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "heartbeat.${each.key}.handler"
  filename         = data.archive_file.backend.output_path
  source_code_hash = data.archive_file.backend.output_base64sha256
  memory_size      = 256
  timeout          = each.value.timeout

  environment {
    variables = local.environment
  }

  # 呼び出しのたびに出る開始・終了の行を省き、ログの料金を抑える。print の出力とエラーは残る
  logging_config {
    log_format            = "JSON"
    application_log_level = "INFO"
    system_log_level      = "WARN"
  }

  depends_on = [aws_iam_role_policy.lambda, aws_cloudwatch_log_group.lambda]
}

# ---- 処理しきれなかったイベントの置き場。1 件でも入ったらアラームで知らせる

resource "aws_sqs_queue" "failed" {
  name                      = "${var.name}-failed"
  message_retention_seconds = 14 * 86400
  sqs_managed_sse_enabled   = true
}

resource "aws_lambda_function_event_invoke_config" "ingest" {
  function_name                = aws_lambda_function.this["ingest"].function_name
  maximum_retry_attempts       = 2
  maximum_event_age_in_seconds = 3600

  destination_config {
    on_failure {
      destination = aws_sqs_queue.failed.arn
    }
  }
}

# ---- 通知。履歴に書かれたイベントのうち、知らせるものだけを notifier に渡す

resource "aws_lambda_event_source_mapping" "notifier" {
  event_source_arn                   = aws_dynamodb_table.events.stream_arn
  function_name                      = aws_lambda_function.this["notifier"].arn
  starting_position                  = "TRIM_HORIZON"
  batch_size                         = 100
  maximum_batching_window_in_seconds = 5
  maximum_retry_attempts             = 20
  maximum_record_age_in_seconds      = 3600

  filter_criteria {
    filter {
      pattern = jsonencode({
        eventName = ["INSERT"]
        dynamodb  = { NewImage = { notify = { S = ["1"] } } }
      })
    }
  }

  destination_config {
    on_failure {
      destination_arn = aws_sqs_queue.failed.arn
    }
  }
}

# Slack の URL などは暗号化して置き、実行時に読む
resource "aws_ssm_parameter" "channels" {
  name = "/${var.name}/channels"
  type = "SecureString"
  value = jsonencode({
    slack_url      = var.slack_webhook_url
    webhook_url    = var.webhook_url
    webhook_secret = var.webhook_secret
  })
}

check "notification_destination" {
  assert {
    condition     = nonsensitive(var.slack_webhook_url != "" || var.webhook_url != "")
    error_message = "通知先がありません。slack_webhook_url か webhook_url を設定するまで、異常はダッシュボードにだけ表示されます。"
  }
}
