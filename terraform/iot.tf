data "aws_iot_endpoint" "data" {
  endpoint_type = "iot:Data-ATS"
}

# 全デバイスで共有するポリシー。証明書に結び付いた自分の名前でしか接続・送信できない
resource "aws_iot_policy" "device" {
  name = "${var.name}-device"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Action    = "iot:Connect"
        Resource  = "${local.iot_arn}:client/$${iot:Connection.Thing.ThingName}"
        Condition = { Bool = { "iot:Connection.Thing.IsAttached" = "true" } }
      },
      {
        Effect   = "Allow"
        Action   = "iot:Publish"
        Resource = "${local.iot_arn}:topic/heartbeat/$${iot:Connection.Thing.ThingName}"
      },
      {
        Effect   = "Allow"
        Action   = "iot:Subscribe"
        Resource = "${local.iot_arn}:topicfilter/heartbeat/$${iot:Connection.Thing.ThingName}/config"
      },
      {
        Effect   = "Allow"
        Action   = "iot:Receive"
        Resource = "${local.iot_arn}:topic/heartbeat/$${iot:Connection.Thing.ThingName}/config"
      },
    ]
  })
}

locals {
  # 時刻は AWS IoT が受け取ったときのものを使う。デバイスの時計には頼らない
  iot_rules = {
    heartbeat = "SELECT encode(*, 'base64') AS payload, topic(2) AS device_id, timestamp() AS received_at FROM 'heartbeat/+'"
    presence  = "SELECT *, timestamp() AS received_at FROM '$aws/events/presence/#'"
  }
}

resource "aws_iot_topic_rule" "ingest" {
  for_each = local.iot_rules

  name        = "${replace(var.name, "-", "_")}_${each.key}"
  enabled     = true
  sql         = each.value
  sql_version = "2016-03-23"

  lambda {
    function_arn = aws_lambda_function.this["ingest"].arn
  }
}

resource "aws_lambda_permission" "iot" {
  for_each = local.iot_rules

  statement_id   = "iot-${each.key}"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.this["ingest"].function_name
  principal      = "iot.amazonaws.com"
  source_arn     = aws_iot_topic_rule.ingest[each.key].arn
  source_account = local.account
}

# scripts/device.sh が使う値。Terraform を実行した場所に関係なく、AWS CLI だけで読めるようにする
resource "aws_ssm_parameter" "device_script" {
  name  = "/${var.name}/device-script"
  type  = "String"
  value = <<-EOT
    IOT_ENDPOINT=${data.aws_iot_endpoint.data.endpoint_address}
    IOT_POLICY=${aws_iot_policy.device.name}
    DEVICES_TABLE=${aws_dynamodb_table.devices.name}
    DEFAULT_INTERVAL_SEC=${var.default_interval_sec}
    DEFAULT_MISS_COUNT=${var.default_miss_count}
    DASHBOARD_URL=${local.dashboard_url}
  EOT
}
