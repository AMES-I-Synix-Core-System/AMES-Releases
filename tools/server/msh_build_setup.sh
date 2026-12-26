#!/bin/bash
# MSH build server on FENIX-STORAGE (author 2026-12-25 22:01: "put it on my VPS"). One paste, as root, one time.
# Builds the AMES Windows installer (NSIS .exe) on Linux - no GitHub Actions, no GitHub key on this server.
#   How it works: Claude uploads the source (through A3) into Mimir Vault "04 BUILDS/queue/<job>/", then a small
#   "<job>.go" file. The build service sees it, builds as the user "builder" (no access to S:), and puts the
#   installer in "04 BUILDS/out/<job>/" (split in parts A3 can read) with a sha256, log in "05 BUILD LOGS".
#   Nothing is ever deleted: finished jobs move to "_to_delete/<date>/" only when Claude moves them.
#   The update signing key is NEVER here - the installer comes out unsigned, Claude signs it when publishing.
set -euo pipefail
say() { echo; echo "== $* =="; }
M=/srv/mimir; Q="$M/04 BUILDS/queue"; O="$M/04 BUILDS/out"; L="$M/05 BUILD LOGS"

say "1/6 Tools (a few minutes)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq build-essential clang lld llvm nsis git curl ca-certificates pkg-config jq \
  libwebkit2gtk-4.1-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev >/dev/null
if ! [ -x /usr/bin/npm ] || [ "$(/usr/bin/node -v | cut -c2-3)" -lt 22 ]; then
  curl -4 --max-time 120 -fsSL https://deb.nodesource.com/setup_22.x | bash - >/dev/null
  apt-get install -y -qq nodejs >/dev/null
fi
echo "   node $(node -v)"

say "2/6 Builder user (no S: access)"
id builder >/dev/null 2>&1 || useradd -m -s /bin/bash builder
usermod -aG mimir builder
chmod 700 /home/fenix/storage 2>/dev/null || true
install -d -m 2775 -o a3 -g mimir "$Q" "$O" "$L"
install -d -m 755 -o builder -g builder /srv/build
ln -sfn "$Q" /srv/build-queue          # no spaces for systemd

say "3/6 Rust + Windows cross tools (10-20 minutes the first time)"
sudo -u builder -H bash -lc '
  set -e
  [ -x ~/.cargo/bin/rustup ] || curl -4 --max-time 300 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal >/dev/null
  . ~/.cargo/env
  rustup target add x86_64-pc-windows-msvc >/dev/null
  command -v cargo-xwin >/dev/null || cargo install --locked cargo-xwin >/dev/null 2>&1
  echo "   $(rustc --version) / cargo-xwin $(cargo xwin --version 2>/dev/null | head -1)"
'

say "4/6 Build runner"
cat > /usr/local/sbin/msh-build <<'EOF'
#!/bin/bash
# Runs every waiting job in Mimir "04 BUILDS/queue" (one at a time). Started by msh-build.path; also by hand: msh-build
set -u
M=/srv/mimir; Q="$M/04 BUILDS/queue"; O="$M/04 BUILDS/out"; L="$M/05 BUILD LOGS"
exec 9>/run/msh-build.lock; flock -n 9 || exit 0
for go in "$Q"/*.go; do
  [ -e "$go" ] || break
  job=$(basename "$go" .go)
  case "$job" in *[!A-Za-z0-9._-]*|"") mv "$go" "$go.bad"; continue;; esac
  src="$Q/$job"; out="$O/$job"; log="$L/$job.log"
  mv "$go" "$go.taken"
  install -d -m 2775 -o builder -g mimir "$out"
  echo '{"state":"building","job":"'"$job"'","started":"'"$(date -Is)"'"}' > "$out/status.json"
  chown builder:mimir "$out/status.json"
  sudo -u builder -H bash -lc '
    set -eo pipefail
    . ~/.cargo/env
    job="$1"; src="$2"; out="$3"
    echo "== $job  $(date -Is)"
    cd "$src"
    [ "$(cat $(ls src.tgz.part* | sort) | sha256sum | cut -d" " -f1)" = "$(cut -d" " -f1 src.sha256)" ] || { echo "source check FAILED"; exit 1; }
    w="/srv/build/$job"; rm -rf "$w"; mkdir -p "$w"
    cat $(ls src.tgz.part* | sort) | tar -xz -C "$w"
    cd "$w"
    export CARGO_TARGET_DIR=/srv/build/target    # shared: rebuilds take minutes, not the full first build
    npm install --no-audit --no-fund
    npx tauri icon src-tauri/app-icon.png >/dev/null
    npx tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis
    exe=$(ls -t /srv/build/target/x86_64-pc-windows-msvc/release/bundle/nsis/*.exe | head -1)
    name=$(basename "$exe")
    cd "$out"
    split -b 15M -d -a 2 "$exe" "installer.part"
    sha256sum "$exe" | awk -v n="$name" "{print \$1\"  \"n}" > installer.sha256
    echo "{\"state\":\"done\",\"job\":\"$job\",\"file\":\"$name\",\"bytes\":$(stat -c %s "$exe"),\"finished\":\"$(date -Is)\"}" > status.json
    echo "== done: $name"
  ' _ "$job" "$src" "$out" > "$log" 2>&1 \
    || echo '{"state":"failed","job":"'"$job"'","finished":"'"$(date -Is)"'","log":"05 BUILD LOGS/'"$job"'.log"}' > "$out/status.json"
  chown builder:mimir "$out/status.json" "$log" 2>/dev/null; chmod 664 "$log" 2>/dev/null
  mv "$go.taken" "$go.done"
done
EOF
chmod 755 /usr/local/sbin/msh-build

say "5/6 Service (starts when a job is put in the queue, and after every reboot)"
cat > /etc/systemd/system/msh-build.service <<'EOF'
[Unit]
Description=MSH build server - AMES installers from Mimir "04 BUILDS/queue"
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/msh-build
Nice=5
EOF
cat > /etc/systemd/system/msh-build.path <<EOF
[Unit]
Description=Watch the MSH build queue
[Path]
PathExistsGlob=/srv/build-queue/*.go
Unit=msh-build.service
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now msh-build.path >/dev/null

say "6/6 Check"
systemctl is-active msh-build.path
sudo -u builder -H bash -lc '. ~/.cargo/env; rustc --version; cargo xwin --version | head -1; node -v; makensis -VERSION'
echo "BUILD SERVER READY" | tee "$L/setup_ok.txt"
