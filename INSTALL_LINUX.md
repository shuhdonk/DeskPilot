# DeskPilot — Linux install

Source install. About five minutes.

Verified on CachyOS with Python 3.14.10.

---

# Debian / Ubuntu

## Step 1 · Install the packages

```bash
sudo apt install -y git python3 python3-venv python3-tk
```

## Step 2 · Get the files

Download the archive and unzip it:

```bash
cd ~
curl -L -o deskpilot.zip https://github.com/shuhdonk/DeskPilot/archive/refs/heads/main.zip
unzip deskpilot.zip
mv DeskPilot-main deskpilot
cd deskpilot
```

Prefer git? `git clone https://github.com/shuhdonk/DeskPilot.git ~/deskpilot && cd ~/deskpilot`
does the same thing.

## Step 3 · Create the virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Your prompt now starts with `(.venv)`.

## Step 4 · Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

A few hundred MB, including the Qt browser engine. Takes a minute or two.

## Step 5 · Start it

```bash
python3 web_main.py
```

## Step 6 · Connect a model

Click **Settings → Connection**.

| Field | Value |
|---|---|
| Server URL | `http://localhost:8080/v1` |
| API key | blank for a local server |

Click **Test Connection**, pick a **Model**, then **Save**.

Model on another machine? Use its address, e.g. `http://192.168.1.30:8083/v1`.

## Step 7 · Done

Type a message and press Enter.

---

# Fedora

## Step 1 · Install the packages

```bash
sudo dnf install -y git python3 python3-tkinter
```

## Step 2 · Get the files

Download the archive and unzip it:

```bash
cd ~
curl -L -o deskpilot.zip https://github.com/shuhdonk/DeskPilot/archive/refs/heads/main.zip
unzip deskpilot.zip
mv DeskPilot-main deskpilot
cd deskpilot
```

Prefer git? `git clone https://github.com/shuhdonk/DeskPilot.git ~/deskpilot && cd ~/deskpilot`
does the same thing.

## Step 3 · Create the virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

## Step 4 · Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Step 5 · Start it

```bash
python3 web_main.py
```

## Step 6 · Connect a model

Click **Settings → Connection**. Enter your server URL, click **Test Connection**, pick a
**Model**, then **Save**.

## Step 7 · Done

Type a message and press Enter.

---

# Arch / CachyOS

Two differences from the distros above: the venv is **required** (Arch blocks system-wide
`pip install`), and fish users need a different activation line.

## Step 1 · Install the packages

```bash
sudo pacman -S --needed git python tk
```

## Step 2 · Get the files

Download the archive and unzip it:

```bash
cd ~
curl -L -o deskpilot.zip https://github.com/shuhdonk/DeskPilot/archive/refs/heads/main.zip
unzip deskpilot.zip
mv DeskPilot-main deskpilot
cd deskpilot
```

Prefer git? `git clone https://github.com/shuhdonk/DeskPilot.git ~/deskpilot && cd ~/deskpilot`
does the same thing.

## Step 3 · Create the virtual environment

```bash
python3 -m venv .venv
```

## Step 4 · Activate it — pick your shell

**bash / zsh:**

```bash
source .venv/bin/activate
```

**fish:**

```fish
source .venv/bin/activate.fish
```

Your prompt now starts with `(.venv)`. Run this line again in every new terminal.

## Step 5 · Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Step 6 · Start it

```bash
python3 web_main.py
```

## Step 7 · Connect a model

Click **Settings → Connection**.

| Field | Value |
|---|---|
| Server URL | `http://localhost:8080/v1` |
| API key | blank for a local server |

Click **Test Connection**, pick a **Model**, then **Save**.

## Step 8 · Done

Type a message and press Enter.

### App menu shortcut

```bash
mkdir -p ~/.local/share/applications
```

```bash
printf '[Desktop Entry]\nType=Application\nName=DeskPilot\nExec=sh -c "cd $HOME/deskpilot && . .venv/bin/activate && exec python3 web_main.py"\nTerminal=false\nCategories=Utility;Development;\n' > ~/.local/share/applications/deskpilot.desktop
```

Log out and back in. DeskPilot appears in your application menu.

---

# Starting it again later

```bash
cd ~/deskpilot
source .venv/bin/activate
python3 web_main.py
```

Fish: swap `activate` for `activate.fish`.

---

# Where your data lives

DeskPilot normally stores your profile in `$XDG_DATA_HOME/DeskpilotWeb` or `~/.local/share/DeskpilotWeb`. Older profiles may use `~/DeskpilotWeb`.

| File | Contents |
|---|---|
| `deskpilot_chats.sqlite3` | conversations |
| `deskpilot_chats.json` | chat history mirror |
| `deskpilot_settings.json` | settings, including API keys |
| `SYSTEMPROMPT.md` | instructions sent with every request |
| `generated_images/` | images the app created |
| `backups/` | automatic backups of the two JSON files |

Close DeskPilot and back up the entire profile before removing any data. Removing the application folder leaves the separate profile in place.

---

# Optional extras

Not needed. Each unlocks one feature.

## Voice output

About 115 MB of models:

```bash
mkdir -p ~/deskpilot/kokoro_models
curl -L -o ~/deskpilot/kokoro_models/kokoro-v1.0.int8.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
curl -L -o ~/deskpilot/kokoro_models/voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

You want files of 88M and 27M. Check with `ls -lh ~/deskpilot/kokoro_models`.

## Voice input on an NVIDIA GPU

CPU dictation works out of the box. A GPU is faster and more accurate:

```bash
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

Both packages, not just the first. Without cuDNN the app falls back to an online service and
your speech leaves the machine.

Verify it loaded:

```bash
python -c "import ctypes,glob,os; p=glob.glob(os.path.expanduser('~/deskpilot/.venv/lib/python3.*/site-packages/nvidia/cudnn/lib/libcudnn.so.9')); print('found' if p else 'MISSING'); p and ctypes.CDLL(p[0])"
```

## Node.js

Only needed for MCP servers launched with `npx`.

```bash
sudo pacman -S nodejs        # Arch
sudo apt install nodejs      # Debian / Ubuntu
sudo dnf install nodejs      # Fedora
```

## Subagents

**Settings → Subagents** adds a second model endpoint. **Settings → Team** saves reusable
agent roles. Read-and-report agents work on Linux. Agents that edit code are still
Windows-only and will report `READ-ONLY`.

---

# Troubleshooting

| Problem | Fix |
|---|---|
| `No module named 'tkinter'` | `sudo pacman -S tk` / `sudo apt install python3-tk` / `sudo dnf install python3-tkinter` |
| `No module named 'webview'` | `pip install "pywebview[qt]"` |
| `ModuleNotFoundError` on anything | venv not active — `source .venv/bin/activate` |
| `externally-managed-environment` | You skipped the venv. See your distro's venv step. |
| `No such file: requirements.txt` | Run the commands from inside `~/deskpilot` |
| `No models found` | URL must end in `/v1`, and the server must be running |
| `Cannot connect to server` | `curl http://<ip>:<port>/v1/models` to test it directly |
| `pip` cannot find a PyQt6 wheel | Your Python is too new. Install 3.12 and rebuild the venv. |
| Replies cut off | Raise **Max tokens** in Settings |
| Slow first response | Normal — the model re-reads the whole chat each turn |

---

# Developers

The classic Tk interface is still there and shares the same engine:

```bash
python3 deskpilot.py
```

Useful for working out whether a problem is in the app or in the web shell.

Building the Windows installer requires Windows, Python 3.12 and Inno Setup 6:

```bash
cd installer
py -3.12 build_installer.py --web
```

## Dialog recovery on KDE Plasma and other Linux desktops

Run `sh install.sh` in the extracted release folder to add dbus-next to the
virtual environment. For a source checkout, update the virtual environment
with `python -m pip install -r requirements.txt`. Start DeskPilot from the
desktop session. Open **Inspector > Activity > Dialog recovery > Configure**
and select **Check accessibility**. The check reads the AT-SPI registry.
It does not interact with an application or send data to the model.

Wayland and X11 use the same AT-SPI service. If the check fails, verify the
desktop accessibility service is available (at-spi2-core on Debian/Ubuntu
or Fedora, at-spi2-core on Arch-based systems) and log back into Plasma.
Accessibility support varies by application. A connected registry does
not guarantee that an individual program exposes its dialogs.

Monitor is the default. Automatic and AI Adaptive can acknowledge recognized
English errors with a single enabled OK button. The model can decline an
acknowledgement. It cannot select another button. Other visible dialogs in
the monitored command session can leave the main shell command waiting in
Activity so other work can proceed. A window opened in a separate session,
a terminal prompt or a custom dialog may be invisible to the monitor.
Linux recovery does not capture the desktop or provide image previews.

For a live test, run `.venv/bin/python check_linux_dialog.py` from the
extracted folder in your desktop terminal. Leave the test dialogs alone.
The test checks a harmless error and an overwrite question that affects no
files. It reports both results and closes only its own test processes.


## Optional ChatGPT plan connection

Install the system secret-tool utility and unlock a Secret Service wallet for
your desktop session. On CachyOS or Arch install libsecret. On Debian or
Ubuntu install libsecret-tools. Run sh install.sh again after updating.
DeskPilot keeps ChatGPT credentials separate from exported settings.
If secure storage is unavailable, sign-in stays off.

Open Settings > Connections > Continue with ChatGPT. Allow plan use for
DeskPilot in your browser. In https://chatgpt.com/settings/usage open App
limits, select DeskPilot, choose your weekly limit, then save. Leave
app credit use and automatic reload off. Enable plan use, save a model, then
choose Use. Select Manage usage to see account usage. ChatGPT enforces the
limit. DeskPilot cannot set or read it. A separate device registration may
have its own limit. All roles on one registration share its limit.

A usage-limit error pauses this connection across roles. Check Manage usage
before enabling it again. No automatic switch to a paid API is allowed.
