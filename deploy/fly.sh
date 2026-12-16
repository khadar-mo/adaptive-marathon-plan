#!/bin/sh
# Run the marathon plan on Fly.io. Needs flyctl (brew install flyctl) and `fly auth login` first.
#
#   deploy/fly.sh setup <app-name>   create the app and its disk, set secrets from .env, choose a password, deploy
#   deploy/fly.sh deploy             deploy the current code
#   deploy/fly.sh copy-data          copy this computer's plan.sqlite3 (runs, plan, settings) up to the app
#   deploy/fly.sh backup             download a consistent copy of the app's data to backups/
set -eu
cd "$(dirname "$0")/.."
PYTHON=".venv/bin/python"
[ -x "$PYTHON" ] || PYTHON=python3

app() { sed -n 's/^app = "\(.*\)"/\1/p' fly.toml; }

case "${1:-}" in
  setup)
    NAME="${2:?Give the app a name, e.g. deploy/fly.sh setup kadz-marathon-plan (it becomes <name>.fly.dev)}"
    [ -f fly.toml ] && { echo "fly.toml already exists for app $(app)."; exit 1; }
    # Create the app first: names are global, and a taken name must not leave a fly.toml behind.
    fly apps create "$NAME"
    sed "s/__APP__/$NAME/g" deploy/fly.toml.template > fly.toml
    fly volumes create data --app "$NAME" --region lhr --size 1 --snapshot-retention 14 --yes
    # Only the provider credentials the app needs go up, never the whole .env.
    if [ -f .env ]; then
      grep -E '^(STRAVA_CLIENT_ID|STRAVA_CLIENT_SECRET|GARMIN_PERSONAL_API_KEY)=' .env | fly secrets import --app "$NAME" --stage
    fi
    echo "Choose the password you will sign in with (at least 12 characters)."
    HASH=$("$PYTHON" -m coach.auth | tail -n 1)
    case "$HASH" in
      'scrypt$'*) ;;
      *) echo "No password was set, so nothing was deployed. Run: deploy/fly.sh deploy after fly secrets set COACH_PASSWORD_HASH=..."; exit 1 ;;
    esac
    fly secrets set --app "$NAME" --stage COACH_PASSWORD_HASH="$HASH"
    fly deploy --ha=false
    echo
    echo "Live at https://$NAME.fly.dev"
    echo "Next: at https://www.strava.com/settings/api set Authorization Callback Domain to $NAME.fly.dev,"
    echo "then run deploy/fly.sh copy-data, sign in on your phone and press Connect Strava in Settings."
    ;;
  deploy)
    fly deploy --ha=false
    ;;
  copy-data)
    NAME=$(app)
    WORK=$(mktemp -d)
    UPLOAD="plan-upload-$(date +%Y%m%d%H%M%S).sqlite3"
    "$PYTHON" -m coach.backup "${PLAN_DB_PATH:-plan.sqlite3}" "$WORK/$UPLOAD"
    fly ssh sftp put --app "$NAME" "$WORK/$UPLOAD" "/data/$UPLOAD"
    # Swap it in, keep the old file alongside, then restart so every connection opens the new one.
    fly ssh console --app "$NAME" -C "sh -c 'cd /data && { [ ! -f plan.sqlite3 ] || mv plan.sqlite3 plan.sqlite3.before-copy; } && mv $UPLOAD plan.sqlite3 && rm -f plan.sqlite3-journal && chown runner plan.sqlite3 && chmod 600 plan.sqlite3'"
    fly apps restart "$NAME"
    rm -rf "$WORK"
    echo "Copied. Sign in again on the hosted app (sign-ins are kept in the data that was replaced)."
    ;;
  backup)
    NAME=$(app)
    STAMP=$(date +%Y-%m-%d-%H%M)
    mkdir -p backups && chmod 700 backups
    fly ssh console --app "$NAME" -C "sh -c 'cd /app && python -m coach.backup /data/plan.sqlite3 /data/backup-latest.sqlite3'"
    fly ssh sftp get --app "$NAME" /data/backup-latest.sqlite3 "backups/plan-$STAMP.sqlite3"
    chmod 600 "backups/plan-$STAMP.sqlite3"
    echo "Saved backups/plan-$STAMP.sqlite3"
    ;;
  *)
    sed -n '2,8p' "$0"
    exit 1
    ;;
esac
