#!/usr/bin/env bash
# MSH backup source (2026-12-21) - run once as root on a server that MSH VAULT backs up.
#   bash msh_backup_source.sh <msh-keys-chat|an2c-mail-media|fenix-storage>
# Installs /usr/local/sbin/msh-backup-export: health check first, then a consistent copy (databases dumped properly)
# streamed out as one tar. MSH VAULT's pull key may run ONLY that command, ONLY from MSH VAULT's address.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
NAME="${1:?which server?}"
VAULT_IP="135.126.202.36"
PULL_KEY='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMPkl69jiKHkzODN/rh16w8V05LUmRtYDBLm/a+tzaCy MSH VAULT pull'
case "$NAME" in
  msh-keys-chat)   PATHS="/var/lib/guild /var/lib/ameskeys /var/lib/ameschat /opt/guild /opt/ameskeys /opt/ameschat /etc/caddy /etc/systemd/system"; SERVICES="guild ameskeys ameschat caddy";;
  an2c-mail-media) PATHS="/var/lib/stalwart /opt/stalwart /srv/an2c-media /etc/systemd/system"; SERVICES="stalwart";;
  fenix-storage)   PATHS="/home/fenix/storage /srv/mimir /srv/records /etc/a3 /etc/caddy"; SERVICES="a3 caddy";;
  *) echo "unknown server $NAME"; exit 2;;
esac
apt-get install -y -q sqlite3 >/dev/null 2>&1 || true

cat > /usr/local/sbin/msh-backup-export <<EOF
#!/usr/bin/env bash
# MSH backup export for $NAME - only MSH VAULT's pull key runs this (forced command). Writes one tar to stdout.
set -uo pipefail
T=/var/backups/msh-export; rm -rf "\$T"; install -d -m 700 "\$T"
H="\$T/HEALTH.txt"; BAD=0
{
  echo "server: $NAME"; echo "taken: \$(date -Is)"
  for s in $SERVICES; do
    if systemctl list-unit-files "\$s.service" >/dev/null 2>&1 && systemctl cat "\$s.service" >/dev/null 2>&1; then
      if systemctl is-active --quiet "\$s"; then echo "service \$s: OK"; else echo "service \$s: NOT RUNNING"; BAD=1; fi
    fi
  done
  P=\$(df --output=pcent / | tail -1 | tr -dc 0-9); echo "disk used: \$P%"; [ "\$P" -lt 90 ] || BAD=1
} > "\$H"
# databases: a real dump, not a copy of live files
if command -v pg_dump >/dev/null && su -s /bin/sh postgres -c "psql -lqt" 2>/dev/null | cut -d'|' -f1 | grep -qw guild; then
  if su -s /bin/sh postgres -c "pg_dump -Fc guild" > "\$T/guild.pgdump" 2>>"\$H"; then echo "database guild: dumped OK" >> "\$H"; else echo "database guild: DUMP FAILED" >> "\$H"; BAD=1; fi
fi
for db in \$(find /var/lib/ameskeys /var/lib/ameschat -maxdepth 2 -name '*.db' 2>/dev/null); do
  out="\$T/\$(echo "\$db" | tr / _).db"
  if sqlite3 "\$db" ".backup '\$out'" 2>>"\$H" && [ "\$(sqlite3 "\$out" 'PRAGMA integrity_check;' 2>/dev/null)" = ok ]; then echo "database \$db: OK"; else echo "database \$db: CHECK FAILED"; BAD=1; fi >> "\$H"
done
[ "\$BAD" = 0 ] && echo "HEALTH: GREEN" >> "\$H" || echo "HEALTH: RED" >> "\$H"
LIST=""; for p in $PATHS; do [ -e "\$p" ] && LIST="\$LIST \${p#/}"; done
tar -C / -cpf - --ignore-failed-read --warning=no-file-changed --exclude='*.sock' \$LIST var/backups/msh-export 2>/dev/null
EOF
chmod 700 /usr/local/sbin/msh-backup-export

install -d -m 700 /root/.ssh
touch /root/.ssh/authorized_keys; chmod 600 /root/.ssh/authorized_keys
grep -v 'MSH VAULT pull' /root/.ssh/authorized_keys > /root/.ssh/ak.tmp || true
echo "from=\"$VAULT_IP\",restrict,command=\"/usr/local/sbin/msh-backup-export\" $PULL_KEY" >> /root/.ssh/ak.tmp
cat /root/.ssh/ak.tmp > /root/.ssh/authorized_keys; rm -f /root/.ssh/ak.tmp
/usr/local/sbin/msh-backup-export > /dev/null 2>&1 || true
echo "   $NAME: health check = $(grep HEALTH /var/backups/msh-export/HEALTH.txt 2>/dev/null || echo '?')"
echo "DONE - $NAME ready for MSH VAULT."
