# Blue Connect in AWS:
#
#   Poller (a Raspberry Pi) --POST--> Lambda function URL --> DynamoDB
#   Browser --> CloudFront --> S3 (static dashboard) ... then the browser calls the function URL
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

  lambda_environment = {
    TABLE_NAME         = aws_dynamodb_table.readings.name
    API_TOKEN          = random_password.api_token.result
    ALLOWED_CIDRS      = join(",", var.allowed_cidrs)
    ALLOW_ANY_ADDRESS  = var.allow_any_address ? "true" : ""
    POOL_NAME          = var.pool_name
    PH_MIN             = tostring(var.ph_min)
    PH_MAX             = tostring(var.ph_max)
    ORP_MIN            = tostring(var.orp_min)
    ORP_MAX            = tostring(var.orp_max)
    ALERT_REPEAT_HOURS = tostring(var.alert_repeat_hours)
    STALE_ALERT_HOURS  = tostring(var.stale_alert_hours)
    NTFY_URL           = var.ntfy_url
    NTFY_TOKEN         = var.ntfy_token
    WEATHER_LATITUDE   = var.weather_latitude == null ? "" : tostring(var.weather_latitude)
    WEATHER_LONGITUDE  = var.weather_longitude == null ? "" : tostring(var.weather_longitude)
    WEATHER_LOCATION   = var.weather_location
    UTC_OFFSET_HOURS   = tostring(var.utc_offset_hours)
  }

  dashboard_files = {
    "index.html"           = { file = "index.html", type = "text/html; charset=utf-8" }
    "static/dashboard.css" = { file = "dashboard.css", type = "text/css; charset=utf-8" }
    "static/dashboard.js"  = { file = "dashboard.js", type = "text/javascript; charset=utf-8" }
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

  reserved_concurrent_executions = var.api_reserved_concurrency

  environment {
    variables = local.lambda_environment
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]

  lifecycle {
    precondition {
      condition     = length(var.allowed_cidrs) > 0 || var.allow_any_address
      error_message = "allowed_cidrs is empty, which would refuse every request. List your addresses, or set allow_any_address = true to open the API to everyone on purpose."
    }
  }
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

# ---------------------------------------------------------------- the API
#
# A function URL has no network-level address filter, so the function itself
# refuses any caller outside var.allowed_cidrs (see blueconnect_cloud/api.py).

resource "aws_lambda_function_url" "api" {
  function_name      = aws_lambda_function.api.function_name
  authorization_type = "NONE"

  cors {
    allow_origins = concat(["https://${aws_cloudfront_distribution.dashboard.domain_name}"], var.extra_cors_origins)
    allow_methods = ["GET"] # the dashboard only reads; the poller is not a browser
    max_age       = 3600
  }
}

# A public function URL needs both of these statements on the function.
resource "aws_lambda_permission" "url" {
  statement_id           = "FunctionURLAllowPublicAccess"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.api.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "url_invoke" {
  statement_id             = "FunctionURLAllowInvokeAction"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.api.function_name
  principal                = "*"
  invoked_via_function_url = true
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
# Static files in a private bucket, served by CloudFront. The page holds no
# pool data; it fetches that from the API, which checks the caller's address.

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

data "aws_cloudfront_response_headers_policy" "security" {
  name = "Managed-SecurityHeadersPolicy"
}

resource "aws_cloudfront_distribution" "dashboard" {
  enabled             = true
  comment             = "${var.name} dashboard"
  default_root_object = "index.html"
  http_version        = "http2and3"
  is_ipv6_enabled     = true
  price_class         = "PriceClass_All"

  origin {
    origin_id                = "dashboard"
    domain_name              = aws_s3_bucket.dashboard.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.dashboard.id
  }

  default_cache_behavior {
    target_origin_id           = "dashboard"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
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

# Tells the page where the API is.
resource "aws_s3_object" "dashboard_config" {
  bucket        = aws_s3_bucket.dashboard.id
  key           = "static/config.js"
  content       = "window.BLUECONNECT_API_BASE = ${jsonencode(trimsuffix(aws_lambda_function_url.api.function_url, "/"))};\n"
  content_type  = "text/javascript; charset=utf-8"
  cache_control = "no-cache"
}
