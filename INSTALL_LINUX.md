# DeskPilot on Linux

## Install

Open a terminal and run this one line. Do not put `sudo` in front of it.

```bash
curl -fsSL https://raw.githubusercontent.com/shuhdonk/DeskPilot/main/installer/install-linux.sh | sh
```

It works on:

- **CachyOS, Arch** and others that use `pacman`
- **Fedora** and others that use `dnf`
- **Ubuntu, Debian, Mint** and others that use `apt`

It asks for your password once if a system package is missing. Then it downloads DeskPilot, checks the download, brings
the right Python and everything else DeskPilot needs, and adds DeskPilot with its icon to your start menu. It needs about
5 GB of free space and downloads about 1 GB the first time.

**Already downloaded the zip?** Unpack it, open a terminal in that folder and run `sh install.sh`. You can delete the
folder afterwards.

**No curl?** Install it with your package manager first, for example `sudo apt install curl`.

## First start

Open DeskPilot from the start menu. Then go to **Settings > Models**, enter your server's address and pick a model.
A server on this computer usually has an address like `http://localhost:8080/v1`. For one on another computer, use that
computer's address, such as `http://192.168.1.30:8083/v1`. You can sign in with ChatGPT there as well.

## Update

Close DeskPilot and run the same line again, or this one:

```bash
sh ~/.local/opt/deskpilot/install.sh
```

Your chats, settings and projects stay as they are. If an update fails, the version you had still works.

The old version's folder is removed, unless there are files of yours in it. Then it stays, and the installer names them.

## Uninstall

```bash
sh ~/.local/opt/deskpilot/install.sh --uninstall
```

This removes the program only. Your chats, settings and projects stay.

## Where things are

| What | Where |
|---|---|
| Chats and settings | `~/.local/share/DeskpilotWeb` (older installs: `~/DeskpilotWeb`) |
| Projects | the folder in **Settings > Files and safety > File workspace**, or `DeskPilot` in your Documents folder if that is blank |
| ChatGPT sign-in | `~/.local/share/DeskPilot-SignIn` |
| The program | `~/.local/opt/deskpilot` |

To back up, close DeskPilot and copy the first two. The settings can contain keys, so keep the copy private.

### You used DeskPilot from an unpacked folder before

Chats and settings are found by themselves. If File workspace is blank, your projects were inside that old folder: the
installer copies them to the new place, leaves the old ones where they are, and tells you what it did. If two old folders
have a project with the same name, both are kept: the one you used last keeps its name, and the other gets the old folder's
name added. Look at the new ones before you delete an old folder.

## If something goes wrong

| Problem | What to do |
|---|---|
| The installer stops | Read the last lines. They name the step and what is missing. Fix it and run the same line again. |
| "a file was not found" on Arch or CachyOS | Update the system first: `sudo pacman -Syu` |
| The icon does nothing | Run `sh ~/.local/opt/deskpilot/deskpilot.sh` in a terminal. It shows why. |
| DeskPilot is not in the menu | Log out and back in. |
| "DeskPilot is already open" | Look for its window in the taskbar. Only one can be open at a time. |
| No models found | The address has to end in `/v1`, and the server has to be running. |

## Good to know

- **Read aloud** works right away. The installer gets its voice (120 MB) and keeps it for later updates. If you install by hand,
  get it like this:

  ```bash
  mkdir -p ~/.local/share/DeskpilotWeb/kokoro_models && cd ~/.local/share/DeskpilotWeb/kokoro_models
  curl -LO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
  curl -LO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
  ```

- **Dictation** uses your NVIDIA card if there is one, and the processor otherwise. The installer takes care of both.
- **Node.js** is only needed for MCP servers that start with `npx`.

## Another Linux, or by hand

You need Python 3.12 to 3.14 with Tk and venv, a C compiler, PortAudio with its header files, NSS, `secret-tool` and
the xcb-util libraries. In the unpacked folder:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
sh run.sh
```

After a big system update that changes Python, delete `.venv` and do this again. The installer avoids that by
bringing its own Python.

## Dialog recovery on KDE Plasma and other Linux desktops

Start DeskPilot from the desktop session. Open **Inspector > Activity > Dialog recovery > Configure**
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

For a live test, run `.venv/bin/python check_linux_dialog.py` in your desktop
terminal, in the `app-` folder inside `~/.local/opt/deskpilot`. Leave the test dialogs alone.
The test checks a harmless error and an overwrite question that affects no
files. It reports both results and closes only its own test processes.


## Optional ChatGPT plan connection

The sign-in is kept in your desktop's wallet (KWallet or GNOME Keyring), so the
wallet has to be unlocked. The installer adds the `secret-tool` that this needs.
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
