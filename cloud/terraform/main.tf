# Blue Connect in AWS:
#
#   Poller (a Raspberry Pi) --POST /api/readings, with the API token--.
#                                                                      v
#   Browser --> CloudFront --+-- /api/* --> API Gateway --> API Lambda --> DynamoDB
#                            |              (checks the sign-in on reads)
#                            '-- the rest --> S3 (static dashboard)
#   Browser <--> Cognito (sign-in pages: password plus authenticator code)
#   EventBridge --> jobs Lambda (missing-readings check, daily summary) --> ntfy
#
# Nothing here has a fixed monthly charge; at one reading every half hour the
# usage sits inside the free allowances or costs a few cents.

locals {
  lambda_source = "${path.module}/../lambda"
  dashboard_dir = "${path.module}/../../dashboard"

  # EventBridge cron runs in UTC, so move the local summary time by the offset.
  summary_clock      = split(":", var.daily_summary_time)
  summary_minute_utc = (tonumber(local.summary_clock[0]) * 60 + tonumber(local.summary_clock[1]) - var.utc_offset_hours * 60 + 2880) % 1440
  summary_cron       = "cron(${floor(local.summary_minute_utc % 60)} ${floor(local.summary_minute_utc / 60)} * * ? *)"

  schedules = {
    heartbeat     = var.heartbeat_check_minutes == 1 ? "rate(1 minute)" : "rate(${var.heartbeat_check_minutes} minutes)"
    daily_summary = local.summary_cron
  }

  # The sign-in pages live on a name that Cognito hosts. It is worked out here, not read from
  # the domain resource, so that the dashboard's content security policy can name it.
  auth_prefix = "${var.name}-${random_id.auth.hex}"
  auth_domain = "https://${local.auth_prefix}.auth.${var.aws_region}.amazoncognito.com"

  # A name of your own goes live once its certificate has been issued, which takes the DNS
  # records in the dns_records output. Until then the dashboard answers on its cloudfront.net name.
  custom_domain  = var.dashboard_domain != ""
  domain_live    = local.custom_domain && try(aws_acm_certificate.dashboard[0].status, "") == "ISSUED"
  cloudfront_url = "https://${aws_cloudfront_distribution.dashboard.domain_name}"
  site_url       = local.domain_live ? "https://${var.dashboard_domain}" : local.cloudfront_url
  site_origins   = concat([local.cloudfront_url], local.custom_domain ? ["https://${var.dashboard_domain}"] : [])

  # Scripts and styles only from the dashboard itself, and requests only to it and to the sign-in.
  content_security_policy = join("; ", [
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "connect-src 'self' ${local.auth_domain}",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
  ])

  lambda_environment = {
    TABLE_NAME           = aws_dynamodb_table.readings.name
    API_TOKEN            = random_password.api_token.result
    COGNITO_CLIENT_ID    = aws_cognito_user_pool_client.dashboard.id
    POOL_NAME            = var.pool_name
    PH_MIN               = tostring(var.ph_min)
    PH_MAX               = tostring(var.ph_max)
    ORP_MIN              = tostring(var.orp_min)
    ORP_MAX              = tostring(var.orp_max)
    ALERT_REPEAT_HOURS   = tostring(var.alert_repeat_hours)
    STALE_ALERT_HOURS    = tostring(var.stale_alert_hours)
    NTFY_URL             = var.ntfy_url
    NTFY_TOKEN           = var.ntfy_token
    WEATHER_LATITUDE     = var.weather_latitude == null ? "" : tostring(var.weather_latitude)
    WEATHER_LONGITUDE    = var.weather_longitude == null ? "" : tostring(var.weather_longitude)
    WEATHER_LOCATION     = var.weather_location
    UTC_OFFSET_HOURS     = tostring(var.utc_offset_hours)
    POOL_VOLUME_LITRES   = var.pool_volume_litres == null ? "" : tostring(var.pool_volume_litres)
    PH_TARGET            = tostring(var.ph_target)
    ACID_ML_PER_TENTH_PH = var.acid_ml_per_tenth_ph == null ? "" : tostring(var.acid_ml_per_tenth_ph)
    CHLORINE_PERCENT     = tostring(var.chlorine_percent)
  }

  dashboard_files = {
    "index.html"           = { file = "index.html", type = "text/html; charset=utf-8" }
    "static/dashboard.css" = { file = "dashboard.css", type = "text/css; charset=utf-8" }
    "static/dashboard.js"  = { file = "dashboard.js", type = "text/javascript; charset=utf-8" }
    "static/auth.js"       = { file = "auth.js", type = "text/javascript; charset=utf-8" }
  }
}

# ---------------------------------------------------------------- storage

resource "aws_dynamodb_table" "readings" {
  name         = var.name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
}

# The poller sends this as a bearer token with every reading.
resource "random_password" "api_token" {
  length  = 48
  special = false
}

# -------------------------------------------------------------- functions

data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = local.lambda_source
  output_path = "${path.module}/build/lambda.zip"
  excludes    = ["**/__pycache__/**", "**/*.pyc"]
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "lambda" {
  statement {
    sid       = "ReadingsTable"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.readings.arn]
  }

  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [for group in aws_cloudwatch_log_group.lambda : "${group.arn}:*"]
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.name}-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy" "lambda" {
  name   = "table-and-logs"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = toset(["api", "jobs"])
  name              = "/aws/lambda/${var.name}-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "api" {
  function_name    = "${var.name}-api"
  description      = "Blue Connect API: stores readings and serves them to the dashboard"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "blueconnect_cloud.api.handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  memory_size      = 256
  timeout          = 20

  environment {
    variables = local.lambda_environment
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

resource "aws_lambda_function" "jobs" {
  function_name    = "${var.name}-jobs"
  description      = "Blue Connect scheduled jobs: missing-readings check and daily summary"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "blueconnect_cloud.jobs.handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  memory_size      = 256
  timeout          = 30

  environment {
    variables = local.lambda_environment
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

# ---------------------------------------------------------------- sign-in
#
# People who may see the data are users in this pool. Nobody can sign themselves up: accounts
# are created from var.user_emails, and each one gets an e-mailed invitation. Signing in takes
# a password and a code from an authenticator app, every time; there is no text-message option.

resource "random_id" "auth" {
  byte_length = 4
}

resource "aws_cognito_user_pool" "users" {
  name                = var.name
  user_pool_tier      = "ESSENTIALS"
  deletion_protection = "ACTIVE"

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  username_configuration {
    case_sensitive = false
  }

  mfa_configuration = "ON"

  software_token_mfa_configuration {
    enabled = true
  }

  admin_create_user_config {
    allow_admin_create_user_only = true

    invite_message_template {
      email_subject = "${var.pool_name} dashboard: your sign-in"
      email_message = join("", [
        "<p>You have been given access to the ${var.pool_name} dashboard.</p>",
        "<p>Open <a href=\"${local.site_url}\">${local.site_url}</a> and choose Sign in.</p>",
        "<p>Email: {username}<br>Temporary password: {####}</p>",
        "<p>You will be asked to choose your own password, and then to set up an authenticator app ",
        "(for example Google Authenticator, Microsoft Authenticator or 1Password). ",
        "It gives you the 6-digit code that is needed at every sign-in. ",
        "If you are doing this on the phone that has the authenticator app, you cannot scan the QR code with it: ",
        "choose Show secret key and paste the key into the app instead.</p>",
        "<p>The temporary password works for ${var.invite_valid_days} days.</p>",
      ])
      # Cognito insists on a text-message version. It is never sent: the pool has no way to send texts.
      sms_message = "Your username is {username} and your temporary password is {####}"
    }
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = false
    temporary_password_validity_days = var.invite_valid_days
  }

  # A forgotten password is reset by a code sent to the account's e-mail address. That alone
  # does not open the account: signing in still takes the authenticator code.
  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  user_attribute_update_settings {
    attributes_require_verification_before_update = ["email"]
  }
}

# The dashboard is a web page, so it can keep no secret. It signs in with the authorization
# code flow and PKCE, and is only ever sent back to its own address.
resource "aws_cognito_user_pool_client" "dashboard" {
  name         = "dashboard"
  user_pool_id = aws_cognito_user_pool.users.id

  generate_secret                      = false
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = [for origin in local.site_origins : "${origin}/"]
  logout_urls                          = [for origin in local.site_origins : "${origin}/"]
  explicit_auth_flows                  = ["ALLOW_USER_SRP_AUTH"]

  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true
  auth_session_validity         = 15 # minutes to finish signing in, which the first time includes setting up the authenticator

  access_token_validity  = 60
  id_token_validity      = 60
  refresh_token_validity = var.stay_signed_in_days

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }

  # Each refresh token works once and is replaced, so a copied one stops working.
  refresh_token_rotation {
    feature                    = "ENABLED"
    retry_grace_period_seconds = 30
  }
}

resource "aws_cognito_user_pool_domain" "users" {
  domain                = local.auth_prefix
  user_pool_id          = aws_cognito_user_pool.users.id
  managed_login_version = 2
}

resource "aws_cognito_managed_login_branding" "dashboard" {
  user_pool_id                = aws_cognito_user_pool.users.id
  client_id                   = aws_cognito_user_pool_client.dashboard.id
  use_cognito_provided_values = true
}

# Creating a user sends the invitation. Removing an address from the list deletes the account.
resource "aws_cognito_user" "reader" {
  for_each     = toset([for email in var.user_emails : lower(email)])
  user_pool_id = aws_cognito_user_pool.users.id
  username     = each.key

  attributes = {
    email          = each.key
    email_verified = "true"
  }

  desired_delivery_mediums = ["EMAIL"]

  # The invitation links to the sign-in, so that has to exist first.
  depends_on = [aws_cognito_user_pool_domain.users, aws_cognito_managed_login_branding.dashboard]
}

# ---------------------------------------------------------------- the API
#
# Two routes. Reading goes through an authorizer: API Gateway checks the signed-in user's token
# and turns the request away, without running the function, if it is missing, expired, forged or
# issued to anything but the dashboard. Storing a reading has no authorizer, because the poller
# is not a person; the function checks its API token instead (see blueconnect_cloud/api.py).

resource "aws_apigatewayv2_api" "api" {
  name          = var.name
  description   = "Blue Connect API"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_authorizer" "users" {
  api_id           = aws_apigatewayv2_api.api.id
  name             = "signed-in-user"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]

  jwt_configuration {
    issuer   = "https://${aws_cognito_user_pool.users.endpoint}"
    audience = [aws_cognito_user_pool_client.dashboard.id]
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "read" {
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = "GET /api/{proxy+}"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.users.id
}

resource "aws_apigatewayv2_route" "store" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "POST /api/readings"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

# The limits apply to each route. They put a ceiling on what a flood of unwanted requests can
# cost, and on how fast anyone can guess at the API token.
resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = var.api_rate_limit
    throttling_burst_limit = var.api_burst_limit
  }
}

resource "aws_lambda_permission" "api_gateway" {
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*"
}

# -------------------------------------------------------------- schedules

resource "aws_cloudwatch_event_rule" "job" {
  for_each            = local.schedules
  name                = "${var.name}-${replace(each.key, "_", "-")}"
  description         = "Blue Connect ${replace(each.key, "_", " ")}"
  schedule_expression = each.value
}

resource "aws_cloudwatch_event_target" "job" {
  for_each = local.schedules
  rule     = aws_cloudwatch_event_rule.job[each.key].name
  arn      = aws_lambda_function.jobs.arn
  input    = jsonencode({ job = each.key })
}

resource "aws_lambda_permission" "job" {
  for_each      = local.schedules
  statement_id  = "AllowSchedule-${replace(each.key, "_", "-")}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.jobs.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.job[each.key].arn
}

# -------------------------------------------------------------- dashboard
#
# Static files in a private bucket, served by CloudFront. The page holds no pool data and is
# the same for everyone; it fetches the data from /api/, which the same distribution passes
# to API Gateway. One address for both means the browser needs no cross-site permissions.

resource "aws_s3_bucket" "dashboard" {
  bucket_prefix = "${var.name}-dashboard-"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "dashboard" {
  bucket                  = aws_s3_bucket.dashboard.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_cloudfront_origin_access_control" "dashboard" {
  name                              = "${var.name}-dashboard"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

# Passes the request on as it arrived, including the Authorization header, but with the
# API's own host name, which API Gateway needs.
data "aws_cloudfront_origin_request_policy" "api" {
  name = "Managed-AllViewerExceptHostHeader"
}

resource "aws_cloudfront_response_headers_policy" "dashboard" {
  name = "${var.name}-security"

  security_headers_config {
    content_security_policy {
      content_security_policy = local.content_security_policy
      override                = true
    }

    content_type_options {
      override = true
    }

    frame_options {
      frame_option = "DENY"
      override     = true
    }

    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }

    strict_transport_security {
      access_control_max_age_sec = 31536000
      override                   = true
    }
  }
}

# A certificate for your own name. CloudFront only takes certificates from us-east-1.
resource "aws_acm_certificate" "dashboard" {
  count             = local.custom_domain ? 1 : 0
  region            = "us-east-1"
  domain_name       = var.dashboard_domain
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_cloudfront_distribution" "dashboard" {
  enabled             = true
  comment             = "${var.name} dashboard"
  default_root_object = "index.html"
  http_version        = "http2and3"
  is_ipv6_enabled     = true
  price_class         = "PriceClass_All"
  aliases             = local.domain_live ? [var.dashboard_domain] : []

  origin {
    origin_id                = "dashboard"
    domain_name              = aws_s3_bucket.dashboard.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.dashboard.id
  }

  origin {
    origin_id   = "api"
    domain_name = replace(aws_apigatewayv2_api.api.api_endpoint, "https://", "")

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }

  # Never cached: every answer depends on who is asking and on the newest reading.
  ordered_cache_behavior {
    path_pattern               = "/api/*"
    target_origin_id           = "api"
    viewer_protocol_policy     = "https-only"
    allowed_methods            = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.api.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.dashboard.id
  }

  # CloudFront would otherwise repeat an error for ten seconds to everyone asking for that path.
  dynamic "custom_error_response" {
    for_each = [400, 403, 404, 405, 414, 416, 500, 501, 502, 503, 504]

    content {
      error_code            = custom_error_response.value
      error_caching_min_ttl = 0
    }
  }

  default_cache_behavior {
    target_origin_id           = "dashboard"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.dashboard.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = local.domain_live ? null : true
    acm_certificate_arn            = local.domain_live ? aws_acm_certificate.dashboard[0].arn : null
    ssl_support_method             = local.domain_live ? "sni-only" : null
    minimum_protocol_version       = local.domain_live ? "TLSv1.2_2021" : "TLSv1"
  }
}

data "aws_iam_policy_document" "dashboard_bucket" {
  statement {
    sid       = "CloudFrontRead"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.dashboard.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.dashboard.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "dashboard" {
  bucket     = aws_s3_bucket.dashboard.id
  policy     = data.aws_iam_policy_document.dashboard_bucket.json
  depends_on = [aws_s3_bucket_public_access_block.dashboard]
}

# "no-cache" makes CloudFront and browsers revalidate, so a redeploy shows up at once.
resource "aws_s3_object" "dashboard" {
  for_each      = local.dashboard_files
  bucket        = aws_s3_bucket.dashboard.id
  key           = each.key
  source        = "${local.dashboard_dir}/${each.value.file}"
  source_hash   = filemd5("${local.dashboard_dir}/${each.value.file}")
  content_type  = each.value.type
  cache_control = "no-cache"
}

# Tells the page how to sign in. The API is on the address the page came from.
resource "aws_s3_object" "dashboard_config" {
  bucket = aws_s3_bucket.dashboard.id
  key    = "static/config.js"
  content = join("\n", [
    "window.BLUECONNECT_API_BASE = \"\";",
    "window.BLUECONNECT_AUTH = ${jsonencode({ domain = local.auth_domain, clientId = aws_cognito_user_pool_client.dashboard.id })};",
    "",
  ])
  content_type  = "text/javascript; charset=utf-8"
  cache_control = "no-cache"
}
