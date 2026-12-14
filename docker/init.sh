#!/bin/bash
# Settings (passwords, site name, branches) come from docker/.env via docker-compose.yml

BENCH_DIR=/home/frappe/frappe-bench
# Written as the last setup step, so its presence means the setup finished.
SETUP_DONE="$BENCH_DIR/.setup-complete"

# Copies the SMTP_* / MAIL_* / PUBLIC_URL settings from docker/.env into the site config on every
# start. Mail is configured only when SMTP_PASSWORD is set; otherwise the mail keys are removed.
# Values are read from the environment, so the password never appears on a command line.
apply_env_settings() {
    local config="$BENCH_DIR/sites/${SITE_NAME:-hrms.localhost}/site_config.json"
    [ -f "$config" ] || return 0
    python3 - "$config" <<'PY'
import json, os, sys
path = sys.argv[1]
with open(path) as f:
    conf = json.load(f)
env = os.environ.get
mail_keys = ("mail_server", "mail_port", "use_tls", "use_ssl", "mail_login", "mail_password",
             "auto_email_id", "email_sender_name")
if env("SMTP_HOST") and env("SMTP_USER") and env("SMTP_PASSWORD"):
    conf.update({
        "mail_server": env("SMTP_HOST"),
        "mail_port": int(env("SMTP_PORT") or 587),
        # SMTP_SSL=1: SSL from the start (port 465); otherwise STARTTLS (port 587)
        "use_ssl": 1 if env("SMTP_SSL") == "1" else 0,
        "use_tls": 0 if env("SMTP_SSL") == "1" else 1,
        "mail_login": env("SMTP_USER"),
        "mail_password": env("SMTP_PASSWORD"),
        "auto_email_id": env("MAIL_FROM") or env("SMTP_USER"),
        "email_sender_name": env("MAIL_FROM_NAME") or "HRMS",
    })
    print("Email: sending through", env("SMTP_HOST"), "as", conf["auto_email_id"])
else:
    for key in mail_keys:
        conf.pop(key, None)
    print("Email: SMTP_PASSWORD is empty in docker/.env, email sending is not configured")
if env("PUBLIC_URL"):
    from urllib.parse import urlsplit
    url = env("PUBLIC_URL").rstrip("/")
    parts = urlsplit(url)
    # In developer mode Frappe adds the dev server port (":8000") to links unless host_name
    # already names a port, which breaks links through a tunnel such as ngrok. Name the
    # default port explicitly (browsers treat https://x:443 the same as https://x).
    if parts.port is None:
        url = f"{parts.scheme}://{parts.hostname}:{443 if parts.scheme == 'https' else 80}{parts.path}"
    conf["host_name"] = url
else:
    conf.pop("host_name", None)
# Password asked before Monitoring Settings change or a secret there is shown, so the
# Administrator's own login password never has to be shared. Empty: the Administrator's
# login password is asked instead.
if env("MONITORING_ADMIN_PASSWORD"):
    conf["monitoring_admin_password"] = env("MONITORING_ADMIN_PASSWORD")
    print("Monitoring: admin password set from docker/.env")
else:
    conf.pop("monitoring_admin_password", None)
    print("Monitoring: MONITORING_ADMIN_PASSWORD is empty, the Administrator's login password is asked")
tmp = path + ".tmp"
with open(tmp, "w") as f:
    json.dump(conf, f, indent=1, sort_keys=True)
os.replace(tmp, path)
PY
}

if [ -f "$SETUP_DONE" ]; then
    echo "Bench already exists, skipping init"
    cd "$BENCH_DIR"
    apply_env_settings
    # The Flow AI server (Frappe's assistant panel) is not part of the Procfile: it starts only on
    # install and migrate, and a container restart stops it. Start it again here; a failure must
    # not keep the site down.
    bench flow-server start || echo "Flow server did not start; the assistant panel stays unavailable"
    bench start
    exit 0
fi

if [ -d "$BENCH_DIR" ]; then
    echo "Removing unfinished bench from an earlier failed setup..."
    rm -rf "$BENCH_DIR"
fi
echo "Creating new bench..."

# Stop at the first failed step instead of continuing with a broken bench.
set -e

# New MariaDB client requires SSL by default; the mariadb:10.8 server has none
printf '[client]\nskip-ssl\n' > ~/.my.cnf

export PATH="${NVM_DIR}/versions/node/v${NODE_VERSION_DEVELOP}/bin/:${PATH}"

bench init --skip-redis-config-generation --frappe-branch "$FRAPPE_BRANCH" frappe-bench

cd frappe-bench

# Use containers instead of localhost
bench set-mariadb-host mariadb
bench set-redis-cache-host redis://redis:6379
bench set-redis-queue-host redis://redis:6379
bench set-redis-socketio-host redis://redis:6379

# Remove redis, watch from Procfile
sed -i '/redis/d' ./Procfile
sed -i '/watch/d' ./Procfile
# Newer Frappe binds the dev server to 127.0.0.1; expose it outside the container
sed -i 's/bench serve .*--port 8000/bench serve --host 0.0.0.0 --port 8000/' ./Procfile

bench get-app --branch "$ERPNEXT_BRANCH" erpnext
git config --global --add safe.directory "*"
bench get-app /hrms-src

bench new-site "$SITE_NAME" \
--force \
--mariadb-root-password "$DB_ROOT_PASSWORD" \
--admin-password "$ADMIN_PASSWORD" \
--mariadb-user-host-login-scope='%'

bench --site "$SITE_NAME" install-app hrms
bench --site "$SITE_NAME" set-config developer_mode "$DEVELOPER_MODE"
bench --site "$SITE_NAME" enable-scheduler
bench --site "$SITE_NAME" clear-cache
bench use "$SITE_NAME"

apply_env_settings
touch "$SETUP_DONE"
bench start
