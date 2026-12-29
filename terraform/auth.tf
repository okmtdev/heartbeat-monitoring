# S3 と Cognito の名前は世界で一意でなければならないため、短い乱数を付ける
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  auth_prefix = "${var.name}-${random_id.suffix.hex}"
  auth_domain = "https://${local.auth_prefix}.auth.${var.region}.amazoncognito.com"
}

resource "aws_cognito_user_pool" "users" {
  name                     = "${var.name}-users"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  mfa_configuration        = var.require_mfa ? "ON" : "OFF"

  # 自分で登録することはできない。dashboard_users に書かれた人だけが使える
  admin_create_user_config {
    allow_admin_create_user_only = true

    invite_message_template {
      email_subject = "デバイス監視のダッシュボードにログインできます"
      email_message = "ダッシュボード: ${local.dashboard_url}<br>ユーザー名: {username}<br>仮パスワード: {####}<br><br>最初のログインで新しいパスワードを決めてください。仮パスワードは7日間使えます。"
      sms_message   = "{username} {####}"
    }
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_numbers                  = true
    require_symbols                  = false
    require_uppercase                = false
    temporary_password_validity_days = 7
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  dynamic "software_token_mfa_configuration" {
    for_each = var.require_mfa ? [1] : []

    content {
      enabled = true
    }
  }
}

resource "aws_cognito_user_pool_domain" "login" {
  domain       = local.auth_prefix
  user_pool_id = aws_cognito_user_pool.users.id
}

resource "aws_cognito_user_pool_client" "dashboard" {
  name                                 = "dashboard"
  user_pool_id                         = aws_cognito_user_pool.users.id
  generate_secret                      = false
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = ["${local.dashboard_url}/"]
  logout_urls                          = ["${local.dashboard_url}/"]
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors        = "ENABLED"
  access_token_validity                = 60
  id_token_validity                    = 60
  refresh_token_validity               = 30

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }
}

resource "aws_cognito_user" "dashboard" {
  for_each = var.dashboard_users

  user_pool_id             = aws_cognito_user_pool.users.id
  username                 = each.value
  desired_delivery_mediums = ["EMAIL"]

  attributes = {
    email          = each.value
    email_verified = true
  }
}
