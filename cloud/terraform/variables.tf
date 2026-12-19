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

variable "user_emails" {
  description = "People who may sign in and see the data, by e-mail address. Adding an address creates an account and e-mails that person an invitation with a temporary password; removing it deletes the account. Nobody can sign themselves up."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for email in var.user_emails : can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", email))])
    error_message = "Each entry must be an e-mail address."
  }
}

variable "invite_valid_days" {
  description = "How long the temporary password in an invitation works."
  type        = number
  default     = 7
}

variable "stay_signed_in_days" {
  description = "How long a browser stays signed in before it asks for the password and authenticator code again. Counted from the sign-in: using the dashboard does not extend it."
  type        = number
  default     = 30
}

variable "dashboard_domain" {
  description = "A name of your own for the dashboard, for example pool.example.com. Leave empty to use the cloudfront.net address. Setting it takes two applies: the first prints the DNS records to create (terraform output dns_records), and one run after they are in place switches the name on."
  type        = string
  default     = ""

  validation {
    condition     = var.dashboard_domain == "" || can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.dashboard_domain))
    error_message = "Use a bare host name in lower case, such as pool.example.com."
  }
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

variable "pool_volume_litres" {
  description = "How much water the pool holds, in litres. Setting it puts a \"Calculate dosage\" button on the pH and ORP tiles. Leave unset for no dosage guides."
  type        = number
  default     = null

  validation {
    condition     = var.pool_volume_litres == null || try(var.pool_volume_litres > 0, false)
    error_message = "pool_volume_litres must be more than 0."
  }
}

variable "ph_target" {
  description = "The pH the acid guide brings the water down to."
  type        = number
  default     = 7.4

  validation {
    condition     = var.ph_target >= 6.8 && var.ph_target <= 8.2
    error_message = "ph_target must be between 6.8 and 8.2."
  }
}

variable "acid_ml_per_tenth_ph" {
  description = "Millilitres of hydrochloric acid that lower this pool's pH by 0.1, if you know it from experience. Unset, it is estimated from the volume: about 33 ml for every 10,000 L, which suits acid of about 32% and a total alkalinity near 100 ppm."
  type        = number
  default     = null

  validation {
    condition     = var.acid_ml_per_tenth_ph == null || try(var.acid_ml_per_tenth_ph > 0, false)
    error_message = "acid_ml_per_tenth_ph must be more than 0."
  }
}

variable "chlorine_percent" {
  description = "Strength of your liquid chlorine as weight in volume: grams of available chlorine per litre, divided by 10. A label that says 125 g/L is 12.5."
  type        = number
  default     = 12.5

  validation {
    condition     = var.chlorine_percent > 0 && var.chlorine_percent <= 20
    error_message = "chlorine_percent must be more than 0 and at most 20."
  }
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

variable "api_rate_limit" {
  description = "Requests per second that each of the API's two routes (reading, and storing a reading) accepts before answering 429. The API's address is reachable by anyone, so this is the ceiling on what a flood of unwanted requests can cost."
  type        = number
  default     = 5
}

variable "api_burst_limit" {
  description = "How many requests each route accepts at once. One dashboard load is three."
  type        = number
  default     = 10
}

variable "log_retention_days" {
  type    = number
  default = 30
}
