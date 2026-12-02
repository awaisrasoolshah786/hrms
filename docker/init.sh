#!/bin/bash
# Settings (passwords, site name, branches) come from docker/.env via docker-compose.yml

if [ -d "/home/frappe/frappe-bench/apps/frappe" ]; then
    echo "Bench already exists, skipping init"
    cd frappe-bench
    bench start
    exit 0
else
    echo "Creating new bench..."
fi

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

bench start
