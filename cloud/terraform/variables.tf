variable "aws_region" {
  description = "Region for the table and the functions. Pick one near you."
  type        = string
  default     = "ap-southeast-2"
}

variable "aws_profile" {
  description = "AWS CLI profile to deploy with. Leave null to use the default credential chain."
  type        = string
  default     = null
}

variable "name" {
  description = "Prefix for every resource name. The deploy policy in ../deploy-policy.json assumes it starts with 'blueconnect'."
  type        = string
  default     = "blueconnect"
}

variable "allowed_cidrs" {
  description = "Addresses allowed to call the API, for example [\"203.0.113.7/32\"] for one home IP. Both the dashboard's requests and the poller's uploads are checked. An empty list is refused unless allow_any_address is true."
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.allowed_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Each entry must be a CIDR block such as 203.0.113.7/32."
  }
}

variable "allow_any_address" {
  description = "Set to true, with an empty allowed_cidrs, to let any address read the data. Storing readings still needs the token."
  type        = bool
  default     = false
}

variable "pool_name" {
  description = "Shown as the dashboard title and at the start of each notification."
  type        = string
  default     = "Pool"
}

variable "ph_min" {
  type    = number
  default = 7.2
}

variable "ph_max" {
  type    = number
  default = 7.8
}

variable "orp_min" {
  description = "Healthy ORP band, in millivolts."
  type        = number
  default     = 550
}

variable "orp_max" {
  type    = number
  default = 800
}

variable "ntfy_url" {
  description = "ntfy topic URL for push notifications: https://ntfy.sh/ followed by a topic name you make up. Use a long random name, because anyone who knows it can read and post. Empty turns notifications off."
  type        = string
  default     = ""

  validation {
    condition     = var.ntfy_url == "" || can(regex("^https://[^/ ]+/[A-Za-z0-9_-]{1,64}$", var.ntfy_url))
    error_message = "Use https://ntfy.sh/ followed by your own topic name (letters, digits, - and _), or leave it empty."
  }
}

variable "ntfy_token" {
  description = "Access token, for a protected ntfy topic."
  type        = string
  default     = ""
  sensitive   = true
}

variable "alert_repeat_hours" {
  description = "While pH or ORP stays out of range, remind this often."
  type        = number
  default     = 6
}

variable "stale_alert_hours" {
  description = "Notify when no reading has arrived for this long."
  type        = number
  default     = 3
}

variable "heartbeat_check_minutes" {
  description = "How often to check for missing readings. The 'no readings' notification arrives up to this long after stale_alert_hours has passed."
  type        = number
  default     = 30
}

variable "daily_summary_time" {
  description = "Local time of the daily summary notification, HH:MM."
  type        = string
  default     = "06:35"

  validation {
    condition     = can(regex("^([01][0-9]|2[0-3]):[0-5][0-9]$", var.daily_summary_time))
    error_message = "Use 24-hour HH:MM, for example 06:35."
  }
}

variable "utc_offset_hours" {
  description = "Local time zone as an offset from UTC, for example 10 for Sydney. It places the daily summary and sets the times written in notifications. It is a fixed offset: change it by hand if your zone has daylight saving."
  type        = number
  default     = 0
}

variable "weather_latitude" {
  description = "Latitude for the outside-air temperature overlay. Leave null for no overlay."
  type        = number
  default     = null
}

variable "weather_longitude" {
  type    = number
  default = null
}

variable "weather_location" {
  description = "Name shown in the chart legend, for example a suburb."
  type        = string
  default     = ""
}

variable "extra_cors_origins" {
  description = "Other origins allowed to call the API from a browser, for example http://localhost:8010 while developing."
  type        = list(string)
  default     = []
}

variable "api_reserved_concurrency" {
  description = "Cap on how many copies of the API function may run at once, for example 5. The function URL is reachable by anyone, and each refused request is still a (very small) billed invocation, so a cap puts a ceiling on what a flood of requests can cost. The price is that a flood can then crowd out the poller's uploads until it stops. Null leaves it uncapped. AWS only allows a cap when the account's concurrency limit leaves at least 100 unreserved, which a brand-new account may not have."
  type        = number
  default     = null
}

variable "log_retention_days" {
  type    = number
  default = 30
}
