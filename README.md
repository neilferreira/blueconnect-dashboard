# Blue Connect dashboard

Read a Blue Connect pool sensor over Bluetooth, keep the history in your own
AWS account, and watch pH, ORP, water temperature and battery on a dashboard
made for a phone, from anywhere, behind a sign-in. Optional push notifications
tell you when the water leaves its healthy range or the sensor goes quiet.

It talks to the sensor directly: no vendor app, bridge or subscription.

<p>
  <img src="docs/dashboard-light.png" width="300" alt="The dashboard on a phone, light mode: four tiles for pH, ORP, water temperature and battery, then a chart for each over seven days">
  <img src="docs/dashboard-dark.png" width="300" alt="The same dashboard in dark mode">
</p>

*Invented sample data, produced by `cloud/dev_server.py --demo`.*

This is an unofficial hobby project. It is not affiliated with or endorsed by
Zodiac, Blueriiot or Fluidra, and the Bluetooth protocol it uses comes from
community reverse engineering. Do not rely on it for water-safety decisions.

## Features

**Poller** (runs near the pool)
- Asks the sensor for a fresh reading every 30 minutes, on the hour and half hour.
- Python standard library only, Python 3.7 or newer, so it runs on an old Raspberry Pi as it is.
- Keeps each reading on disk until the API has accepted it. An internet outage delays readings; it does not lose them. A reading the API rejects as invalid is set aside in `spool/rejected/` and not sent again.
- Keeps trying when a reading fails: five attempts, then another round every 2 minutes until one works, because a floating sensor drifts in and out of range.
- Raises Linux's Bluetooth link timeout to the 10 seconds the sensor asks for, which matters at the edge of range.
- `scan` finds your sensor's address, `read` takes one reading, `run --simulate` invents readings.
- Runs under systemd or Docker.

**Cloud** (your own AWS account, deployed by Terraform)
- Serverless: DynamoDB, two Lambda functions, API Gateway, Cognito, S3 and CloudFront. Nothing has a fixed monthly charge.
- Works from any network, behind a sign-in: a password plus a code from an authenticator app, every time.
- Nobody can sign themselves up. You list the e-mail addresses that get an invitation.
- Storing a reading takes a separate token that only the poller holds.
- Optional: the dashboard on a domain name of your own.
- No build step: the functions use the Python standard library and the boto3 that Lambda provides.

**Dashboard**
- Phone first, light and dark, works as a home-screen app.
- Latest values with an in-range or out-of-range status, and charts for 6 hours, 24 hours, 7 days and 30 days with the healthy band drawn in.
- Optional outside-air temperature on the water temperature chart, from Open-Meteo.
- Optional dosage guides: a "Calculate dosage" button on the pH and ORP tiles gives the acid that brings the pH down to your target, and the liquid chlorine that adds each 1 to 10 ppm.
- Table view, tooltips, and keyboard and screen-reader access.

**Push notifications** (optional, through [ntfy](https://ntfy.sh))
- pH or ORP leaves its healthy band, a reminder while it stays out, and a message when it is back.
- No readings for 3 hours, and a message when they resume.
- A daily summary at a time you choose.

## How it fits together

```mermaid
flowchart LR
    sensor["Blue Connect sensor<br/>floating in the pool"]
    poller["Poller<br/>Raspberry Pi or any Linux<br/>computer with Bluetooth"]
    phone["Phone or browser"]
    ntfy["ntfy<br/>(optional)"]
    meteo["Open-Meteo<br/>(optional)"]

    subgraph aws["Your AWS account"]
        edge["CloudFront<br/>one address for everything"]
        site["Dashboard files<br/>S3"]
        gateway["API Gateway<br/>checks the sign-in"]
        api["API<br/>Lambda"]
        login["Sign-in<br/>Cognito: password +<br/>authenticator code"]
        db[("DynamoDB")]
        jobs["Scheduled jobs<br/>EventBridge + Lambda"]
    end

    sensor -- "Bluetooth LE<br/>start a measurement,<br/>reading arrives about 10 s later" --> poller
    poller -- "HTTPS + token<br/>every 30 min" --> edge
    phone -- "loads the page,<br/>fetches the data" --> edge
    phone -- "signs in" --> login
    edge --> site
    edge -- "/api/" --> gateway
    gateway --> api
    api --> db
    jobs --> db
    api -- "out-of-range alerts" --> ntfy
    jobs -- "missing readings,<br/>daily summary" --> ntfy
    ntfy -- "push" --> phone
    api -- "air temperature" --> meteo
```

| Folder | What is in it |
|---|---|
| `poller/` | The Bluetooth poller, its Dockerfile and a systemd unit. |
| `cloud/lambda/` | The API and the scheduled jobs. |
| `cloud/terraform/` | Everything in AWS. |
| `cloud/tests/` | Tests, against an in-memory DynamoDB. |
| `dashboard/` | The dashboard: one HTML file, one stylesheet, two scripts, no framework. |
| `scripts/` | Helpers: copy readings between two APIs, run the poller from RAM on a Pi. |
| `docs/` | [The Bluetooth protocol](docs/protocol.md) and the screenshots. |

## What you need

- **A Blue Connect sensor of the Blueriiot generation.** Its Bluetooth name starts with `B20`. The 2026 Zodiac generation (`BC3-...`) uses a different protocol and is not supported yet.
- **A Linux computer with Bluetooth LE, close to the pool.** A Raspberry Pi 3, 4, 5 or Zero W works. It needs BlueZ (`gatttool` and `bluetoothctl`) and Python 3.7 or newer. The poller does not run on macOS or Windows.
- **An AWS account**, with [Terraform](https://developer.hashicorp.com/terraform/install) 1.6 or newer and the [AWS CLI](https://aws.amazon.com/cli/) on the computer you deploy from.
- Optional: the ntfy app on your phone.

Tested on a Raspberry Pi 3 B+ with Raspbian 10 (Python 3.7, BlueZ 5.50) and one sensor.

## Try the dashboard first, with no sensor and no AWS account

With [uv](https://docs.astral.sh/uv/) installed, from the repository root:

```
uv run --with boto3 --with "moto[dynamodb]" cloud/dev_server.py --demo
```

Open http://127.0.0.1:8010. It shows two weeks of invented readings and
forgets them when you stop it.

## Set it up

### 1. Find your sensor's device ID

The device ID is the sensor's Bluetooth address. On the Linux computer, near the pool:

```
sudo apt install bluez python3        # already present on Raspberry Pi OS
git clone https://github.com/neilferreira/blueconnect-dashboard.git
cd blueconnect-dashboard/poller
python3 -m blueconnect scan
```

```
Scanning for 20 seconds...

Likely Blue Connect sensors:
  00:A0:50:12:34:56   -78 dBm  B2001A2B3C

The address on the left is the device ID: set BLUECONNECT_ADDRESS to it.
```

If nothing is found:

- Close the vendor's phone app. The sensor accepts one Bluetooth connection at a time.
- Move closer. The sensor's antenna sits at the waterline and its range is short.
- Run `python3 -m blueconnect scan --all` to list every device seen. The sensor's name is `B20` followed by its serial number.

Then take one reading to prove the link works:

```
python3 -m blueconnect read 00:A0:50:12:34:56
```

```
Blue Connect 00:A0:50:12:34:56 at 2026-01-15T03:30:12Z (answered in 11.2 s)
  Temperature : 26.40 C
  pH          : 7.48
  ORP         : 712.5 mV
  Conductivity: no reading
  Battery     : 3610 mV (88%)
  Raw frame   : 33500a9107220b00001a0e00
```

A reading takes 10 to 40 seconds. If it fails a few times in a row, the
signal is too weak: see [Bluetooth range](#bluetooth-range).

### 2. Deploy the cloud side

On your own computer:

1. Give Terraform AWS credentials. Either use a profile you already deploy
   with, or create an IAM user in the AWS console, attach
   [`cloud/deploy-policy.json`](cloud/deploy-policy.json) as an inline policy,
   create an access key for it and store it with
   `aws configure --profile blueconnect`. Read
   [the note on that key](#the-deploy-key) first.
2. Write your settings:

   ```
   cd cloud/terraform
   cp terraform.tfvars.example terraform.tfvars
   ```

   The one setting you must change is `user_emails`, the people who may sign
   in and see the data. Each of them is e-mailed an invitation when you
   deploy:

   ```hcl
   user_emails = ["you@example.com"]
   ```

   The rest of the file sets the healthy bands, your time zone, the
   outside-air overlay and notifications. Every setting is described in
   [`variables.tf`](cloud/terraform/variables.tf).
3. Deploy:

   ```
   terraform init
   terraform apply
   ```

   CloudFront takes several minutes the first time. When it finishes,
   Terraform prints `dashboard_url` and `api_url`.

### 3. Start the poller

On the Linux computer, in the repository root, create `.env`. It will hold
the API token, so make it readable by you alone:

```
install -m 600 .env.example .env
```

Fill in `BLUECONNECT_ADDRESS` from step 1, and `API_URL` and `API_TOKEN` from
Terraform (`terraform output -raw api_url` and
`terraform output -raw api_token`, run in `cloud/terraform`). Then run it one
of these ways.

**As a systemd service:**

```
sudo mkdir -p /opt/blueconnect && sudo cp -r poller/blueconnect /opt/blueconnect/
sudo install -m 600 .env /etc/blueconnect.env
sudo cp poller/blueconnect-poller.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now blueconnect-poller
journalctl -fu blueconnect-poller
```

**In Docker:**

```
docker compose up -d
docker compose logs -f poller
```

So far the poller has run under systemd on the Pi. The Docker image builds
and contains the Bluetooth tools, but it has not yet been run against a real
sensor. If Bluetooth does not work from the container, use the systemd
service. The container runs as root with the host's network, so treat it as
having the run of that computer.

Either way the log should show a reading within a minute, and one on every
hour and half hour after that:

```
reading: 26.40 C, pH 7.48, ORP 712.5 mV, battery 3610 mV (answered in 11.2 s)
delivered 1 reading(s); 0 still waiting
```

### 4. Sign in

Each address in `user_emails` gets an e-mail from
`no-reply@verificationemail.com` with a temporary password. Look in the spam
folder if it does not turn up.

1. Open `dashboard_url` and choose **Sign in**.
2. Enter your e-mail address and the temporary password, then choose a
   password of your own (12 characters or more).
3. Set up an authenticator app, such as Google Authenticator, Microsoft
   Authenticator or 1Password. On a computer, scan the QR code with it. On the
   phone that has the app you cannot scan your own screen: choose **Show
   secret key** and paste the key into the app.
4. Enter the 6-digit code the app shows.

That browser then stays signed in for 30 days (`stay_signed_in_days`), counted
from the sign-in: using the dashboard does not extend it. Each browser signs
in separately, and so does each address the dashboard answers on. Every new
sign-in asks for the password and a fresh code.

On an iPhone, Share → Add to Home Screen gives the dashboard an app icon. The
icon keeps its own sign-in, apart from Safari's, and it is the better choice
on a phone: Safari can clear a site's stored sign-in after seven days without
a visit, and the icon is not affected.

The temporary password works for 7 days. [Managing who can sign
in](#managing-who-can-sign-in) covers sending a new one.

### 5. Push notifications (optional)

Notifications go through [ntfy](https://ntfy.sh), a free service that needs no
account.

1. Install the ntfy app on your phone. [ntfy's own page](https://docs.ntfy.sh/subscribe/phone/) links to it for iOS and Android.
2. Make up a topic name nobody could guess. Anyone who knows the name can read
   your notifications and send you their own:

   ```
   echo "pool-$(openssl rand -hex 8)"
   ```

3. In the app, subscribe to that topic.
4. Set it in `terraform.tfvars` and apply:

   ```
   ntfy_url = "https://ntfy.sh/<your-topic>"
   ```

5. Test it: `curl -d "Hello from the pool" "https://ntfy.sh/<your-topic>"`

| Notification | When | Setting |
|---|---|---|
| pH or ORP too high or too low | The first reading outside the band | `ph_min`, `ph_max`, `orp_min`, `orp_max` |
| Still out of range | Every 6 hours while it stays out | `alert_repeat_hours` |
| Back in range | The first reading inside the band again | |
| No readings | 3 hours after the last reading, once | `stale_alert_hours` |
| Readings are back | The first fresh reading after that | |
| Daily summary | 06:35 local time: last reading time, pH and ORP | `daily_summary_time`, `utc_offset_hours` |

A reading is judged on the value the dashboard shows, so pH 7.84 displays as
7.8 and counts as in range. Readings more than an hour old never notify, so a
backlog delivered after an outage does not set your phone buzzing. If ntfy
cannot be reached, a notification is tried again with the next reading or the
next half-hourly check; the daily summary is not.

Leave `ntfy_url` empty for no notifications. For a protected topic or your own
ntfy server, set `ntfy_token` as well.

### 6. Your own domain name (optional)

The dashboard can answer on a name you own, such as `pool.example.com`, in
place of its `cloudfront.net` address. It takes two runs of Terraform, with a
visit to your DNS provider in between.

1. Set the name in `terraform.tfvars` and apply:

   ```hcl
   dashboard_domain = "pool.example.com"
   ```

2. Create the two DNS records it asks for. Both are CNAME records:

   ```
   terraform output dns_records
   ```

   One proves the name is yours, so that AWS will issue a certificate for it.
   The other points the name at the dashboard. If your DNS provider offers to
   proxy the records, turn that off.
3. Wait for the certificate, usually a few minutes after the record exists,
   then apply again. `terraform output dashboard_domain_status` says `live`
   when the name has been switched on.

`dashboard_url` and `api_url` now give the new name. The `cloudfront.net`
address keeps working, so a poller already using it needs no change. Sign-ins
are kept per address, so you sign in once more on the new one.

### 7. Dosage guides (optional)

Tell the dashboard how much water the pool holds, and the pH and ORP tiles get
a **Calculate dosage** button:

```hcl
pool_volume_litres = 45000
ph_target          = 7.4   # the acid guide brings the pH down to this
chlorine_percent   = 12.5  # as on the label: 125 g/L of available chlorine
```

- **pH** gives the hydrochloric acid that takes the latest reading down to
  `ph_target`. It is a rule of thumb: about 33 ml for each 0.1 of pH in every
  10,000 L. That suits pool acid of about 32% and a total alkalinity near
  100 ppm. If experience has taught you your own pool's
  figure, set `acid_ml_per_tenth_ph`.
- **ORP** gives a table: the liquid chlorine that raises free chlorine by 1 to
  10 ppm. This one is arithmetic: 1 ppm is 1 g of chlorine in every 1,000 L.

The button is filled in when its dose is what the water needs: acid for a pH
above the band, chlorine for an ORP below it.

<p>
  <img src="docs/dosage-acid.png" width="300" alt="The acid dose sheet: add about 150 ml of hydrochloric acid to bring pH 7.5 down to 7.4, with the pool volume, the rule of thumb and the time of the reading">
  <img src="docs/dosage-chlorine.png" width="300" alt="The chlorine guide sheet in dark mode: a table of the liquid chlorine that raises free chlorine by 1 to 10 ppm in a 45,000 litre pool">
</p>

Treat both as a starting point, not a measurement:

- The sensor does not measure total alkalinity, and that is what decides how
  far acid moves the pH. The real relationship is also not a straight line:
  the rule over-estimates when the pH is well above the target, and
  under-estimates close to it. Add a large dose in two lots and let the next
  readings show the effect.
- ORP is not a chlorine level. It also moves with pH, stabiliser and
  temperature, so the dashboard cannot say which row of the table you need.
  A free-chlorine test kit can.
- Liquid chlorine loses strength as it ages.

## Who can see your data

### Signing in

The data can be read only by people you have invited, after they sign in with
[Amazon Cognito](https://aws.amazon.com/cognito/):

- **No self-service sign-up.** Accounts exist only for the addresses in `user_emails`.
- **Two factors, always.** A password and a 6-digit code from an authenticator app. There is no text-message or e-mail fallback for the code.
- **The password never touches the dashboard.** It is typed into Cognito's own pages. The dashboard gets back a token that works for an hour, and a second one that renews it for 30 days and is replaced every time it is used.
- **Checked before the code runs.** API Gateway verifies the token on every request for data and turns away anything missing, expired, forged or issued to another app. The function behind it also refuses any read that did not pass that check.
- **Signing out** revokes the renewing token, so a copy of it stops working. An hour-long token already issued keeps working until its hour is up.

### Managing who can sign in

Change `user_emails` in `terraform.tfvars` and run `terraform apply`. Adding
an address sends an invitation. Removing one deletes the account, and that
person can no longer sign in; a browser of theirs that is already signed in
can still read until its current token runs out, which takes up to an hour.

```
# The invitation expired, or never arrived: send it again
aws cognito-idp admin-create-user --message-action RESEND \
  --user-pool-id "$(terraform output -raw user_pool_id)" --username you@example.com
```

- **Forgotten password:** "Forgot your password?" on the sign-in page e-mails a reset code. Signing in still takes the authenticator code, so a stolen mailbox is not enough.
- **Lost authenticator:** remove the address from `user_emails`, apply, add it again and apply. The new invitation sets up a new authenticator.

### What is protected by what

| Thing | Who can reach it | Protected by |
|---|---|---|
| Reading the data (`GET /api/...`) | People you invited | Sign-in: password and authenticator code |
| Storing a reading (`POST /api/readings`) | The poller | A 48-character token |
| The dashboard page | Anyone with the link | Nothing: it contains no data, and shows only a sign-in button |
| The stored readings | Your AWS account | IAM |
| Notifications | Anyone who knows the ntfy topic | The topic name, or an ntfy access token |
| The sensor itself | Anyone within Bluetooth range | Nothing: this generation has no pairing or encryption |

### Other things worth knowing

- **The token** lives in the Terraform state, in the Lambda functions' settings and in the poller's `.env`. Keep those private. To replace it, run `terraform apply -replace=random_password.api_token` and give the poller the new value.
- **Terraform state** is a local file by default, and it holds the token. Do not commit it; `.gitignore` already excludes it.
- **A signed-in browser holds the tokens.** They are kept in the browser's storage for the dashboard's address. The page loads no third-party code, and a content security policy stops it loading any or sending data anywhere but the dashboard and the sign-in. Still, choose **Sign out** on a device that is not yours.
- **Cost of unwanted traffic.** The dashboard's address is reachable by anyone. A request for data without a valid sign-in is refused by API Gateway and never runs the function. Uploads are limited to `api_rate_limit` requests a second, which also slows any guessing at the token. I have not confirmed whether AWS bills the refused requests, so create an [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-create.html) alert as the backstop.
- <a id="the-deploy-key"></a>**The deploy key is as powerful as an administrator's.** `deploy-policy.json` limits some actions to resources named `blueconnect*`, but it allows every CloudFront, Cognito, API Gateway and certificate action across the account, so it can change other sites hosted there. It can also create IAM roles and Lambda functions, which together are enough to take over the account, and a role changed that way would outlive the key. If you can, deploy with short-lived credentials you already use for administration, such as AWS IAM Identity Center. If you create the IAM user, delete its access key as soon as the deploy has finished.
- **Third parties.** ntfy.sh carries your notifications, which contain readings. Open-Meteo receives the coordinates you configure, so round them to a suburb, not your house.
- **Old TLS.** On its `cloudfront.net` address alone, the dashboard accepts TLS 1.0 and newer, which CloudFront does not let you raise. With [a name of your own](#your-own-domain-name-optional) switched on, both addresses require TLS 1.2.
- **The poller trusts the sensor's address.** A device in Bluetooth range that imitated it could feed in false readings.
- **Removing everything.** The user pool is protected against deletion, so `terraform destroy` stops at it. [cloud/README.md](cloud/README.md#remove-everything) has the extra step.

Found a security problem? Please open a
[private security advisory](https://github.com/neilferreira/blueconnect-dashboard/security/advisories/new)
on GitHub instead of a public issue.

## Settings

**Cloud** (`cloud/terraform/terraform.tfvars`)

| Setting | Default | Meaning |
|---|---|---|
| `user_emails` | none | People who may sign in. Adding an address e-mails an invitation; removing it deletes the account. |
| `stay_signed_in_days` | 30 | How long a browser stays signed in, counted from the sign-in. |
| `invite_valid_days` | 7 | How long an invitation's temporary password works. |
| `dashboard_domain` | empty | A name of your own for the dashboard. |
| `aws_region` | `ap-southeast-2` | Where the table and functions live. |
| `aws_profile` | none | AWS CLI profile to deploy with. |
| `pool_name` | `Pool` | Dashboard title and the start of each notification. |
| `ph_min`, `ph_max` | 7.2, 7.8 | Healthy pH band. |
| `orp_min`, `orp_max` | 550, 800 | Healthy ORP band, in millivolts. |
| `pool_volume_litres` | none | The pool's volume. Setting it switches the dosage guides on. |
| `ph_target` | 7.4 | The pH the acid guide aims for. |
| `acid_ml_per_tenth_ph` | from the volume | Acid that lowers your pool's pH by 0.1, if you know it. |
| `chlorine_percent` | 12.5 | Liquid chlorine strength: grams of available chlorine per litre, divided by 10. |
| `ntfy_url`, `ntfy_token` | empty | Push notifications. |
| `alert_repeat_hours` | 6 | Reminder interval while out of range. |
| `stale_alert_hours` | 3 | Silence before the "no readings" notification. |
| `daily_summary_time` | `06:35` | Local time of the daily summary. |
| `utc_offset_hours` | 0 | Your time zone as a fixed offset, for example 10 for Sydney. Change it by hand for daylight saving. |
| `weather_latitude`, `weather_longitude`, `weather_location` | none | Outside-air overlay, and the name shown in its legend. |
| `api_rate_limit`, `api_burst_limit` | 5, 10 | Requests a second, and at once, that each API route accepts. |
| `log_retention_days` | 30 | How long the functions' logs are kept. |

**Poller** (`.env`)

| Setting | Default | Meaning |
|---|---|---|
| `BLUECONNECT_ADDRESS` | required | The sensor's Bluetooth address. |
| `API_URL` | required | Where readings go. Several, separated by commas, are tried in order. |
| `API_TOKEN` | none | The token that lets the poller store readings. |
| `POLL_INTERVAL_MINUTES` | 30 | Minutes between readings. |
| `BLUECONNECT_NAME` | none | A name stored with each reading. |
| `SPOOL_DIR` | `./spool` | Where readings wait until delivered. |

## Bluetooth range

Range is the thing most likely to cost you readings. The sensor floats, its
antenna is at the waterline, and it moves around the pool.

- Put the poller within a few metres of the pool, with a clear line of sight and off the ground.
- A signal around -80 dBm worked reliably for me. At -95 dBm every connection failed.
- A Raspberry Pi shares one antenna between wifi and Bluetooth. If readings are patchy, an Ethernet cable or a USB Bluetooth adapter may help.
- The poller runs as root so that it can raise the Bluetooth link timeout from Linux's 0.42 seconds to 10 seconds. Without that, a weak link drops before the reading arrives. `scan` and `read` work as a normal user.

## Limits

- Tested with one sensor. Other firmware may behave differently, and the 2026 Zodiac `BC3` generation is not supported.
- pH and ORP are computed with formulas from community reverse engineering. I have not compared them against the vendor's app.
- Each requested reading wakes the sensor and uses a little of its battery. I have not measured how much.
- Conductivity and salinity are stored but not shown. My sensor reports a conductivity far too low for pool water, so it probably has no salt probe.
- The dashboard shows one sensor: the real one that reported most recently.
- Time zones are a fixed offset from UTC, with no daylight saving.
- Running costs should be a few cents a month at most at this volume, but I have not yet seen a full month's bill.

## Ideas

Not built. Contributions welcome.

- Support for the 2026 Zodiac `BC3` sensors, which broadcast their readings and need no connection.
- A notification for a low sensor battery, and for water temperature thresholds.
- Record the Bluetooth signal strength with each reading, to diagnose range problems from the dashboard.
- MQTT or Home Assistant output from the poller.
- CSV export, and thinning of old readings for year-long charts.
- More overlays from Open-Meteo: rain, UV index, sunshine hours.
- Passkeys in place of the password and authenticator code.
- Replace `gatttool`, which BlueZ has deprecated, with BlueZ's D-Bus interface.

## Develop

From the repository root:

```
uv run --with pytest --with boto3 --with "moto[dynamodb]" pytest cloud/tests
uv run --with boto3 --with "moto[dynamodb]" cloud/dev_server.py --demo
```

The dev server runs the same Lambda code against an in-memory table, with no
sign-in. More on the cloud side in [cloud/README.md](cloud/README.md), and on the sensor in
[docs/protocol.md](docs/protocol.md).

## Credits

The protocol was worked out by other people. This project leans on:

- [Adrien40/ha-blue-connect-local](https://github.com/Adrien40/ha-blue-connect-local)
- [nledenyi/blueconnect-ble](https://github.com/nledenyi/blueconnect-ble)
- The Home Assistant community thread [Blue Connect pool measurements](https://community.home-assistant.io/t/blue-connect-pool-measurements/118901)

Outside-air temperatures come from [Open-Meteo](https://open-meteo.com).

## Licence

[MIT](LICENSE). Blue Connect, Zodiac and Blueriiot are trademarks of their
owners.
