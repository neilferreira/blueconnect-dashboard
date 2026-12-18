output "dashboard_url" {
  description = "Open this in a browser. It is public, but shows data only to an allowed address."
  value       = "https://${aws_cloudfront_distribution.dashboard.domain_name}"
}

output "api_url" {
  description = "The poller's API_URL."
  value       = trimsuffix(aws_lambda_function_url.api.function_url, "/")
}

output "api_token" {
  description = "The poller's API_TOKEN. Read it with: terraform output -raw api_token"
  value       = random_password.api_token.result
  sensitive   = true
}

output "table_name" {
  value = aws_dynamodb_table.readings.name
}

output "daily_summary_schedule_utc" {
  description = "The daily summary's schedule as EventBridge runs it, in UTC."
  value       = local.summary_cron
}
