# DeskPilot

![DeskPilot](assets/DeskPilot.jpg)

A local AI assistant for your desktop. Point it at any OpenAI-compatible server — llama.cpp,
Ollama, vLLM, LM Studio, or a hosted API — and it can read and write files, run commands,
search the web, look at your screen, dictate, generate images, and run a team of agents in
the background while you keep working.

![DeskPilot Settings](assets/DeskPilot-Settings.jpg)

---

## ✨ What it does

**Talks to any model.** The standard OpenAI protocol, so anything compatible works. Model
picker with history, per-chat temperature and thinking level, and a global sampling panel
with a live probe that reports what your server actually honored.

**Uses tools.** 28 of them, each with its own permission chip. Green allows, amber asks, red
is off — and off means the tool is removed from the request entirely, so the model cannot
call it even if it tries.

**Edits files safely.** Every turn snapshots the original bytes of each file it touches, so
revert undoes the whole turn at once. A file workspace setting confines every file tool to
one folder; anything outside is refused.

**Runs agents.** Hand a job to an agent and keep working. It gets its own copy of your code,
its own workspace, and reports back when done. Agents can be named, followed live, stopped,
and given follow-up work.

**Remembers.** Full-text search across every conversation, an append-only ledger that
survives compaction and chat deletion, and per-project memory files injected into every
session.

**Compacts long chats.** Automatic summarization when the context fills, with the originals
kept on disk and searchable. A live gauge shows how much window you're using.

---

## 🤖 The agent team

Agents are the part that changes how the app feels. You delegate, they work in the
background, you keep typing.

- **Own copy, own workspace.** Two agents can't corrupt each other's work because they don't
  share files.
- **Named.** You pick the names. A name is busy while that agent is working, so two agents
  never share a folder.
- **Watchable.** The Agents tab lists what each one is doing right now. Click one to read its
  full transcript — every message, every tool result.
- **Stoppable.** A stuck agent shows as hung and can be killed. Its running command is
  abandoned rather than waited on.
- **Reviewable.** After an edit, two reviewers run automatically — one on your model, one on
  your second endpoint — so you get two independent opinions.
- **You apply the changes.** An agent never edits your real files. It reports a diff and you
  decide what lands.

Set **Settings → Agent team → DeskPilot source folder** to give agents a copy of the code to
work on. Without it they're read-only: they can read and report, but not change anything.

---

## 🛡️ Permissions

Every tool is one of three things, and the chip tells you which:

| Chip | Meaning |
|---|---|
| Green | Always allow |
| Amber | Ask first — a dialog shows exactly what's about to happen |
| Red | Off — removed from the request, cannot be called |

`write_local_file` and `edit_local_file` render a real diff before touching anything. An
unanswered prompt is declined after five minutes.

Beyond the per-tool setting there are three standing guards:

- **File workspace** — file tools are confined to the folder you set. Relative paths resolve
  against it, not the process directory.
- **Network guard** — requests to localhost, private ranges and cloud metadata addresses are
  blocked unless you tick *Allow Local Network*.
- **The expert sees nothing else** — a second-opinion model gets only your question and the
  files you name, not your conversation, disk or settings.

---

## 📦 Install

**Windows — one file.** Download and double-click. It bundles Python, dependencies and Node,
needs no admin rights, and leaves your settings and history alone when uninstalled.

**[Download the latest installer](https://github.com/shuhdonk/DeskPilot/releases/latest)** —
pick the `.exe` under Assets.

**Linux — download and unzip.** No installer; you run it from the folder.

**[Download the source archive](https://github.com/shuhdonk/DeskPilot/archive/refs/heads/main.zip)**
(1.4 MB) and unzip it, then follow the Linux steps below.

**From source on either platform:**

- [INSTALL_WINDOWS.md](INSTALL_WINDOWS.md)
- [INSTALL_LINUX.md](INSTALL_LINUX.md)

Both are step-by-step with copy-paste commands. Linux is confirmed working on CachyOS and is
noticeably faster to start than Windows, because the Qt engine comes up quicker than WebView2.

---

## 🗂️ Where your data lives

| Platform | Location |
|---|---|
| Windows | `%LOCALAPPDATA%\DeskpilotWeb` |
| Linux / from source | next to `web_main.py` |

| File | Contents |
|---|---|
| `deskpilot_chats.json` | every conversation |
| `deskpilot_settings.json` | settings, including API keys |
| `SYSTEMPROMPT.md` | instructions sent with every request |
| `generated_images/` | images the app created |
| `backups/` | automatic backups of the two JSON files |

Both JSON files are plain text and yours. Nothing is uploaded anywhere.

Upgrading from an older build? It kept data in `%LOCALAPPDATA%\Deskpilot`. On first run the
web build copies what it needs into `DeskPilotWeb`, once.

---

## ✅ Requirements

Python 3.12 or newer with Tk, plus the `openai` package. That's the whole hard dependency
list.

Everything else is optional and additive — PDF reading, screenshots, dictation, text to
speech, GPU acceleration, image generation. [requirements.txt](requirements.txt) names each
one and what it buys you. Anything missing simply doesn't appear as a tool.

---

## 🧰 Tools

Tools appear only when they can work. No Exa key, no `exa_search`. No MCP server, no MCP
tools. Nothing is advertised that would fail.

| Group | Tools |
|---|---|
| Web | `searxng_search`, `exa_search`, `firecrawl_scrape`, `fetch_url` |
| Files | `read_local_file`, `write_local_file`, `edit_local_file`, `list_directory`, `search_files` |
| Running | `run_shell`, `run_javascript` |
| Screen | `capture_screen`, `get_clipboard_text`, `set_clipboard` |
| Sound and images | `transcribe_audio`, `generate_local_image` |
| Memory | `remember`, `read_ledger`, `search_chats`, `read_archive` |
| MCP | `list_mcp_resources`, `read_mcp_resource`, `list_mcp_prompts`, `get_mcp_prompt` |
| Projects | `set_project` |
| Second opinion | `ask_expert` |
| Skills | `list_skills`, `load_skill` |

`edit_local_file` applies all its edits as one transaction — if any snippet doesn't match
exactly once, nothing is written and every mismatch is reported.

`run_shell` runs with your full user privileges and no path jail, which is why it ships set to
ask.

---

## 📁 Projects

A project is a named folder in your workspace with its own memory file. It stops you
re-explaining the same thing every session.

```
<workspace>/
├── MEMORY.md              the index, injected into every session
└── projects/
    ├── my-app/
    │   ├── MEMORY.md      this project's state, rules and pointers
    │   └── history/       optional: narrative detail
    └── another-thing/
        └── MEMORY.md
```

Tell the assistant what you're working on and it declares the project, creating the folder if
it's new. From then on that project's memory is in context, and it gets updated when something
durable changes.

A memory file that's merely large is useless, so when one outgrows its budget it gets split —
detail moves to a sibling file and the main one becomes an index. Deleting facts to hit a byte
target destroys information; splitting preserves it.

---

## 🎛️ Modes

**Studio** turns the assistant from an operator into a maker working on one artifact.

| Mode | Behaviour |
|---|---|
| Off | Normal. Full prompt, permitted tools. |
| Full | Tools withheld, maker's brief: ship complete work, favour craft over brevity. Project memory still included. |
| Pure | Same brief with nothing attached — no persona, no memory, no operating rules. |

In both Studio states, tools are withheld and you re-admit them by clicking their chips. A
tool you set to Off stays off.

**Prompt** toggles your custom system prompt without deleting it. **Think** sets reasoning
level per chat. **Temp** sets temperature per chat.

---

## 🧩 Also included

- **Skills** — reusable procedures as a folder with a `SKILL.md`. Only the name and
  description cost context; instructions load when needed.
- **MCP servers** — stdio servers, JSON-RPC handled for you, their tools mapped to
  `mcp_<server>_<tool>` with their own permission chips.
- **Voice** — local dictation with Whisper, local speech with Kokoro. No cloud round trips.
- **Image generation** — FLUX or SDXL on your own GPU.
- **Second opinions** — a separate model, its own URL and key, for a narrow review or debug
  opinion. Its answer is advice, not gospel.
- **Mid-run steering** — type while a turn is working and it lands at the next step.
- **Revert** — undo a whole turn, files included.

---

## ⚖️ Licence

No licence file yet. Ask before redistributing.
