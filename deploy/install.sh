#!/usr/bin/env bash
# Run on Oracle Linux 9.4+ after setup.sql and create-user.sql.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."

if (( EUID != 0 )); then
    echo 'Run sudo bash deploy/install.sh' >&2
    exit 1
fi
nginx -t
systemctl is-active nginx
dnf -y install python3.12 python3.12-pip policycoreutils libselinux-utils

app=/opt/pearl-dental
config=/etc/pearl-dental
snippet=/etc/nginx/default.d/pearl-dental.conf

if ! id pearl-dental &>/dev/null; then
    useradd --system --user-group --no-create-home --home-dir "$app" --shell /sbin/nologin pearl-dental
fi
install -d -m 0750 -g pearl-dental "$config"
if [[ ! -e $config/config.json ]]; then
    (umask 077; python3.12 deploy/configure.py)
else
    echo "Keeping $config/config.json. Use sudoedit to change it."
fi
chgrp pearl-dental "$config/config.json"
chmod 0640 "$config/config.json"
if [[ -e $config/db-ca.pem ]]; then
    chgrp pearl-dental "$config/db-ca.pem"
    chmod 0640 "$config/db-ca.pem"
fi

install -d -m 0755 "$app"
install -m 0644 app.py requirements.txt "$app/"
cp -R --no-preserve=mode,ownership static templates "$app/"
python3.12 -m venv "$app/venv"
"$app/venv/bin/python" -m pip install -r "$app/requirements.txt"
install -m 0644 deploy/pearl-dental.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable pearl-dental
systemctl restart pearl-dental

check_health() {
    local response
    for _ in {1..5}; do
        if response=$(curl --noproxy '*' -s --max-time 5 -w '%{http_code}' "$1") &&
            [[ $response == $'pearl-dental ok\n200' ]]; then
            echo "Verified $1"
            return 0
        fi
        sleep 1
    done
    echo "Health check failed at $1" >&2
    return 1
}
if ! check_health http://127.0.0.1:8173/healthz; then
    echo "Check $config/config.json and sudo journalctl -u pearl-dental -n 30, then rerun this installer." >&2
    exit 1
fi

# Keep the static site and any locally customized proxy settings.
if [[ -e $snippet ]]; then
    echo "Keeping existing $snippet"
else
    install -D -m 0644 deploy/nginx.conf "$snippet"
    if ! nginx -t; then
        mv "$snippet" "$snippet.disabled.$$"
        echo "Disabled the new proxy snippet. Nginx was not reloaded." >&2
        exit 1
    fi
fi
if ! nginx -T | grep -Fx "# configuration file $snippet:" >/dev/null; then
    echo "Add this line inside your existing port 80 server block, then rerun the installer." >&2
    echo "    include $snippet;" >&2
    exit 1
fi
if selinuxenabled; then
    echo "Allowing SELinux web server processes to make network connections for reverse proxying."
    setsebool -P httpd_can_network_connect on
fi
systemctl reload nginx
if ! check_health http://127.0.0.1/dental/healthz; then
    echo "Verify the Nginx port 80 server block and /var/log/nginx/error.log." >&2
    exit 1
fi
echo "Open http://YOUR-LB-HOST/dental/ through the port 80 HTTP listener."
