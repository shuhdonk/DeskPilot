# DeskPilot — Linux install

_Get a working DeskPilot on Linux. One step at a time — copy and paste each line._

**You do not need an AI model to install DeskPilot.** It's the app around a model, not a
model — Step 6 points it at one you run or rent.

> **Verified working on CachyOS** (kernel 7.3.7, Python 3.14.10) on 2026-12-07 — it starts
> and is noticeably faster than the Windows build, because the Qt engine starts far more
> cheaply than WebView2. This is the same interface Windows gets, not a cut-down version.
>
> There is no Linux installer, so this is a source install. The only non-obvious step is
> `pywebview[qt]` in Step 4 — it pulls PyQt6 + PyQt6-WebEngine, which bundle their own
> browser engine, so no system packages or WebView2 are needed.
>
> Three things are Windows-only and degrade rather than fail: killing a whole process tree
> when an agent is stopped (Linux terminates the child only), HiDPI scaling (falls back to
> 1:1), and opening a file or folder from the UI. Everything else — agents, endpoints,
> settings, transcripts — is identical.

---

## Step 1 · Get the files

```
git clone https://github.com/shuhdonk/DeskPilot.git ~/deskpilot
```

```
cd ~/deskpilot
```

## Step 2 · Install Python

**Python 3.12 or newer.** 3.14 is confirmed working on CachyOS; 3.12 is the safe choice if
any dependency ever fails to find a wheel.

**Ubuntu / Debian:**

```
sudo apt install -y python3.12 python3.12-venv python3-tk
```

**Fedora:**

```
sudo dnf install -y python3.12 python3-tkinter
```

…if that reports no package, use `python3.13` instead — it works.

**Arch / CachyOS:** you already have a recent Python — just use it. Check:

```
python3 --version
```

Confirm `tkinter` came with it (some minimal installs leave it out):

```
python3 -c "import tkinter; print('tkinter OK')"
```

If that errors on Arch: `sudo pacman -S tk`.

## Step 3 · Create a virtual environment

A venv is **required on Arch and CachyOS** — those distros block system-wide `pip install`
(PEP 668), so installing into the system Python fails with an error about an
"externally-managed-environment".

```
python3 -m venv ~/deskpilot/.venv
```

Activate it — **pick the line for your shell**:

**bash / zsh:**

```
source ~/deskpilot/.venv/bin/activate
```

**fish:**

```
source ~/deskpilot/.venv/bin/activate.fish
```

Your prompt should now start with `(.venv)`. **You need this line again in every new
terminal.**

> **Using fish?** Two things trip people up. The activation file is `activate.fish`, not
> `activate`. And if you copy a command that begins with `❯`, delete that character — it is
> fish's prompt, not part of the command, and fish will answer `Unknown command: ❯`.

## Step 4 · Install the dependencies

```
python -m pip install --upgrade pip
```

```
pip install -r requirements.txt
```

That's the whole app. **DeskPilot starts with none of these installed** — each missing
package only removes one feature — but this line gets you everything.

> **If that says "No such file or directory":** the file must sit beside `deskpilot.py`.
> Copy it from the repo root:
>
> ```
> cp requirements.txt ~/deskpilot/requirements.txt
> ```

> **If `pip install -r requirements.txt` fails on PyQt6 or PyQt6-WebEngine,** your Python is
> newer than the wheels available for it. Install just the two packages you need to start
> the app on a working Python, or install Python 3.12 and rebuild the venv (Step 3).

### The one package that must not be skipped on Linux

`pywebview` cannot choose a browser engine by itself on Linux. It needs the **Qt extra**:

```
pip install "pywebview[qt]"
```

`requirements.txt` already selects it on Linux, but if you installed packages piecemeal and
see `No module named 'webview'`, this is the missing line. It pulls PyQt6 + PyQt6-WebEngine
(~150 MB) which bundle their own render engine — no system browser packages needed.

## Step 5 · Check tkinter came through

The interface needs it, and some minimal distro installs leave it out.

```
python -c "import tkinter; print('tkinter OK')"
```

If that errors, install the package for your distro (`python3-tk` on Ubuntu/Debian,
`python3-tkinter` on Fedora, `tk` on Arch).

## Step 6 · Run it

```
python3 web_main.py
```

The window opens with a chat list on the left and a box to type in at the bottom.

> **`web_main.py`, not `deskpilot.py`.** `deskpilot.py` starts the older Tk interface. The
> web interface is the current one, and on Linux it is the faster of the two.

## Step 7 · Point it at a model

Click **Settings**, set **Server URL** to wherever your model lives:

```
http://localhost:8080/v1
```

…or another machine on your network, e.g. `http://192.168.1.30:8083/v1`. Click
**Test Connection**, pick a **Model**, then **Save**.

> No server of your own? Any OpenAI-compatible endpoint works, hosted APIs included — put
> its URL in **Server URL** and its key in **API key**.

## Step 8 · Done

Type a message and press **Enter**. That's a working install.

---

## Optional · The agent team

DeskPilot can run subagents that work in the background while you keep chatting. None of
this is needed for the app to work.

**Settings → Subagents** adds an extra endpoint (name, URL, key, model) so an agent can run
on a different model than your primary one. Two models reviewing the same code is the most
useful thing here, and it needs no write access at all. **Settings → Team** stores reusable
roles the same way it does on Windows.

Agents that only *read and report* work on Linux. Agents that **edit code** depend on the
workspace copier plus a Windows-only path in the web shell, so an edit agent may report
`READ-ONLY`. Set **Settings → Agent team → DeskPilot source folder** to your checkout to
give an agent a copy of the code to read; whether it can *write* it is the part still
Windows-only.

---

## Where your stuff lives

On Linux, everything stays **next to the program** — in `~/deskpilot`:

| File / folder | What it is |
|---|---|
| `deskpilot_chats.json` | your conversations |
| `deskpilot_settings.json` | your settings — **includes your API keys** |
| `SYSTEMPROMPT.md` | the persona / instructions sent with every request |
| `generated_images/` | images the app made for you |
| `whisper_models/` | voice-input models (downloaded automatically) |
| `kokoro_models/` | voice-output models (you add these) |
| `backups/` | automatic versioned backups of the two `.json` files |

### If your settings or history file is damaged

DeskPilot keeps the **three most recent copies** of both `.json` files in `backups/`,
named with a timestamp. It never overwrites them silently, and it refuses to write a
blank file over one that still has content — so a crash mid-save can't wipe your history.

**If the app starts and everything looks reset**, or it says a file was unreadable:

1. Close DeskPilot.
2. Look inside `~/deskpilot` for a file ending in `.corrupt-` followed by a date. That
   is the unreadable original, kept so nothing is lost — do **not** delete it.
3. Open `~/deskpilot/backups` and find the newest copy of the file you lost, for example
   `deskpilot_settings.json.20261204-120000Z`.
4. Copy it up one level into `~/deskpilot` and rename it to exactly
   `deskpilot_settings.json` (or `deskpilot_chats.json`), replacing the damaged one:

   ```bash
   cp ~/deskpilot/backups/deskpilot_settings.json.* ~/deskpilot/deskpilot_settings.json
   ```

5. Start DeskPilot. Your settings and history come back.

> The app never deletes a `.corrupt-` file for you. Keep it until you're sure you
> don't need it, then delete it by hand.

Uninstalling is just deleting that folder — so copy the two `.json` files somewhere first
if you want to keep your history.

---

## Optional extras

None of these are needed to use the app. Each unlocks one feature; the app tells you
what's missing when you try to use it.

### Node.js — only for MCP servers launched with `npx`

```
sudo apt install -y nodejs
```

(`sudo dnf install -y nodejs` / `sudo pacman -S nodejs`)

Without Node, everything else works — only `npx`-launched MCP servers are unavailable.
Unlike on Windows, Node is **not** bundled here.

### Voice output 🔊 — local text-to-speech (~115 MB)

Not downloaded automatically. Two files, into `~/deskpilot/kokoro_models`:

```
mkdir -p ~/deskpilot/kokoro_models
```

```
curl -L -o ~/deskpilot/kokoro_models/kokoro-v1.0.int8.onnx https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
```

```
curl -L -o ~/deskpilot/kokoro_models/voices-v1.0.bin https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
```

```
ls -lh ~/deskpilot/kokoro_models
```

You want **88M** and **27M**. Until both are there, the speaker button says the model is
missing.

### Voice input 🎤 — dictation

**On CPU** — works out of the box. The first press downloads `base.en` (~140 MB) and runs
it on the CPU. Accurate enough for short commands.

**On an NVIDIA GPU** — much more accurate *and* faster, using `large-v3-turbo` (~1.5 GB).
Needs cuDNN 9, which is the one thing that genuinely trips people up:

```
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

⚠ **Both packages, not just cuBLAS.** On Windows cuDNN is bundled and you only need the
first; on Linux you need both. With cuDNN missing, `faster-whisper` fails and the app
silently falls back to an online transcription service — so it looks like it's working,
while your speech is going to Google.

Check it's genuinely local:

```
python -c "import ctypes,glob,os; p=glob.glob(os.path.expanduser('~/deskpilot/.venv/lib/python3.*/site-packages/nvidia/cudnn/lib/libcudnn.so.9')); print('found' if p else 'MISSING'); p and ctypes.CDLL(p[0])"
```

Should print `found` with no error.

### A desktop launcher

```
mkdir -p ~/.local/share/applications
```

One line, no heredoc — CachyOS defaults to **fish**, which cannot parse `<<`:

```
mkdir -p ~/.local/share/applications && printf '[Desktop Entry]\nType=Application\nName=Deskpilot\nExec=sh -c "cd $HOME/deskpilot && . .venv/bin/activate && exec python deskpilot.py"\nTerminal=false\nCategories=Utility;Development;\n' > ~/.local/share/applications/deskpilot.desktop
```

Log out and back in, then look for **Deskpilot** in your app menu.

---

## If something fails

| Message | What it means | Fix |
|---|---|---|
| `No module named 'tkinter'` | Python without Tk | `sudo apt install -y python3-tk` |
| `No such file or directory: requirements.txt` | File not beside `deskpilot.py` | `cp requirements.txt ~/deskpilot/` |
| `No module named 'webview'` | Settings can't open the modern window | `pip install "pywebview[qt]"` — or ignore it, Settings falls back to the classic dialog |
| `No models found` | Server not up, or URL missing `/v1` | Check the URL ends in `/v1` |
| `Cannot connect to server` | Wrong IP, or a firewall | `curl http://<ip>:<port>/v1/models` |
| `ModuleNotFoundError` on anything | venv not active | `source ~/deskpilot/.venv/bin/activate` |
| `Failed to find CUDA libraries` / falls back to Google | cuDNN missing | `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` |
| `libsox.so… cannot open shared object` | `pyaudio` built without the system lib | Harmless — only affects the mic. `sudo apt install -y libsox3` |
| Agents say **READ-ONLY** | Expected on Linux | Nothing to fix — agents are read-and-report here |
| `Could not find a version that satisfies kokoro-onnx>=1.0` | Old checkout | There is no 1.x — pull the latest `requirements.txt` |
| `pip install` can't find a wheel | Your Python is 3.13/3.14 | Install 3.12 and use it in every command |
| Replies cut off mid-sentence | Model hit its output limit | Raise **Max tokens** in Settings |
| Replies stop after "Here is the command:" | Model ended its turn without running the tool | Press **Send** and say "go ahead" |
| Replies feel slow to start | Normal on a long chat — the model re-reads it | Watch the **TTFT** number in the top bar |

---

## Uninstall

```
rm -rf ~/deskpilot
```

That deletes your chats and settings too — copy `deskpilot_chats.json` and
`deskpilot_settings.json` out first if you want to keep them.

---

## For developers

**The web interface is the current one** — this guide installs and runs it:

```
python3 web_main.py
```

**The classic Tk interface** still exists and shares the same engine and settings file:

```
python3 deskpilot.py
```

It is useful for isolating whether a problem is in the app or in the web shell.

**`pywebview` on Linux** means the Qt backend — `pip install "pywebview[qt]"` pulls PyQt6 +
PyQt6-WebEngine, which bundle their own render engine. Without it you get
`No module named 'webview'`. The *installed* Windows build is the only one that ships the
web shell as the default window.

**Files the app needs**, if you'd rather copy by hand than clone:

```
deskpilot.py  transcript_html.py  transcript_buffer.py  web_shim.py  web_dialogs.py
web_main.py   web_ui.html           requirements.txt
next/settings_schema.py  next/settings_window.py  next/settings_ui.html
```

All of them are used: the `web_*` files are the interface, `deskpilot.py` is the engine
behind it, and `next/` is the Settings window. Copying only `deskpilot.py` gets you the
classic interface and nothing else.

**Build the Windows installer** (run on Windows, needs Inno Setup 6):

```
cd installer
```

```
py -3.12 build_installer.py --web
```
