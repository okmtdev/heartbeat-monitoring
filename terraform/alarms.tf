# 監視の仕組み自体の監視。alarm_email を設定したときだけ作る。
# 通知の仕組みが壊れていても届くよう、Slack ではなく CloudWatch からメールで知らせる。

locals {
  watched = var.alarm_email == "" ? {} : local.functions
}

resource "aws_sns_topic" "alarms" {
  count = var.alarm_email == "" ? 0 : 1
  name  = "${var.name}-alarms"
}

resource "aws_sns_topic_subscription" "alarms" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alarms[0].arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_cloudwatch_metric_alarm" "sweeper_stopped" {
  count = var.alarm_email == "" ? 0 : 1

  alarm_name          = "${var.name}-monitoring-stopped"
  alarm_description   = "デバイスの確認が 10 分間動いていません。この間、停止しても気づけません。"
  namespace           = "AWS/Lambda"
  metric_name         = "Invocations"
  dimensions          = { FunctionName = aws_lambda_function.this["sweeper"].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 2
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alarms[0].arn]
  ok_actions          = [aws_sns_topic.alarms[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  for_each = local.watched

  alarm_name          = "${var.name}-${each.key}-errors"
  alarm_description   = "${each.value.description}処理が失敗しました。ログは /aws/lambda/${var.name}-${each.key} にあります。"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.this[each.key].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = each.key == "sweeper" ? 3 : 1 # 毎分動くため、1 回の失敗は次の回で補える
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms[0].arn]
  ok_actions          = [aws_sns_topic.alarms[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "failed_events" {
  count = var.alarm_email == "" ? 0 : 1

  alarm_name          = "${var.name}-failed-events"
  alarm_description   = "再試行しても処理できなかったイベントがあります。SQS の ${var.name}-failed を確認してください。"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.failed.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms[0].arn]
}
