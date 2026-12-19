# TeleFlix on Android (Termux) Setup Guide

Run the full **TeleFlix** server (`app.main:app`) directly on your Android phone using **Termux** so any phone, tablet, laptop, or Smart TV on your Wi-Fi network can browse and stream your Telegram media library.

---

## 1. Install Termux

> **Important:** Do **not** install Termux from the Google Play Store (that build is deprecated and cannot update packages properly).

1. On your Android phone, install **Termux** from **F-Droid** or the official **Termux GitHub Releases** page (`com.termux`, universal or `arm64-v8a` APK).
2. Open Termux once so it finishes initializing its base environment.
3. Update base packages and install OpenSSH (recommended for transferring files from your Mac):

```bash
pkg update -y && pkg upgrade -y
pkg install -y openssh rsync
```

---

## 2. Install Termux:Widget (For One-Tap Home Screen Shortcuts)

1. Install **Termux:Widget** from the **exact same source** you used for Termux (F-Droid if Termux came from F-Droid, or GitHub Releases if Termux came from GitHub — both apps must share the same signing certificate).
2. *(Optional)* Install **Termux:API** from the same source if you want toast notifications and Wi-Fi info helpers.
3. On Android **Settings → Apps → Termux → Permissions / Display over other apps** (if prompted on newer Android versions), allow Termux:Widget / Termux to launch terminal sessions from the background.

---

## 3. Transfer the TeleFlix Project from Mac to Android

Always keep TeleFlix inside Termux's internal home directory (`~/TeleFlix`), **not** `/sdcard/`.

### Option A: Transfer directly from Mac to Android over Wi-Fi (Recommended)

1. **In Termux on your Android phone**, start the SSH server, set a temporary password, and find your phone's Wi-Fi IP and Termux username:

```bash
passwd
sshd
whoami
ip -4 -o addr show dev wlan0 scope global | awk '{print $4}' | cut -d/ -f1
```

*(Termux SSH listens on port **8022** by default.)*

2. **Before copying `data/`**, **quit `TeleFlix.app` / stop TeleFlix on your Mac** so SQLite (`data/hub.db`, `-wal`, `-shm`) and `data/sessions/telegram_streamer.session` are flushed cleanly.

3. **On your Mac**, pack and copy the project to `~/TeleFlix` on the phone (excluding Mac-only build artifacts and `.venv`, which will be rebuilt natively for Android ARM64):

```bash
cd /Users/mac/Documents/playground/tel_proj

rsync -avz --progress \
  -e "ssh -p 8022" \
  --exclude '.venv/' \
  --exclude 'TeleFlix.app/' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '.DS_Store' \
  --exclude '.pytest_cache/' \
  --exclude 'data/cache/hls/' \
  ./ <TERMUX_USER>@<PHONE_WIFI_IP>:~/TeleFlix/
```

Replace `<TERMUX_USER>` (e.g. `u0_a234`) and `<PHONE_WIFI_IP>` (e.g. `192.168.1.100`) with the values from step 1.

> **Tip — Session Migration Note:**
> - Copying `data/hub.db` (along with `hub.db-wal` and `hub.db-shm` if present), `data/sessions/`, and `.env` preserves your indexed catalog, watch progress, watchlist, and Telegram login.
> - **Do not run the exact same `telegram_streamer.session` on your Mac and Android at the same time.** Simultaneous use of one MTProto session from two hosts can cause Telegram `update_state` conflicts or session revocation (`AuthKeyDuplicatedError`). If you want to keep using TeleFlix on your Mac simultaneously, delete `~/TeleFlix/data/sessions/*` on Android and sign in fresh on Android to create its own session.

### Option B: Clone via Git on Android

If your project is pushed to a repository:

```bash
pkg install -y git
git clone <YOUR_REPO_URL> ~/TeleFlix
```

Then optionally copy `data/` and `.env` from your Mac (after stopping TeleFlix on the Mac):

```bash
scp -P 8022 -r /Users/mac/Documents/playground/tel_proj/data <TERMUX_USER>@<PHONE_WIFI_IP>:~/TeleFlix/
scp -P 8022 /Users/mac/Documents/playground/tel_proj/.env <TERMUX_USER>@<PHONE_WIFI_IP>:~/TeleFlix/.env
```

---

## 4. Run the Installation Script

In Termux on your Android phone:

```bash
cd ~/TeleFlix
chmod +x termux-install.sh termux-start.sh termux-stop.sh termux-restart.sh termux-status.sh
./termux-install.sh
```

What `termux-install.sh` does automatically:
- Verifies you are inside Termux and not in `/sdcard/`.
- Installs missing Termux packages (`python`, `ffmpeg`, `iproute2`, `lsof`, optional `termux-api`) without blindly reinstalling existing ones.
- Verifies Python 3.12+, `ffmpeg`, and `ffprobe`.
- Creates `.venv` and installs Python dependencies from `requirements.txt` (with automatic Android fallback if optional C/Rust extras in `uvicorn[standard]` fail to compile).
- Preserves any existing `.env`, `data/hub.db`, and `data/sessions/` files.
- Installs the Termux:Widget shortcuts into `~/.shortcuts/`.

---

## 5. Persistent Storage Best Practices

- Keep TeleFlix in **`~/TeleFlix`** (`/data/data/com.termux/files/home/TeleFlix`).
- Termux's home directory uses Android's private POSIX filesystem, which supports `chmod 700/600`, executable scripts, Python `.venv` symlinks, and SQLite WAL mode (`data/hub.db`).
- **Never** move `~/TeleFlix`, `.venv`, `data/hub.db`, or `data/sessions/` to `/sdcard/` or `~/storage/shared/`.
- Temporary HLS segments (`data/cache/hls/`) are cleaned automatically on graceful stop (`./termux-stop.sh`) and on startup.

---

## 6. Set Up One-Click Android Home Screen Shortcuts

`termux-install.sh` automatically copies these scripts into `~/.shortcuts/`:

- `TeleFlix Start`
- `TeleFlix Stop`
- `TeleFlix Status`

To verify or reinstall them manually:

```bash
mkdir -p ~/.shortcuts ~/.config/teleflix
printf '%s\n' "$HOME/TeleFlix" > ~/.config/teleflix/project_dir
cp ~/TeleFlix/termux-shortcuts/* ~/.shortcuts/
chmod 700 ~/.shortcuts/"TeleFlix Start" ~/.shortcuts/"TeleFlix Stop" ~/.shortcuts/"TeleFlix Status"
```

### Add the Widget to Your Android Home Screen
1. Long-press an empty space on your Android Home Screen → tap **Widgets**.
2. Find **Termux:Widget** and drag either:
   - The **Termux:Widget** list widget (shows Start / Stop / Status together), or
   - Individual **Termux Shortcut** 1×1 icons for **TeleFlix Start** and **TeleFlix Stop**.
3. Tap **TeleFlix Start** anytime — it starts the server in the background, acquires a wake lock, displays your Wi-Fi URL (`http://192.168.x.x:8000`), and keeps running after you close the terminal window.

---

## 7. Start, Stop, Restart, and Status Commands

Run from `~/TeleFlix` inside Termux:

```bash
cd ~/TeleFlix

# Start the server (binds 0.0.0.0:8000, prevents duplicate instances)
./termux-start.sh

# Check running state, PID, Wi-Fi IP, FFmpeg, DB, and session status
./termux-status.sh

# Safely restart the server
./termux-restart.sh

# Stop only TeleFlix cleanly and release wake lock
./termux-stop.sh
```

View live server logs:

```bash
tail -f ~/TeleFlix/data/server.log
```

---

## 8. Access TeleFlix from Other Devices on the Same Wi-Fi

1. Connect your Android phone and your other device (laptop, Smart TV, tablet, iPhone) to the **same Wi-Fi network**.
2. Tap **TeleFlix Start** (or run `./termux-status.sh`) and note the **Wi-Fi URL**, for example:

   ```text
   http://192.168.1.100:8000
   ```

3. Open that URL in any browser on the other device:
   - **Desktop / Laptop (Chrome, Safari, Firefox):** Play directly in browser, or copy the stream URL / download `.m3u` for VLC.
   - **iPhone / iPad (Safari):** Open `http://192.168.1.100:8000` → **Share → Add to Home Screen** for a full-screen PWA, or tap **Open in VLC**.
   - **Android / Android TV:** Open in Chrome (supports **Add to Home screen**) or tap **Open in VLC** / **Open in Player / MX**.
   - **On the Android host phone itself:** Open `http://127.0.0.1:8000` (or the Wi-Fi URL) in Chrome.

*(Optional security tip: set `STREAM_TOKEN=your_secret_token` in `~/TeleFlix/.env` and restart if you want stream/HLS URLs to require a token on untrusted shared Wi-Fi networks.)*

---

## 9. Troubleshooting Common Errors

- **`uvicorn[standard]` or `cryptography` fails to compile during install:**
  Run `pkg install -y python-cryptography` and re-run `./termux-install.sh`. The installer also automatically falls back to pure-Python `uvicorn` if `uvloop`/`watchfiles` fails to build on Android.
- **Port `8000` already in use:**
  Run `./termux-stop.sh` first, or change `PORT=8080` in `~/TeleFlix/.env` and restart.
- **Wi-Fi URL shows wrong IP or no IP:**
  - Make sure Wi-Fi is connected on the phone.
  - Temporarily pause any VPN on the phone if the VPN intercepts local LAN routing, or enable "Allow LAN connections" in your VPN app.
- **`ffmpeg` / `ffprobe` not found:**
  Run `pkg install -y ffmpeg` and restart TeleFlix with `./termux-restart.sh`.
- **HEVC / 10-bit MKV buffers or times out in browser HLS:**
  Termux FFmpeg has no hardware H.264 encoder on Android, so non-H.264 MKVs are software-transcoded with `libx264` on the phone's CPU (whereas H.264 MKVs remux instantly with `-c:v copy`). For 1080p/4K HEVC/x265 MKVs on slower phones, tap **Open in VLC** or **Open in Player / MX** to stream directly over HTTP Range without CPU transcoding.
- **`Permission denied` or SQLite `disk I/O error`:**
  Confirm TeleFlix is located in `~/TeleFlix` (`pwd` starts with `/data/data/com.termux/files/home`), **not** `/sdcard/`.

---

## 10. Keep the Server Alive While Streaming

Android aggressively kills background apps when the screen turns off. Apply these three settings once:

1. **Termux Wake Lock (automatic):**
   `termux-start.sh` automatically calls `termux-wake-lock` (and `termux-stop.sh` calls `termux-wake-unlock`). You will see a persistent Termux notification with **"Acquire wakelock"** while running — do not swipe it away.
2. **Disable Android Battery Optimization for Termux:**
   Go to **Android Settings → Apps → Termux → Battery** and select **Unrestricted** (or **Don't optimize**).
3. **Android 12+ Phantom Process Killer (if Termux/FFmpeg is killed during long streams):**
   In **Developer Options**, look for **"Disable child process restrictions"** (Android 14+) and turn it **ON**, or via ADB from your Mac run:
   ```bash
   adb shell "/system/bin/device_config set_sync_disabled_for_tests persistent"
   adb shell "/system/bin/device_config put activity_manager max_phantom_processes 2147483647"
   ```
4. **Keep Wi-Fi on during sleep:**
   Ensure Wi-Fi does not disconnect when the screen locks, and plug the phone into power if streaming long HLS transcodes.
