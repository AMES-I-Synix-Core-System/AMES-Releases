# AN2C MEDIA drive (alpha, author 2026-12-23) - shows all of MEDIA on the AN2C server as drive M: in File Explorer.
# Same way as S: (rclone + WinFsp). Run in a NORMAL (not admin) PowerShell window.
# Makes its own PC key (no passphrase, so M: can come back at sign-in), tells the server about it once, mounts M:, and
# adds AN2C-MEDIA.cmd to Startup.
$ErrorActionPreference = 'Continue'
$C = '27f5807f5f310fbfdf7be62c785333659ac5e362'
$IP = '135.126.199.138'
$Letter = 'M:'
$ssh = "$env:USERPROFILE\.ssh"
$k = "$ssh\an2c_media_drive"
$adminKey = "$ssh\an2c_mail"
Write-Host ''
Write-Host '== AN2C MEDIA drive ==' -ForegroundColor Cyan
if (!(Test-Path $adminKey)) { Write-Host "STOP: no $adminKey (the AN2C server key)." -ForegroundColor Red; return }

# 1. rclone - the same one S: uses
$rc = (Get-Command rclone -ErrorAction SilentlyContinue).Source
if (!$rc) {
  $st = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\FENIX-STORAGE.cmd"
  if (Test-Path $st) { $m = [regex]::Match((Get-Content $st -Raw), '"?([A-Za-z]:\\[^"\r\n]*?rclone\.exe)"?'); if ($m.Success) { $rc = $m.Groups[1].Value } }
}
if (!$rc) { foreach ($p in @('C:\rclone\rclone.exe', "$env:LOCALAPPDATA\Microsoft\WinGet\Links\rclone.exe", 'C:\Program Files\rclone\rclone.exe')) { if (Test-Path $p) { $rc = $p; break } } }
if (!$rc) { Write-Host 'STOP: could not find rclone.exe (the one S: uses). Take a picture for Claude.' -ForegroundColor Red; return }
Write-Host "rclone: $rc"

# 2. this PC's key for the drive
if (!(Test-Path $k)) {
  Write-Host 'Making a key for the drive...'
  ssh-keygen -t ed25519 -N '""' -C "fenix-media-drive-$env:COMPUTERNAME" -f $k -q
}
if (!(Test-Path "$k.pub")) { Write-Host 'STOP: the key was not made.' -ForegroundColor Red; return }
$pub = (Get-Content "$k.pub" -Raw).Trim()

# 3. the server side (asks for your AN2C key passphrase once)
Write-Host 'Setting up the server side (it may ask for your AN2C key passphrase)...'
$url = "https://raw.githubusercontent.com/AMES-I-Synix-Core-System/AMES-Releases/$C/tools/server/an2c_media_drive_setup.sh"
ssh -i $adminKey "root@$IP" "curl -4 -fsS --max-time 60 $url | bash -s $C '$pub'"

# 4. the rclone remote
& $rc config delete an2cmedia 2>$null | Out-Null
& $rc config create an2cmedia sftp host $IP user mediadrive key_file $k shell_type none md5sum_command none sha1sum_command none disable_hashcheck true | Out-Null
Write-Host 'Checking the connection...'
$ls = & $rc lsd an2cmedia:/srv/an2c-media 2>&1
if ($LASTEXITCODE -ne 0) { Write-Host 'PROBLEM: the drive could not connect:' -ForegroundColor Red; $ls | Select-Object -First 5 | ForEach-Object { Write-Host $_ }; return }
Write-Host 'OK  connected. Folders:' -ForegroundColor Green; $ls | ForEach-Object { Write-Host "   $_" }

# 5. Startup file + mount now
$log = "$env:LOCALAPPDATA\an2c-media.log"
$cmd = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\AN2C-MEDIA.cmd"
$line = "start `"AN2C MEDIA`" /min `"$rc`" mount an2cmedia:/srv/an2c-media $Letter --volname `"AN2C MEDIA`" --network-mode --vfs-cache-mode full --dir-cache-time 30s --log-file `"$log`" --log-level NOTICE"
Set-Content -Path $cmd -Value "@echo off`r`nrem AN2C MEDIA drive (M:) - made 2026-12-23 by Claude`r`n$line" -Encoding ASCII
if (Test-Path "$Letter\") { Write-Host "$Letter is already showing." } else { Start-Process -FilePath $cmd -WindowStyle Minimized; Start-Sleep -Seconds 6 }
if (Test-Path "$Letter\") { Write-Host "DONE  $Letter AN2C MEDIA is in File Explorer. It comes back by itself when you sign in." -ForegroundColor Green; Start-Process explorer.exe "$Letter\" }
else { Write-Host "Not showing yet - wait 10 seconds and look in File Explorer. Log: $log" -ForegroundColor Yellow }
