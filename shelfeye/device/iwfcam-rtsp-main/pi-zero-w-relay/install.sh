#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo 'Run this installer with sudo.' >&2
    exit 1
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
app=/opt/shelfeye-node13-relay
config=/etc/shelfeye-node13-relay
service=shelfeye-node13-relay.service

if ! dpkg-query -W -f='${Status}\n' python3-venv ca-certificates 2>/dev/null | awk '
    /^install ok installed$/ { installed++ } END { exit installed != 2 }
'; then
    apt-get update
    apt-get install -y python3-venv ca-certificates
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11 or newer is required")'

install -d -o root -g root -m 0755 "$app"
python3 -m venv "$app/venv"
"$app/venv/bin/python" -m pip install --only-binary=:all: -r "$source_dir/requirements.txt"

install -o root -g root -m 0644 "$source_dir/camera.py" "$source_dir/relay.py" "$app/"
install -d -o root -g root -m 0700 "$config"
if [[ ! -e "$config/relay.env" ]]; then
    install -o root -g root -m 0600 "$source_dir/relay.env.example" "$config/relay.env"
fi
for name in shelfeye-key camera-session; do
    if [[ ! -e "$config/$name" ]]; then
        install -o root -g root -m 0600 /dev/null "$config/$name"
    fi
done
install -o root -g root -m 0644 "$source_dir/$service" "/etc/systemd/system/$service"
systemctl daemon-reload
echo "Installed $service. Configure $config using README.md before starting it."
