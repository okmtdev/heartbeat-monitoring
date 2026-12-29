output "dashboard_url" {
  description = "ダッシュボードの URL"
  value       = local.dashboard_url
}

output "iot_endpoint" {
  description = "デバイスが接続する MQTT のエンドポイント（ポート 8883）"
  value       = data.aws_iot_endpoint.data.endpoint_address
}

output "device_script_env" {
  description = "scripts/device.sh が使う値"
  value       = <<-EOT
    REGION=${var.region}
    IOT_ENDPOINT=${data.aws_iot_endpoint.data.endpoint_address}
    IOT_POLICY=${aws_iot_policy.device.name}
    DEVICES_TABLE=${aws_dynamodb_table.devices.name}
    DEFAULT_INTERVAL_SEC=${var.default_interval_sec}
    DEFAULT_MISS_COUNT=${var.default_miss_count}
  EOT
}
