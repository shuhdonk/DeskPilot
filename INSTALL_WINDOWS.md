# DeskPilot — Windows install

_Get a working DeskPilot on Windows 10/11. One step at a time — copy and paste each line._

**You do not need an AI model to install DeskPilot.** It's the app around a model, not a
model — Step 5 points it at one you run or rent.

---

## Step 1 · Download and run the installer

Grab the latest **`DeskPilot-Setup-<version>.exe`** from the
[releases page](https://github.com/shuhdonk/DeskPilot/releases) (about **164 MB**).

Double-click it. Windows may show **"Windows protected your PC"** — click **More info**,
then **Run anyway**. That warning appears for any unsigned installer.

The wizard offers two optional extras:

- **Desktop shortcut**
- **Start DeskPilot automatically when I sign in**

Both are safe to skip. Click **Install**, then **Finish**.

> **No admin rights?** The installer is per-user by default (`PrivilegesRequired=lowest`),
> so it installs without an elevated account. Launch it as an administrator if you want it
> installed for every user instead.

## Step 2 · First run

DeskPilot opens on its own. If it doesn't, launch it from the Start menu.

You'll see a chat list on the left and a box to type in at the bottom. It won't answer yet —
it has no model — that's Step 5.

## Step 3 · Point it at a model

Click **⚙ Settings** (bottom-left), then **Connection**.

| Field | What to put |
|---|---|
| **Server URL** | where your model lives, e.g. `http://localhost:8080/v1` |
| **API key** | blank for a local server; your key for a hosted one |
| **Model** | click **Test Connection**, then pick from the list |

Click **Save**. The status bar turns green when it connects.

> No server of your own? Any OpenAI-compatible endpoint works — OpenRouter, Together, a
> llama.cpp or LM Studio box on your LAN. Put its URL in **Server URL** and its key in
> **API key**.

## Step 4 · Say hello

Type a message and press **Enter**. That's a working install.

---

## Optional · The agent team

DeskPilot can run subagents that work in the background while you keep chatting. None of
this is needed for the app to work, but it's the feature most people want next.

Open **⚙ Settings → Agent team** and set two folders:

| Setting | What to point it at | Why |
|---|---|---|
| **DeskPilot source folder** | your `deskpilot_web` folder, if you run from source | gives agents a copy of the code to read and edit |
| **Agents folder** | any writable folder, e.g. `C:\DeskPilotAgents` | where each agent's own workspace lives |

> **Running the installed build?** It keeps its Python source inside the executable, so
> there is nothing on disk for an agent to edit. Point **DeskPilot source folder** at a
> source checkout if you want agents that can change code. Agents that only *read and
> report* work either way.

Then just ask: _"Have two agents review this file for bugs."_ Each agent gets a name from
your team list, its own workspace, and reports back. You can watch them work in the
**Agents** tab and open any one of them to see its transcript.

### Giving an agent a different model

**⚙ Settings → Subagents** lists extra endpoints. Add one with a name, URL, key and model.
Then say _"have the expert agent review this"_ and it runs on that endpoint instead of your
primary model — useful for getting a second opinion from a different model.

### Agent presets

**⚙ Settings → Team** stores a reusable role: a name, an endpoint, and standing
instructions. Hire one with _"have Rev review this"_ and the preset fills in the endpoint
and injects its role and your instructions into the agent's brief.

---

## Where your stuff lives

| What | Where |
|---|---|
| **Everything (settings, history, models)** | `%LOCALAPPDATA%\DeskpilotWeb` |
| **The program** | `%LOCALAPPDATA%\Programs\Deskpilot` |

Inside `%LOCALAPPDATA%\DeskpilotWeb`:

| File / folder | What it is |
|---|---|
| `deskpilot_chats.json` | your conversations |
| `deskpilot_settings.json` | your settings — **includes your API keys** |
| `SYSTEMPROMPT.md` | the persona / instructions sent with every request |
| `generated_images/` | images the app made for you |
| `whisper_models/` | voice-input models (downloaded automatically) |
| `kokoro_models/` | voice-output models (you add these) |
| `backups/` | automatic versioned backups of the two `.json` files |

> **Ran an older DeskPilot before?** It kept its data in `%LOCALAPPDATA%\Deskpilot`. On its
> first run the web build copies anything it needs out of that folder into `DeskpilotWeb`,
> so your history is there when the window opens. It happens once, only for anything
> `DeskpilotWeb` doesn't already have — after that the two are independent. You can delete
> `%LOCALAPPDATA%\Deskpilot` whenever you're sure you won't go back.

### If your settings or history file is damaged

DeskPilot keeps the **three most recent copies** of both `.json` files in `backups/`,
named with a timestamp. It never overwrites them silently, and it refuses to write a
blank file over one that still has content — so a crash mid-save can't wipe your history.

**If the app starts and everything looks reset**, or it says a file was unreadable:

1. Close DeskPilot.
2. Open `%LOCALAPPDATA%\DeskpilotWeb` in File Explorer.
3. Look for a file ending in `.corrupt-` followed by a date. That is the unreadable
   original, kept so nothing is lost — do **not** delete it.
4. Open the `backups` folder and find the newest copy of the file you lost, for example
   `deskpilot_settings.json.20261204-120000Z`.
5. Copy it up one level into `%LOCALAPPDATA%\DeskpilotWeb` and rename it to exactly
   `deskpilot_settings.json` (or `deskpilot_chats.json`), replacing the damaged one.
6. Start DeskPilot. Your settings and history come back.

> The app never deletes a `.corrupt-` file for you. Keep it until you're sure you don't
> need it, then delete it by hand.

Uninstalling from **Settings → Apps** leaves `%LOCALAPPDATA%\DeskpilotWeb` alone, so your
history survives a reinstall. Delete that folder by hand for a clean slate.

---

## Optional extras

None of these are needed to use the app. Each unlocks one feature; the app tells you
what's missing when you try to use it.

### Node.js — only for MCP servers launched with `npx`

The installer bundles Node, so nothing to do. If you installed from source, grab it from
[nodejs.org](https://nodejs.org/) (LTS). Without it, everything else works — only
`npx`-launched MCP servers are unavailable.

### Voice output 🔊 — local text-to-speech (~115 MB)

Not downloaded automatically. Two files, into `%LOCALAPPDATA%\DeskpilotWeb\kokoro_models`:

```
mkdir "%LOCALAPPDATA%\DeskpilotWeb\kokoro_models"
```

```
curl -L -o "%LOCALAPPDATA%\DeskpilotWeb\kokoro_models\kokoro-v1.0.int8.onnx" https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
```

```
curl -L -o "%LOCALAPPDATA%\DeskpilotWeb\kokoro_models\voices-v1.0.bin" https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

You want **88 MB** and **27 MB**. Until both are there, the speaker button says the model is
missing.

### Voice input 🎤 — dictation

**On CPU** — works out of the box. The first press downloads `base.en` (~140 MB) and runs
it on the CPU.

**On an NVIDIA GPU** — much more accurate and faster, using `large-v3-turbo` (~1.5 GB):

```
pip install nvidia-cublas-cu12
```

That's all on Windows — `ctranslate2` bundles cuDNN itself.

---

## If something fails

| Message | What it means | Fix |
|---|---|---|
| **Windows protected your PC** | Unsigned installer | **More info → Run anyway** |
| `No models found` | Server not up, or URL missing `/v1` | Check the URL ends in `/v1` |
| `Cannot connect to server` | Wrong IP, or a firewall | Open the URL in a browser; you should see JSON |
| Settings opens a plain grey window | pywebview could not start | Update the **WebView2 Runtime** (it ships with Edge) |
| Agents say **READ-ONLY** | No source folder set | **Settings → Agent team → DeskPilot source folder** |
| Agents finish but do nothing | Same as above | Same fix |
| Replies cut off mid-sentence | Model hit its output limit | Raise **Max tokens** in Settings |
| Replies stop after "Here is the command:" | Model ended its turn without running the tool | Press **Send** and say "go ahead" |
| Voice input sends audio to Google | cuDNN missing, silent fallback | `pip install nvidia-cublas-cu12` |

---

## Uninstall

**Settings → Apps → DeskPilot → Uninstall.**

That removes the program. Your chats and settings in `%LOCALAPPDATA%\DeskpilotWeb` are left
in place — delete that folder too if you want a completely clean removal.

---

## For developers

**Run from source:**

```
git clone https://github.com/shuhdonk/DeskPilot.git
```

```
cd DeskPilot
```

### Step 2 · Install Python 3.12

**3.12 specifically.** 3.13 and 3.14 have no wheels yet for some dependencies.

```
winget install -e --id Python.Python.3.12
```

Close and reopen the terminal, then confirm:

```
py -3.12 -c "import sys; print(sys.version)"
```

### Step 3 · Create a virtual environment

```
py -3.12 -m venv .venv
```

```
.venv\Scripts\activate
```

You should now see `(.venv)` at the start of the prompt.

### Step 4 · Install the dependencies

```
python -m pip install --upgrade pip
```

```
pip install -r requirements.txt
```

That's everything, including the web interface. **The app starts with none of them** — each
missing package only removes one feature — but this line gets you the full thing.

> `requirements.txt` must sit beside `web_main.py`. If your checkout is missing it, copy it
> from the repo root — without it `pip install -r requirements.txt` fails with
> "No such file or directory".

### Step 5 · Run it

```
python web_main.py
```

**Other ways to run it:**

| Command | What you get |
|---|---|
| `python web_main.py` | the current interface |
| `python web_main.py --tk` | the older Tk interface, from the same files |
| `python web_main.py --live` | run against the live profile instead of the isolated dev profile |
| `python deskpilot.py` | the older Tk interface directly |

> Running from source uses the **same** data folder as the installed app
> (`%LOCALAPPDATA%\DeskpilotWeb`), so only one can be open at a time.

### Files the app needs

If you'd rather copy files by hand than clone, these are all of them:

```
deskpilot.py            web_main.py           web_ui.html
transcript_html.py      transcript_buffer.py  web_shim.py      web_dialogs.py
next/settings_schema.py next/settings_window.py next/settings_ui.html
requirements.txt
```

`tkinter` is still required even though the main window is web-based — the app builds on
the original code. The official Python installer includes it; check **tcl/tk** if you use a
stripped-down Python.

### Building the installer

Needs [Inno Setup 6](https://jrsoftware.org/isdl.php) and Python 3.12.

```
cd installer
```

```
py -3.12 build_installer.py --web
```

It reads the version from `deskpilot.py`, builds with PyInstaller, then wraps it with Inno
Setup. The result lands in `installer\output\DeskPilot-Setup-<version>.exe` beside a
`.sha256` file recording the source hash — check them against each other if you need to
prove a build came from a given source.

`pywebview` is **not** auto-discovered by PyInstaller; the build script passes the
`--collect-all` flags it needs. If you add a dependency, check whether it needs the same.
