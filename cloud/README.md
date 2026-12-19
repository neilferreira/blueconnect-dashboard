# The cloud side

An API that stores the poller's readings, the dashboard, and the scheduled
notifications. Setup is in the [main README](../README.md); this page is for
working on it.

```
Poller --POST /api/readings, with the API token--.
                                                 v
Browser --> CloudFront --+-- /api/* --> API Gateway --> API Lambda --> DynamoDB
                         |              (checks the sign-in on reads)
                         '-- the rest --> S3 (the dashboard's static files)
Browser <--> Cognito   (sign-in pages: password plus authenticator code)
EventBridge --> jobs Lambda --> ntfy   (missing readings, daily summary)
```

| Part | What it is |
|---|---|
| `lambda/blueconnect_cloud/` | The API and the scheduled jobs. Python standard library plus boto3, which Lambda provides, so there is no build step. |
| `terraform/` | Everything in AWS. |
| `deploy-policy.json` | Permissions for an IAM user that only deploys this project. |
| `tests/` | Tests against an in-memory DynamoDB. |
| `dev_server.py` | The same API and dashboard on your own computer, with no AWS account. |
| `../dashboard/` | The dashboard's files. |

## The API

| Request | Needs | Answer |
|---|---|---|
| `POST /api/readings` | The API token | Stores one reading. 201 when stored, 200 when it was already there. |
| `GET /api/readings?hours=24` | A signed-in user | Readings for that period, oldest first. |
| `GET /api/summary` | A signed-in user | The latest reading, the healthy bands, whether each value is inside them, and the dosage guides if a pool volume is set. |
| `GET /api/weather?hours=24` | A signed-in user | Outside-air temperature from Open-Meteo. |

Both kinds of proof travel in the `Authorization: Bearer ...` header.

- **Reads** carry a Cognito access token. API Gateway's JWT authorizer checks its signature, issuer, expiry and client before the function runs, and answers 401 itself when the check fails. The function then confirms the check happened (`_require_reader` in `api.py`), so a route added without the authorizer, or a call that reaches the function some other way, reads nothing.
- **Uploads** carry the API token, which the function compares in constant time. That route has no authorizer.

CloudFront passes `/api/*` to API Gateway uncached, so the dashboard and the
API share one address and the browser needs no cross-site permissions (CORS).

## Sign-in

`dashboard/auth.js` runs the OAuth 2.0 authorization code flow with PKCE
against Cognito's hosted sign-in pages. The app client has no secret, accepts
only the code flow, and sends people back only to the dashboard's own
addresses. Access tokens last an hour. Refresh tokens last
`stay_signed_in_days`, are replaced each time they are used, and are revoked
on sign-out.

The user pool has self-service sign-up switched off, requires an
authenticator-app code at every sign-in, and has no text-message
configuration at all. Accounts come from `user_emails`.

## Storage

One DynamoDB table, billed per request:

| `pk` | `sk` | Item |
|---|---|---|
| `READING#<device>` | time of the reading | One reading |
| `DEVICE` | `<device>` | When the device last reported, and how many readings it has |
| `STATE#<device>` | `ph`, `orp_mv` or `heartbeat` | What has already been notified |

Times are UTC strings (`2026-01-15T03:30:12Z`), so they sort in time order. A
reading every half hour is about 17,500 small items a year.

## Develop

From the repository root:

```
uv run --with pytest --with boto3 --with "moto[dynamodb]" pytest cloud/tests
uv run --with boto3 --with "moto[dynamodb]" cloud/dev_server.py --demo     # http://127.0.0.1:8010
```

The dev server takes its settings from the same environment variables as the
Lambda functions (see `lambda/blueconnect_cloud/config.py`), for example
`WEATHER_LATITUDE=-33.87 WEATHER_LONGITUDE=151.21 WEATHER_LOCATION=Sydney`.
It has no sign-in: it stands in for API Gateway and marks every reader as
signed in, and it answers only requests addressed to localhost. It serves the
dashboard with the same content security policy as the deployment.

## Deploy a change

```
cd cloud/terraform
terraform apply
```

Terraform zips `lambda/` and uploads the dashboard's files itself. The
dashboard is served with `Cache-Control: no-cache`, so a change shows on the
next page load.

## Copy readings from one deployment to another

```
SOURCE_ACCESS_TOKEN=... TARGET_API_TOKEN=... python3 scripts/migrate_readings.py \
  --from https://<old dashboard address> --to https://<new dashboard address>
```

Reading from a deployment takes a signed-in user's access token
(`SOURCE_ACCESS_TOKEN`); the dev server needs none. It is safe to run twice:
the target ignores readings it already holds. Old readings do not trigger
notifications.

## Remove everything

`terraform destroy` deletes all of it, including the stored readings and the
accounts. The user pool is protected against deletion, so switch that off
first: change `deletion_protection` to `"INACTIVE"` in `terraform/main.tf`,
run `terraform apply`, then `terraform destroy`.
