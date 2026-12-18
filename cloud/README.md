# The cloud side

An API that stores the poller's readings, the dashboard, and the scheduled
notifications. Setup is in the [main README](../README.md); this page is for
working on it.

```
Poller --POST /api/readings--> Lambda function URL --> DynamoDB
Browser --> CloudFront --> S3 (the dashboard's static files)
        \-> Lambda function URL (the data)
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
| `POST /api/readings` | An allowed address and the token | Stores one reading. 201 when stored, 200 when it was already there. |
| `GET /api/readings?hours=24` | An allowed address | Readings for that period, oldest first. |
| `GET /api/summary` | An allowed address | The latest reading, the healthy bands and whether each value is inside them. |
| `GET /api/weather?hours=24` | An allowed address | Outside-air temperature from Open-Meteo. |
| `GET /healthz` | An allowed address | `{"ok": true}` |

A function URL has no network-level address filter, so the function checks the
caller's address itself, first thing, against `ALLOWED_CIDRS`. It uses the
address Lambda reports for the connection and ignores forwarding headers.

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
TARGET_API_TOKEN=... python3 scripts/migrate_readings.py \
  --from https://<old API> --to https://<new API>
```

It is safe to run twice: the target ignores readings it already holds. Old
readings do not trigger notifications.

## Remove everything

`terraform destroy` deletes all of it, including the stored readings.
