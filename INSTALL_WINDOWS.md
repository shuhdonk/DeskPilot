# DeskPilot — Windows install

Installer. About two minutes.

Windows 10 or 11.

---

## Step 1 · Download the installer

Get the latest **`DeskPilot-Setup-{version}.exe`** from the
[releases page](https://github.com/shuhdonk/DeskPilot/releases) — about **175 MB**.

## Step 2 · Run it

Double-click the file.

Windows may warn **"Windows protected your PC"** — click **More info**, then **Run anyway**.
That appears for any unsigned installer.

Click **Install**, then **Finish**. The wizard offers a desktop shortcut and an
auto-start option; both are safe to skip.

No admin rights needed — it installs per-user.

## Step 3 · Open DeskPilot

It opens on its own after installing. Otherwise, launch it from the Start menu.

You'll see a chat list on the left and a box to type in at the bottom. It won't answer yet —
it has no model. That's Step 4.

## Step 4 · Connect a model

To use a supported ChatGPT plan, open **Settings > Connections > Continue with ChatGPT**. Complete sign-in, check your usage limit and select a model.

For an OpenAI-compatible server, follow these steps.

Click **Settings → Connection**.

| Field | Value |
|---|---|
| Server URL | `http://localhost:8080/v1` |
| API key | blank for a local server |

Click **Test Connection**, pick a **Model**, then **Save**.

Model on another machine? Use its address, e.g. `http://192.168.1.30:8083/v1`.

No server of your own? Any OpenAI-compatible endpoint works — OpenRouter, Together, a
llama.cpp or LM Studio box. Put its URL and key in the two fields.

## Step 5 · Done

Type a message and press Enter.

---

## Subagents

Optional. Lets DeskPilot run agents in the background while you keep chatting.

**Settings → Agent team** — set two folders:

| Setting | Value |
|---|---|
| DeskPilot source folder | your DeskPilot source folder (the one with `deskpilot.py` in it) |
| Agents folder | any writable folder, e.g. `C:\DeskPilotAgents` |

The installed build keeps its source inside the executable, so there is nothing on disk for
an agent to edit. Point **DeskPilot source folder** at a source checkout if you want agents
that change code. Read-and-report agents work either way.

Then just ask: *"Have two agents review this file for bugs."*

**Settings → Subagents** adds a second model endpoint, for a second opinion from a different
model. **Settings → Team** saves reusable agent roles.

---

## Where your data lives

| What | Where |
|---|---|
| Settings, history, models | `%LOCALAPPDATA%\DeskpilotWeb` |
| The program | `%LOCALAPPDATA%\Programs\Deskpilot` |

Inside `DeskpilotWeb`:

| File | Contents |
|---|---|
| `deskpilot_chats.sqlite3` | conversations |
| `deskpilot_chats.json` | chat history mirror |
| `deskpilot_settings.json` | settings, including API keys |
| `SYSTEMPROMPT.md` | instructions sent with every request |
| `generated_images/` | images the app created |
| `backups/` | automatic backups of the two JSON files |

Upgrading from an older DeskPilot? It kept data in `%LOCALAPPDATA%\Deskpilot`. On first run
the web build copies what it needs into `DeskpilotWeb`, once. The old folder can be deleted
afterwards.

Uninstalling leaves `DeskpilotWeb` in place, so your history survives a reinstall. Delete it
by hand for a clean slate.

### Restoring a damaged settings or history file

DeskPilot keeps the three most recent copies of both JSON files in `backups/`.

1. Close DeskPilot.
2. Open `%LOCALAPPDATA%\DeskpilotWeb`.
3. Find the newest copy in `backups/`, e.g. `deskpilot_settings.json.20261204-120000Z`.
4. Copy it up one level and rename it to exactly `deskpilot_settings.json`.
5. Start DeskPilot.

A file ending in `.corrupt-` is the unreadable original, kept so nothing is lost. Do not
delete it until you're sure you don't need it.

---

## Optional extras

Not needed. Each unlocks one feature.

### Voice output

About 115 MB of models. Run these three lines:

```cmd
mkdir "%LOCALAPPDATA%\DeskPilotWeb\kokoro_models"
```

```cmd
curl -L -o "%LOCALAPPDATA%\DeskPilotWeb\kokoro_models\kokoro-v1.0.int8.onnx" https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
```

```cmd
curl -L -o "%LOCALAPPDATA%\DeskPilotWeb\kokoro_models\voices-v1.0.bin" https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

You want files of 88 MB and 27 MB.

### Voice input on an NVIDIA GPU

CPU dictation works out of the box. A GPU is faster and more accurate:

```cmd
pip install nvidia-cublas-cu12
```

That's all on Windows — cuDNN ships inside `ctranslate2`.

### Node.js

Only needed for MCP servers launched with `npx`. The installer bundles it, so nothing to do
unless you installed from source — then get the LTS from [nodejs.org](https://nodejs.org/).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| **Windows protected your PC** | **More info → Run anyway** |
| `No models found` | URL must end in `/v1`, and the server must be running |
| `Cannot connect to server` | Open the URL in a browser — you should see JSON |
| Settings opens a plain grey window | Update the **WebView2 Runtime** (ships with Edge) |
| Agents say `READ-ONLY` | Set **Settings → Agent team → DeskPilot source folder** |
| Replies cut off | Raise **Max tokens** in Settings |
| Replies stop after "Here is the command:" | Model ended its turn early — press Send and say "go ahead" |
| Voice input sends audio to Google | cuDNN missing — `pip install nvidia-cublas-cu12` |

---

## Uninstall

**Settings → Apps → DeskPilot → Uninstall.**

Removes the program. `%LOCALAPPDATA%\DeskpilotWeb` stays — delete it too for a clean removal.

---

# Developers

## Run from source

```cmd
git clone https://github.com/shuhdonk/DeskPilot.git
cd DeskPilot
```

## Step 1 · Install Python

Python 3.12 is the safe choice. Newer versions work for the app but some dependencies may
lack wheels.

```cmd
winget install -e --id Python.Python.3.12
```

Close and reopen the terminal, then check:

```cmd
py -3.12 --version
```

## Step 2 · Create the virtual environment

```cmd
py -3.12 -m venv .venv
.venv\Scripts\activate
```

Your prompt now starts with `(.venv)`.

## Step 3 · Install dependencies

```cmd
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Step 4 · Start it

```cmd
python web_main.py
```

Other entry points:

| Command | What you get |
|---|---|
| `python web_main.py` | the current web interface |
| `python web_main.py --tk` | the older Tk interface |
| `python web_main.py --live` | use the live profile instead of the isolated dev one |
| `python deskpilot.py` | the Tk interface directly |

Running from source uses the same data folder as the installed app, so only one can be open
at a time.

## Building the installer

Needs [Inno Setup 6](https://jrsoftware.org/isdl.php) and Python 3.12.

```cmd
cd installer
py -3.12 build_installer.py --web
```

Output lands in `installer\output\` with a `.sha256` file recording the source hash.

`pywebview` is not auto-discovered by PyInstaller — the build script passes the
`--collect-all` flags it needs. If you add a dependency, check whether it needs the same.
