#!/usr/bin/env bash
# Put the poller on a Raspberry Pi and start it, entirely in RAM.
#
#   scripts/bootstrap_pi.sh [user@host]        (default: pi@raspberrypi.local)
#
# Nothing is written to the Pi's SD card, so this has to be run again after
# every reboot. It is a stopgap for a Pi whose card is failing or read-only; a
# healthy Pi should run the poller from docker-compose.yml or the systemd unit
# in poller/ instead.
#
# Needs: key-based SSH to the Pi with passwordless sudo, BLUECONNECT_ADDRESS in
# .env, and a finished `terraform apply` in cloud/terraform (for the API URL
# and token). Log in to the Pi by hand once first, so that SSH already knows
# its host key: this script sends it the API token and will not trust a
# computer it has not seen before.

set -euo pipefail

HOST=${1:-pi@raspberrypi.local}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
# A RAM disk that only root can enter: nothing else on the Pi can read the token there,
# or swap the code that the service runs as root.
REMOTE=/run/blueconnect
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=15 "$HOST")

ADDRESS=$(grep -E '^BLUECONNECT_ADDRESS=' "$ROOT/.env" | head -1 | cut -d= -f2- | tr -d '[:space:]')
[ -n "$ADDRESS" ] || { echo "Set BLUECONNECT_ADDRESS in $ROOT/.env first." >&2; exit 1; }
API_URL=$(terraform -chdir="$ROOT/cloud/terraform" output -raw api_url)
# Both values end up inside a command line on the Pi, so accept only what they should look like.
[[ $ADDRESS =~ ^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$ ]] || { echo "BLUECONNECT_ADDRESS is not a Bluetooth address: $ADDRESS" >&2; exit 1; }
[[ $API_URL =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo "Unexpected api_url from Terraform: $API_URL" >&2; exit 1; }

echo "Copying the poller to $HOST:$REMOTE"
"${SSH[@]}" "sudo install -d -m 700 -o root -g root $REMOTE $REMOTE/app $REMOTE/spool" || {
  echo "Could not log in to $HOST and use sudo there. If you have never connected to it, run: ssh $HOST" >&2
  exit 1
}
# -m: do not restore file times, which a Pi with a stale clock would call "in the future".
COPYFILE_DISABLE=1 tar -C "$ROOT/poller" --exclude '__pycache__' --exclude '._*' -cf - blueconnect \
  | "${SSH[@]}" "sudo rm -rf $REMOTE/app/blueconnect && sudo tar -C $REMOTE/app --warning=no-unknown-keyword --no-same-owner -xmf -"
MAC_NOW=$(date +%s)

# The token goes over SSH's standard input and into a file only root can read, so it
# never appears in a command line or in `systemctl show` on either computer.
terraform -chdir="$ROOT/cloud/terraform" output -raw api_token | "${SSH[@]}" "
set -e
# terraform prints the token with no newline, so read reports end-of-input even though it got it.
read -r TOKEN || [ -n \"\$TOKEN\" ]
printf 'API_TOKEN=%s\n' \"\$TOKEN\" | sudo sh -c 'umask 077; cat > $REMOTE/poller.env'

# A Pi without a clock battery boots with a stale time. Readings stamped with it would be wrong,
# so wait until its clock agrees with this computer's to within two minutes.
up0=\$(cut -d. -f1 /proc/uptime)
for i in \$(seq 1 60); do
  drift=\$(( \$(date +%s) - $MAC_NOW - (\$(cut -d. -f1 /proc/uptime) - up0) ))
  [ \${drift#-} -lt 120 ] && break
  [ \$i = 60 ] && { echo 'The clock is still wrong after 2 minutes; not starting.' >&2; exit 1; }
  sleep 2
done
echo \"Pi clock is right: \$(date '+%Y-%m-%d %H:%M:%S %Z')\"

# Any answer will do, even \"sign in first\": it shows the Pi can reach the API.
python3 -c \"
import urllib.request, urllib.error
try:
    urllib.request.urlopen('$API_URL/api/summary', timeout=15)
except urllib.error.HTTPError:
    pass
\" || { echo 'The Pi cannot reach the API. Check its network connection.' >&2; exit 1; }
echo 'Pi can reach the API'

sudo systemctl stop blueconnect-poller 2>/dev/null || true
sudo systemctl reset-failed blueconnect-poller 2>/dev/null || true
sudo systemd-run --quiet --unit=blueconnect-poller --description='Blue Connect poller' \
  -p Restart=on-failure -p RestartSec=60 -p WorkingDirectory=$REMOTE/app \
  -p EnvironmentFile=$REMOTE/poller.env \
  --setenv=PYTHONUNBUFFERED=1 --setenv=PYTHONDONTWRITEBYTECODE=1 --setenv=BLUECONNECT_ADDRESS=$ADDRESS \
  --setenv=API_URL=$API_URL \
  --setenv=SPOOL_DIR=$REMOTE/spool --setenv=POLL_INTERVAL_MINUTES=30 \
  /usr/bin/python3 -m blueconnect run
sleep 2
echo \"Poller is \$(systemctl is-active blueconnect-poller). Follow it with: sudo journalctl -fu blueconnect-poller\"
"
