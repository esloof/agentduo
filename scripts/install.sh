#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
cat <<'PLAN'
Nieuwe accounts agentduo-{control,builder,reviewer,validator}, groep agentduo-admin.
Nieuwe mappen /etc/agentduo /opt/agentduo /var/lib/agentduo en /run/agentduo.
Installeert lokale wheelhouse, twee opgegeven ARM64-binaries, Redis ACL, tmpfiles en vier units.
Voert systemd-tmpfiles voor AgentDuo en daemon-reload uit. Start geen services.
PLAN
[[ ${1:-} == --apply ]] || exit 0
[[ $EUID == 0 && $# == 4 && -f $2 && -f $3 && -d $4 ]]
codexhost=$(dirname "$(readlink -f "$2")")/codex-code-mode-host
[[ -f $codexhost ]] || { echo "Ontbreekt naast codex: $codexhost"; exit 1; }
umask 027
root=/var/lib/agentduo
etc=/etc/agentduo
opt=/opt/agentduo
for path in "$root" "$etc" "$opt" /run/agentduo /etc/tmpfiles.d/agentduo.conf /etc/systemd/system/agentduo-*.service; do
    if [[ -e $path || -L $path ]]; then echo "Bestaat al: $path"; exit 1; fi
done
for role in control builder reviewer validator admin share-builder share-reviewer share-validator; do
    if getent passwd agentduo-$role || getent group agentduo-$role; then exit 1; fi
done
install -d -m755 "$opt/bin" "$etc" "$root" "$root/auth" "$root/exchange"
install -m755 "$2" "$opt/bin/codex"
install -m755 "$codexhost" "$opt/bin/codex-code-mode-host"
install -m755 "$3" "$opt/bin/claude"
install -m644 config/config.example.yaml "$etc/config.yaml"
install -m644 compose.yaml "$opt/"
install -Dm644 config/redis.conf "$opt/config/redis.conf"
(
  umask 022
  python3 -m venv "$opt/venv"
  "$opt/venv/bin/pip" install --no-index --find-links="$4" agentduo==0.1.0
)
groupadd --system agentduo-admin
echo 'user default off' > "$etc/users.acl"
for role in control builder reviewer validator; do
    account=agentduo-$role
    useradd --system --user-group --home-dir "$root/$role" --no-create-home --shell /usr/sbin/nologin "$account"
    install -d -m700 -o "$account" -g "$account" "$root/$role"
    bus=$role
    if [[ $role == control ]]; then
        bus=coordinator
        readkey=events
        writekey='jobs:*'
    else
        groupadd --system agentduo-share-$role
        usermod -aG agentduo-share-$role "$account"
        install -d -m2750 -o agentduo-control -g agentduo-share-$role "$root/exchange/$role"
        install -d -m2750 -o "$account" -g agentduo-share-$role "$root/exchange/$role/out"
        if [[ $role != validator ]]; then
            install -d -m700 -o "$account" -g "$account" "$root/auth/$role" "$root/auth/$role/"{codex,claude}
        fi
        readkey=jobs:$role
        writekey=events
    fi
    openssl rand -hex 32 > "$etc/$bus.key"
    chgrp "$account" "$etc/$bus.key"
    digest=$(tr -d '\n' < "$etc/$bus.key" | sha256sum | cut -d' ' -f1)
    echo "user $bus on #$digest +ping (+xgroup|create +xreadgroup +xautoclaim +xack +xdel ~agentduo:$readkey) (+xadd ~agentduo:$writekey ~agentduo:deadletter)" >> "$etc/users.acl"
done
chmod 644 "$etc/users.acl"
usermod -aG agentduo-admin agentduo-control
echo 'd /run/agentduo 0750 agentduo-control agentduo-admin -' > /etc/tmpfiles.d/agentduo.conf
systemd-tmpfiles --create /etc/tmpfiles.d/agentduo.conf
install -m644 systemd/*.service /etc/systemd/system/
systemctl daemon-reload
