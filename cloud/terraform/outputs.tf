output "dashboard_url" {
  description = "Open this in a browser and sign in."
  value       = local.site_url
}

output "api_url" {
  description = "The poller's API_URL. It is the dashboard's address: readings go to /api/readings on it."
  value       = local.site_url
}

output "api_token" {
  description = "The poller's API_TOKEN. Read it with: terraform output -raw api_token"
  value       = random_password.api_token.result
  sensitive   = true
}

output "user_pool_id" {
  description = "The Cognito user pool, for the aws cognito-idp commands in the README (resend an invitation, reset a lost authenticator)."
  value       = aws_cognito_user_pool.users.id
}

output "dashboard_domain_status" {
  description = "Where a name of your own has got to."
  value = (!local.custom_domain ? "not set: the dashboard is on its cloudfront.net address" :
    local.domain_live ? "live" :
  "waiting for DNS: create the records in dns_records, then run terraform apply again once the certificate has been issued")
}

output "dns_records" {
  description = "With dashboard_domain set, the two records to create at your DNS provider."
  value = !local.custom_domain ? [] : concat(
    [for option in aws_acm_certificate.dashboard[0].domain_validation_options : {
      purpose = "proves the name is yours, so the certificate can be issued"
      type    = option.resource_record_type
      name    = trimsuffix(option.resource_record_name, ".")
      value   = trimsuffix(option.resource_record_value, ".")
    }],
    [{
      purpose = "points the name at the dashboard"
      type    = "CNAME"
      name    = var.dashboard_domain
      value   = aws_cloudfront_distribution.dashboard.domain_name
    }],
  )
}

output "table_name" {
  value = aws_dynamodb_table.readings.name
}

output "daily_summary_schedule_utc" {
  description = "The daily summary's schedule as EventBridge runs it, in UTC."
  value       = local.summary_cron
}
