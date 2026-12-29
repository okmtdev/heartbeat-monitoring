# デバイスの現在の状態。1 台につき 1 行
resource "aws_dynamodb_table" "devices" {
  name         = "${var.name}-devices"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "device_id"

  attribute {
    name = "device_id"
    type = "S"
  }
}

# 停止・復旧などの履歴。ストリームが通知の起点になる
resource "aws_dynamodb_table" "events" {
  name             = "${var.name}-events"
  billing_mode     = "PAY_PER_REQUEST"
  hash_key         = "device_id"
  range_key        = "event_id"
  stream_enabled   = true
  stream_view_type = "NEW_IMAGE"

  attribute {
    name = "device_id"
    type = "S"
  }

  attribute {
    name = "event_id"
    type = "S"
  }

  attribute {
    name = "feed"
    type = "S"
  }

  # 全デバイスの履歴を新しい順に読むための索引
  global_secondary_index {
    name            = "feed"
    projection_type = "ALL"

    key_schema {
      attribute_name = "feed"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "event_id"
      key_type       = "RANGE"
    }
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}
