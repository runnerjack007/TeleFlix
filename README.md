# 🎬 TeleFlix

> **Your private Telegram channels, transformed into a fast Netflix-style streaming theater.**  
> Built with **Python 3.12+**, **Telethon**, **FastAPI**, **Uvicorn**, **FFmpeg**, and **Pydantic** — stream movies and videos from private channels, groups, personal chats, and Saved Messages **without downloading full files**.

---

## ✨ Key Features

- 🍎 **Native macOS Desktop App (`TeleFlix.app`):**
  - Double-click to automatically start the local server (`http://127.0.0.1:8000`) and launch TeleFlix in a sleek dark macOS window with full-screen support.
  - Quitting the app (`Cmd + Q` or `✕`) automatically stops the background server.
- ⚡ **Fast MTProto Streaming Engine:**
  - HTTP `Range` (`206 Partial Content`) streaming via Telethon `iter_download` with 4 KiB-aligned offsets and automatic `file_reference` refresh.
  - **In-memory header/tail LRU cache** + **async read-ahead buffer** + fast native decryption (optional **`cryptg`**, or Python's built-in OpenSSL automatically on Windows) for instant startup and snappy seeking in both browser and VLC.
- 🎧 **Built-In Player with Multi-Audio, Subtitles & Resume:**
  - Direct playback for `.mp4` / `.mov`, and **on-demand FFmpeg HLS** for `.mkv` files with surround audio (`EAC3`, `DD+5.1`, `DTS`, `AC3`).
  - Hardware-accelerated encoding auto-detection (**Apple VideoToolbox** on macOS; **NVIDIA NVENC / Intel QSV / AMD AMF** on Windows with fast `libx264` fallback).
  - Switch **Audio languages** and **Text Subtitles (CC)** live inside the player — selected tracks and watch position (**Continue Watching / Resume**) are saved per movie.
- 🖼️ **Rich Posters & Previews:**
  - Automatically pulls **TMDB** posters, backdrops, ratings, descriptions, and genre rows (optional API key), **adjacent Telegram poster photos**, Telegram thumbnails, or **FFmpeg frame extraction**.
- 📱 **Same-Wi-Fi iPhone / Android PWA & External Players:**
  - Install TeleFlix directly onto your **iPhone or Android Home Screen** over local Wi-Fi (with automatic macOS `.local` Bonjour discovery so IP changes won't break your icon).
  - One-click **Open in VLC** (macOS, Windows, iOS, Android), **MX Player** (Android), **Copy Stream URL**, or **`.M3U` playlist** download.
- ⚙️ **One-Time Setup & Live Channel Switching:**
  - Sign in once with Telegram (API ID, API Hash, Phone, OTP, and optional 2FA) — sessions stay persisted securely in `data/sessions/`.
  - Add, switch, or remove source channels anytime under **⚙ Channels**, and your local SQLite library (`data/hub.db`) updates automatically.

---

## 📋 Before You Install

1. 💻 **OS:** macOS 13+ (Apple Silicon or Intel) **or** Windows 10 / 11 (with PowerShell & `winget`).
2. 🔑 **Telegram API Credentials:** Free from **[my.telegram.org/apps](https://my.telegram.org/apps)** (*API ID* and *API Hash*).
3. 🎞️ *(Optional)* **TMDB API Key:** Free from **[themoviedb.org/settings/api](https://www.themoviedb.org/settings/api)** for movie posters, backdrops, ratings, and genre rows.
4. 🟠 *(Optional)* **[VLC Media Player](https://www.videolan.org/vlc/):** Only needed for the **Open in VLC** button (for Blu-ray PGS image subtitles or external playback).

---

## 🍎 Installation (macOS)

### Option 1: One-Command Install (Recommended)

Open **Terminal** (`Cmd + Space` → `Terminal`) and run:

```bash
curl -fsSL https://raw.githubusercontent.com/iHacker777/TeleFlix/main/install.sh | bash
```

**What this does automatically:**
1. Clones `TeleFlix` into `~/TeleFlix`.
2. Checks Xcode Command Line Tools (`swiftc`) and Homebrew.
3. Installs **Python 3.13** and **FFmpeg** (if missing).
4. Creates `.venv`, installs dependencies (plus best-effort `cryptg`), and creates `.env`.
5. Builds **`TeleFlix.app`**, installs it into `/Applications/TeleFlix.app`, and launches it.

> 🌐 **Prefer opening in Chrome/Safari instead of the Mac app window?**
> ```bash
> curl -fsSL https://raw.githubusercontent.com/iHacker777/TeleFlix/main/install.sh | bash -s -- --web
> ```

### Option 2: From a Cloned / Downloaded Repo

```bash
git clone https://github.com/iHacker777/TeleFlix.git ~/TeleFlix
cd ~/TeleFlix
./install.sh
```
Or simply **double-click `Install TeleFlix.command`** in Finder.

### Option 3: Manual Step-by-Step Setup

```bash
git clone https://github.com/iHacker777/TeleFlix.git ~/TeleFlix
cd ~/TeleFlix

# 1. Install Python 3.13 and FFmpeg (if not already installed)
brew install python@3.13 ffmpeg

# 2. Create virtual environment and install TeleFlix
/opt/homebrew/bin/python3.13 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[fast]"

# 3. Create environment config
cp .env.example .env

# 4. Build & install TeleFlix.app (or run uvicorn directly)
chmod +x macos/build_app.sh
./macos/build_app.sh
cp -R TeleFlix.app /Applications/TeleFlix.app
open /Applications/TeleFlix.app
```

To run the web server manually without the Mac app:
```bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Then open `http://127.0.0.1:8000`.

---

## 🪟 Installation (Windows 10 / 11)

### Option 1: One-Line PowerShell Install (Recommended)

Open **PowerShell** (Start → type `PowerShell`) and run:

```powershell
irm https://raw.githubusercontent.com/iHacker777/TeleFlix/main/install.ps1 | iex
```

**What this does automatically:**
1. Installs **Git**, **Python 3.13**, and **FFmpeg** via `winget` (if missing).
2. Clones `TeleFlix` into `%USERPROFILE%\TeleFlix`.
3. Creates `.venv`, installs dependencies (plus prebuilt `cryptg` wheel when available; skipped when Smart App Control is on, since Windows would block it), and creates `.env`.
4. Adds **TeleFlix** to the Start menu and desktop, then starts it and opens it in its own window.

> ▶️ **Next time you want to launch TeleFlix on Windows:** Open **TeleFlix** from the Start menu or the desktop shortcut (or double-click **`Start TeleFlix.bat`** inside `%USERPROFILE%\TeleFlix`).
> - It starts the server in a minimized **TeleFlix server** window if it isn't already running. Close that window to stop TeleFlix.
> - TeleFlix opens in its own window when your default browser is Chrome, Edge, or Brave, and in a new tab in other browsers.
> - There's no `.exe` to download. TeleFlix runs on Python's own signed launchers, so Windows **Smart App Control** allows it.

### Option 2: Manual Setup on Windows

```powershell
# 1. Install Git, Python 3.13, and FFmpeg (restart PowerShell afterward if newly installed)
winget install Git.Git Python.Python.3.13 Gyan.FFmpeg

# 2. Clone the repository
git clone https://github.com/iHacker777/TeleFlix.git $HOME\TeleFlix
cd $HOME\TeleFlix

# 3. Create virtual environment and install TeleFlix
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e .

# 4. Create environment config
copy .env.example .env

# 5. Start TeleFlix
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Then open `http://127.0.0.1:8000` in your browser (or double-click **`Start TeleFlix.bat`**).

> Start the server with `python.exe -m uvicorn` rather than `.venv\Scripts\uvicorn.exe`: Smart App Control blocks the unsigned `uvicorn.exe` that pip creates.

---

## 🚀 First-Time Setup Guide

1. 🔐 **Sign in to Telegram:**
   - Enter your **API ID**, **API Hash**, and **Phone Number** (international format, e.g. `+15551234567`).
   - Enter the Telegram verification **OTP code** (and your **Two-Step Verification password** if enabled).
   - Your session is saved locally in `data/sessions/` (`0600` permissions), so you won't be asked for OTP again on restart.
2. 📺 **Choose Your Sources:**
   - Select the private Telegram channels, groups, personal chats, or Saved Messages containing your videos, then click **Build My TeleFlix**.
3. 🎨 **Add Posters (Optional):**
   - Click **⚙ Channels** in the top bar, paste your **TMDB API Key** (v3 key or v4 Read Access Token), and click **Apply Key** (or set `TMDB_API_KEY=` in `.env`).

---

## 📱 Using TeleFlix as an iPhone / Android App (Same Wi-Fi)

1. Keep **`TeleFlix.app`** (Mac) or the **TeleFlix server** window (Windows) running.
2. Open **⚙ Channels** inside TeleFlix and copy the URL shown under **Phone / iPhone PWA App (Same Wi-Fi)**:
   - 🍎 **On macOS:** TeleFlix automatically detects your Bonjour `.local` link (e.g. `http://Your-Mac.local:8000`), which keeps working even if your Wi-Fi IP changes! *(Tip: you can also press **`Cmd + L`** inside `TeleFlix.app`.)*
   - 🪟 **On Windows:** Use the detected `http://192.168.x.x:8000` LAN IP shown in **⚙ Channels** (or check `ipconfig`).
3. Open that link on your phone while on the same Wi-Fi:
   - **iPhone (Safari):** Tap **Share → Add to Home Screen** to install TeleFlix as a full-screen standalone Home Screen app.
   - **Android (Chrome):** Tap **⋮ → Add to Home screen / Install app**.
   - Play directly inside the app (native HLS works on iOS Safari) or tap **Open in VLC** / **Open in Player / MX**.

---

## 🔄 Updating TeleFlix

Your Telegram session, watch progress, watchlist, and `.env` live inside `data/` and `.env` (both git-ignored), so updating keeps everything intact:

- 🍎 **macOS:**
  ```bash
  cd ~/TeleFlix && git pull && ./install.sh
  ```
- 🪟 **Windows (PowerShell — close the "TeleFlix server" window first):**
  ```powershell
  cd $HOME\TeleFlix; git pull; .\install.ps1
  ```

---

## 🛠️ Troubleshooting

- **⚠️ "Xcode Command Line Tools" popup appears on a new Mac:**  
  Click **Install**, wait for it to finish, then re-run the install command.
- **🛡️ macOS says `"TeleFlix.app" cannot be opened` / developer cannot be verified:**  
  Right-click `/Applications/TeleFlix.app` → **Open** → **Open** (only needed once).
- **📜 Windows PowerShell says running scripts is disabled (`ExecutionPolicy`):**  
  Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` in PowerShell, or double-click **`Start TeleFlix.bat`**.
- **🛡️ Windows Security says "Part of this app has been blocked" (`uvicorn.exe`, `cryptg…pyd`, or `rustc.exe`):**  
  Smart App Control blocks unsigned code, and TeleFlix needs none of these files:
  - `uvicorn.exe`: start TeleFlix from its Start menu shortcut or **`Start TeleFlix.bat`**, or run `.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000`.
  - `cryptg…pyd`: run `.venv\Scripts\python.exe -m pip uninstall cryptg`, and TeleFlix will use Python's built-in OpenSSL instead. The server log then shows `Telegram decryption backend: OpenSSL …`.
  - `rustc.exe`: pip checks for a Rust compiler during installs. It's harmless, and `install.ps1` hides Rust from pip when Smart App Control is on.
- **📶 Phone cannot reach TeleFlix over Wi-Fi:**  
  Ensure both devices are on the same Wi-Fi network, allow Python/`uvicorn` through **macOS Firewall** (*System Settings → Network → Firewall*) or **Windows Defender Firewall** (*Private network*), and allow **Local Network** permission on iPhone Safari when prompted.
- **📄 Logs (macOS):**  
  Server logs are saved at `~/TeleFlix/data/server.log`.
- **📄 Logs (Windows):**  
  Server output appears in the **TeleFlix server** window in the taskbar. If TeleFlix fails to start, that window stays open and shows the error.

---

## 🧪 Running Tests

```bash
cd ~/TeleFlix
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -v
```
