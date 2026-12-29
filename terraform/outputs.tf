output "dashboard_url" {
  description = "ダッシュボードの URL"
  value       = local.dashboard_url
}

output "iot_endpoint" {
  description = "デバイスが接続する MQTT のエンドポイント（ポート 8883）"
  value       = data.aws_iot_endpoint.data.endpoint_address
}
