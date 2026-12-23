#!/usr/bin/env bash
# AN2C media DRIVE (alpha, author 2026-12-23): lets Fenix's PC see /srv/an2c-media as a Windows drive (M:) over SFTP.
# Run as root on AN2C-MAIL-MEDIA:  bash -s <commit> '<ssh-ed25519 public key>'
# Makes user "mediadrive": file access only (SFTP), no shell, only that one PC key. Full read/write in /srv/an2c-media.
# Files it makes stay group "media" and group-writable, so AMES MEDIA (mediaadm) can still move and rate them.
set -euo pipefail
M=/srv/an2c-media
[ -d "$M" ] || { echo "STOP: no $M"; exit 1; }
getent group media >/dev/null || { echo "STOP: no media group"; exit 1; }
PUB="${2:-}"
case "$PUB" in ssh-ed25519\ *) ;; *) echo "STOP: no PC key given"; exit 1;; esac
SFTP=/usr/lib/openssh/sftp-server; [ -x "$SFTP" ] || SFTP=$(command -v sftp-server || true)
[ -n "$SFTP" ] && [ -x "$SFTP" ] || { echo "STOP: sftp-server not found"; exit 1; }
id mediadrive >/dev/null 2>&1 || useradd -r -m -d /var/lib/mediadrive -s /bin/sh -G media mediadrive
usermod -aG media mediadrive; passwd -l mediadrive >/dev/null
install -d -o mediadrive -g mediadrive -m 700 /var/lib/mediadrive/.ssh
echo "restrict,command=\"$SFTP -u 0002\" $PUB" > /var/lib/mediadrive/.ssh/authorized_keys
chown mediadrive:mediadrive /var/lib/mediadrive/.ssh/authorized_keys; chmod 600 /var/lib/mediadrive/.ssh/authorized_keys
chgrp -R media "$M"; chmod -R g+rwX "$M"; find "$M" -type d -exec chmod g+s {} +
install -d -g media -m 2775 "$M/_to_delete"
if sshd -T 2>/dev/null | grep -qi '^allowusers'; then echo "NOTE: sshd has AllowUsers - add mediadrive there"; fi
su -s /bin/sh mediadrive -c "test -w '$M/sfw' && ls '$M' >/dev/null" && echo "OK  mediadrive can read and write $M" || echo "PROBLEM: mediadrive cannot write $M"
echo "DONE - server side of the media drive is ready."
