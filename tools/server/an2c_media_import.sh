#!/usr/bin/env bash
# AN2C media import (2026-12-21) - run as root on AN2C-MAIL-MEDIA.
#   /root/ames_emoji_pack.tar.gz  -> /srv/an2c-media/{sfw,nsfw}/emojis/ames  (AMES emoji pack, 18+ ones behind the wall)
#   /root/n2c_share_export.tar    -> /srv/an2c-media/sfw/{gifs,stx}/users    (the shared GIFs + STX from the chat server)
# Nothing is deleted; files already there are kept.
set -euo pipefail
M=/srv/an2c-media
[ -d "$M" ] || { echo "no $M - make the media tree first"; exit 1; }
EXP=b67ac69f5c4f5415f26051ceefa2d9c1790a05a1ce7f72bdc00853081f89143c
echo "$EXP  /root/ames_emoji_pack.tar.gz" | sha256sum -c
tar -C "$M" -xzf /root/ames_emoji_pack.tar.gz --keep-old-files 2>/dev/null || tar -C "$M" -xzf /root/ames_emoji_pack.tar.gz --skip-old-files
if [ -s /root/n2c_share_export.tar ]; then
  T=$(mktemp -d); tar -C "$T" -xf /root/n2c_share_export.tar
  for k in "$T"/n2c_share_export/*/; do
    [ -d "$k" ] || continue; kind=$(basename "$k"); install -d "$M/sfw/$kind/users"
    cp -n "$k"* "$M/sfw/$kind/users/" 2>/dev/null || true
  done
  rm -rf "$T"
fi
id media >/dev/null 2>&1 && chown -R media:media "$M"
c(){ find "$1" -type f ! -name index.json 2>/dev/null | wc -l; }
printf '   %-34s %s\n' "AMES emojis (SFW)" "$(c $M/sfw/emojis/ames)" "AMES emojis (18+ wall)" "$(c $M/nsfw/emojis/ames)" "Shared GIFs (users)" "$(c $M/sfw/gifs/users)" "Shared STX (users)" "$(c $M/sfw/stx/users)" "Media space used" "$(du -sh $M | cut -f1)" "Disk free" "$(df -h $M | awk 'NR==2{print $4}')"
echo "DONE - media is on AN2C-MAIL-MEDIA."
