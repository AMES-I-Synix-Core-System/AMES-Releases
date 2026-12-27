#!/bin/bash
# MSH build server on FENIX-STORAGE: add Android builds (author 2026-12-27 15:56: "I want the phone and the desktop stand alone
# to be updated too"). One paste, as root. Adds Java 21 + the Android SDK for the user "builder", and teaches the build runner
# a second kind of job: a folder with MSH_JOB_KIND = android builds an Android app (unsigned APK). Windows jobs work as before.
# Running this accepts Google's Android SDK licence for this server (needed to build any Android app).
# The Android signing key is NEVER here - the APK comes out unsigned, Claude signs it when publishing.
set -euo pipefail
say() { echo; echo "== $* =="; }
SDK=/opt/android-sdk; JDK=/opt/jdk-21; L="/srv/mimir/05 BUILD LOGS"

say "1/4 Java 21"
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -qq unzip >/dev/null
if ! [ -x "$JDK/bin/java" ]; then
  if apt-get install -y -qq openjdk-21-jdk-headless >/dev/null 2>&1; then
    ln -sfn "$(dirname "$(dirname "$(readlink -f "$(command -v javac)")")")" "$JDK"
  else
    mkdir -p "$JDK"
    curl -4 --max-time 600 -fsSL "https://api.adoptium.net/v3/binary/latest/21/ga/linux/x64/jdk/hotspot/normal/eclipse" | tar -xz -C "$JDK" --strip-components=1
  fi
fi
"$JDK/bin/java" -version 2>&1 | head -1

say "2/4 Android SDK (a few minutes)"
install -d -m 755 -o builder -g builder "$SDK"
if ! [ -x "$SDK/cmdline-tools/latest/bin/sdkmanager" ]; then
  T=$(mktemp -d); curl -4 --max-time 600 -fsSL -o "$T/c.zip" https://dl.google.com/android/repository/commandlinetools-linux-13114758_latest.zip
  unzip -q "$T/c.zip" -d "$T"; mkdir -p "$SDK/cmdline-tools"; rm -rf "$SDK/cmdline-tools/latest"; mv "$T/cmdline-tools" "$SDK/cmdline-tools/latest"
  rm -rf "$T"; chown -R builder:builder "$SDK"
fi
sudo -u builder -H env JAVA_HOME="$JDK" bash -c "
  set -e
  yes | $SDK/cmdline-tools/latest/bin/sdkmanager --sdk_root=$SDK --licenses >/dev/null 2>&1 || true
  $SDK/cmdline-tools/latest/bin/sdkmanager --sdk_root=$SDK 'platform-tools' 'platforms;android-35' 'build-tools;35.0.0' >/dev/null
  mkdir -p ~/.gradle; grep -q jvmargs ~/.gradle/gradle.properties 2>/dev/null || echo 'org.gradle.jvmargs=-Xmx2g' >> ~/.gradle/gradle.properties
  echo \"   SDK: \$(ls $SDK/platforms) / \$(ls $SDK/build-tools)\"
"

say "3/4 Build runner (Windows + Android jobs)"
cp -p /usr/local/sbin/msh-build "/usr/local/sbin/msh-build.before-android.$(date +%Y%m%d%H%M%S)"
cat > /usr/local/sbin/msh-build <<'EOF'
#!/bin/bash
# Runs every waiting job in Mimir "04 BUILDS/queue" (one at a time). Started by msh-build.path; also by hand: msh-build
# A job with MSH_JOB_KIND = android builds an Android app (unsigned APK, name from MSH_APK_NAME); any other job builds AMES for Windows.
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
    if [ "$(cat MSH_JOB_KIND 2>/dev/null)" = "android" ]; then
      export JAVA_HOME=/opt/jdk-21 ANDROID_HOME=/opt/android-sdk ANDROID_SDK_ROOT=/opt/android-sdk
      export PATH="$JAVA_HOME/bin:$PATH"
      npm install --no-audit --no-fund
      npx cap add android
      npx cap sync android
      [ -x ./mshjob.sh ] && ./mshjob.sh
      cd android && ./gradlew --no-daemon assembleRelease && cd ..
      exe="$w/android/app/build/outputs/apk/release/app-release-unsigned.apk"
      name="$(cat MSH_APK_NAME 2>/dev/null || echo app-release-unsigned.apk)"
      cp "$exe" "$w/$name"; exe="$w/$name"
    else
      export CARGO_TARGET_DIR=/srv/build/target    # shared: rebuilds take minutes, not the full first build
      npm install --no-audit --no-fund
      npx tauri icon src-tauri/app-icon.png >/dev/null
      npx tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis
      exe=$(ls -t /srv/build/target/x86_64-pc-windows-msvc/release/bundle/nsis/*.exe | head -1)
    fi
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
bash -n /usr/local/sbin/msh-build

say "4/4 Check"
systemctl is-active msh-build.path
sudo -u builder -H bash -lc "/opt/jdk-21/bin/java -version 2>&1 | head -1; ls /opt/android-sdk/platforms /opt/android-sdk/build-tools"
echo "ANDROID BUILDS READY" | tee "$L/android_setup_ok.txt"
