# DeskPilot

**A desktop AI client for Windows and Linux.** Chat with local or hosted models, edit projects, run commands and coordinate teams of AI agents.

[Download DeskPilot](https://github.com/shuhdonk/DeskPilot/releases/latest) · [Manual](DeskPilot-Manual.html) · [Windows setup](INSTALL_WINDOWS.md) · [Linux setup](INSTALL_LINUX.md) · [Workflows](#workflows) · [Tool reference](#tool-reference)

![DeskPilot in Minimalist mode showing a code review summary](assets/DeskPilot.jpg)

![DeskPilot with the project sidebar and Context inspector open](assets/DeskPilot2.jpg)

![DeskPilot with the project sidebar and Context inspector open](assets/DeskPilot-Settings.jpg)

## Agents and code review

- **Agent checkpoints** - Keep key decisions and progress when older tool results are shortened. Give reviewers a separate verification assignment and see incomplete reviews.
- **Agent teams** — Assign tasks to named agents, select models by role and run independent jobs in parallel.
- **Live supervision** — Follow transcripts and tool calls, answer questions, send follow-ups and stop individual agents.
- **Change review** — Inspect diffs from separate working copies, check for conflicts and apply selected files.
- **Automatic reviews** — Up to three reviewers check project changes. Each one can be any of your saved connections or Claude Code. You can limit the review rounds.
- **Reviewers remember** — In later rounds they know what was found before and how your main model answered. After three rounds with bugs or risks, the main model is told to look for a simpler solution.
- **Findings in full** — Reviewers fill in a short form. Your main model gets every finding in the reviewer’s own words, along with anything the reviewer could not check.
- **Reviewers can run your tests** — They work in a private copy and can install your project’s packages there again, without downloading anything.
- **Reviews off** — Turn reviews off for a single chat with one checkbox. Small standalone scripts do not start a review.
- **Live status** — One line shows which model is working, on what and for how long. After Stop, no model or reviewer starts until you send a message.
- **Manual reviews** — Rerun the latest captured edits in the current chat session, even after the automatic limit.

## Several chats at once

- **Side by side** — Start a long task in one chat and keep working in another. Each chat has its own Stop, and one that hangs does not block the others.
- **Going in circles** — If a model repeats the same words or the same step over and over, DeskPilot tells it once, then pauses the chat and says why. Long tasks have no step limit.
- **Silent replies** — If nothing readable arrives for 10 minutes, DeskPilot tries once more and then tells you. You can change the time.

- **A model for each chat** — One chat can work with your own server while another uses a hosted model. Projects can have their own default model.

## Keep going

- **Work while you are away** — Tick **Keep going**, pick a time from 30 minutes to 24 hours and click **Start**. The model keeps its own checklist and goes on step by step, with reviews in between.
- **One line shows it all** — See the time left, the current step, how much is done and any questions for you. Add an hour or pause at any time.
- **It ends by itself** — When the list is empty, the model compares the project with your goal and adds what is missing. It stops when nothing is missing, when the time is up or when it gets nowhere. Its report shows what was done and where the time went.

## Workflows

| Built-in workflow | Steps |
| --- | --- |
| **Feature development** | Planner → Developer → Reviewer → QA |
| **Game prototype** | Game designer and UI designer in parallel → Developer → QA |
| **Multi-model review** | Two independent reviewers → Lead compares findings |
| **Fix and verify** | Debugger → Developer → Reviewer → Project tests |
| **Regression test** | Run the linked project’s saved test command |

- **Builder** — Customize roles, models, instructions and dependencies. Save reusable teams and project preferences.
- **Run controls** — Choose Manual, Ask first or Automatic. Limit parallel steps, run time, steps per agent and tokens.
- **Test approval** — Workflows with a Test step pause after proposed edits so you can review and apply changes before testing the project folder.
- **Reports** — Inspect activity, messages, full reports and run history. Retry failed reviews or continue with completed reports.

## Projects and development

| Feature | Capabilities |
| --- | --- |
| **Projects** | Existing folders, starter templates, instructions, tasks, file search and saved commands |
| **Snapshots** | Named restore points, version comparisons and a last known working version |
| **Develop** | Code editor, live preview, resizable split view, detached preview and screen size presets |
| **Build and test** | Terminal, console output, dependency checks, selective fixes and repair attempt limits |
| **Git and packaging** | Git status, staging, commits, documentation drafts, version updates and source ZIPs |
| **Game Studio** | Asset management, image generation, design documents, color palettes, playtest notes and screenshot comparisons |

## Long tasks and recovery

- **Activity** - See the last task checkpoint, validated outputs, missing steps and blocked commands.
- **Dialog recovery** - Open **Inspector → Activity → Configure** on Windows or Linux. Monitor reports dialogs. Automatic can acknowledge recognized single-OK errors. AI Adaptive lets the model decline an acknowledgement.
- **Linux desktops** - Wayland and X11 use AT-SPI. Choose **Check accessibility** to test the connection. Some applications do not expose their dialogs.
- **Blocked commands** - In Automatic or AI Adaptive, a command waiting for a decision can move to Activity while the assistant continues other work.
- **Temporary files** - DeskPilot removes the temporary files that commands and tests of models, agents and reviewers leave behind.
- **Stop All** - Cancel all work in the chat you are looking at, including its running commands and agents.
- **Output checks** - Check whether requested files were created or updated and flag missing evidence before completion.

## Models and context

- **ChatGPT plan** - Sign in from Connections to use a supported ChatGPT plan. Check your plan limits before starting a large task.
- **Claude Code** - Use an installed and signed-in Claude Code as a reviewer or adviser. It counts toward your own Claude plan, and DeskPilot never handles that sign-in.
- **Usage** - Compare requests by model and role, inspect reported cache reads and run a cache test.
- **Connections** — Switch between OpenAI-compatible servers such as llama.cpp, Ollama, LM Studio, vLLM and hosted providers. DeskPilot requires a model endpoint.
- **Model Lab** — Compare responses side by side, run benchmarks, rate models and inspect capabilities, speed and usage.
- **Routing** — Set task-based rules, fallback models and one-turn overrides. Automatic routing can use enabled paid connections.
- **Chat controls** — Adjust temperature, reasoning, sampling presets and system prompts.
- **Context** — Compare estimated prompt, tool, memory and history sizes with provider usage. View reasoning tokens, retry totals and response timing when available.
- **Compaction** — Summarize older turns manually or automatically and keep the original messages searchable. Active instructions and recent reference material stay available across long tasks.

## Memory

- **Memory review** - Inspect proposed facts, approve useful memories and correct outdated information.
- **Project knowledge** — Maintain Markdown indexes, topic files, decisions, lessons and a checkpoint ledger.
- **Recall** — Search by keyword or combine keyword and embedding results. Pin or exclude passages and control cross-project recall.
- **Memory Manager** — Review suggestions, repair references, split large indexes, rebuild the search catalog and restore revisions.

## Chat and workspace

- **Minimalist mode** - Keep Chat history and Inspector open independently. Dictation and read-aloud controls sit beside Send. Speed, time to first token and context usage appear beside or below the message box.
- **Conversations** — Search, branch, pin, favorite and group chats. Shift-click to select a range. Undo accidental deletions.
- **Background replies** — Queue instructions, switch chats with drafts intact and open new replies from a banner. Unread markers identify completed replies.
- **Productivity** — Reuse prompts, snippets, bookmarks, summaries and personas. Open the command palette with **Ctrl+Shift+P**.
- **Export** — Save one chat as Markdown, HTML, PDF or JSON. Export all chats and archived turns as a ZIP with a browsable index, Markdown and JSON.
- **Import** — Save complete chats, with pictures and tool steps, and continue them on another computer. Importing adds chats and never replaces any.
- **Studio modes** — Full keeps project memory. Pure omits the persona and project memory. Both start with tools withheld.
- **Personalization** — Save layouts, customize shortcuts, choose themes and accents, and import or export preferences.
- **Recovery and diagnostics** — Restore drafts, inspect interrupted tasks, check for updates and monitor CPU, RAM and supported GPU statistics.

## Tool reference

Set individual tool permissions to **Allow**, **Ask** or **Off**. Available tools depend on your model, settings and connected services.

| Group | Tools |
| --- | --- |
| Web | SearXNG and Exa search, Firecrawl scraping and URL fetching |
| Files | List folders, search files, read text and PDFs, write files, apply exact edits and revert tracked changes |
| Execution | JavaScript, shell commands, background jobs and process monitoring |
| Desktop | Screenshots and clipboard access |
| Voice and images | dictation into the message box with a local Whisper model, audio transcription, replies read aloud with the included Kokoro voice, and local FLUX or SDXL image generation |
| Planning | Clarifying questions, plans, approvals and task lists |
| Collaboration | Expert consultations, delegation, agent messages, team notes and workflow management |
| Extensions | Model Context Protocol (MCP) tools, resources and prompts, plus reusable `SKILL.md` instructions |

<details>
<summary>Built-in tool names by category</summary>

| Category | Tool names |
| --- | --- |
| Web | `searxng_search`, `exa_search`, `firecrawl_scrape`, `fetch_url` |
| Files | `list_directory`, `search_files`, `read_local_file`, `write_local_file`, `edit_local_file` |
| Execution | `run_javascript`, `run_shell`, `run_background`, `processes` |
| Desktop and media | `capture_screen`, `get_clipboard_text`, `set_clipboard`, `transcribe_audio`, `generate_local_image` |
| Projects and memory | `set_project`, `search_memory`, `memory_note`, `remember`, `read_ledger`, `search_chats`, `read_archive` |
| Planning | `ask_user_question`, `write_plan`, `exit_plan_mode`, `todo_write` |
| Agents | `ask_expert`, `delegate_task`, `check_agents`, `message_agent`, `stop_agent`, `apply_agent_changes`, `team_notes` |
| Workflows | `workflow` — list, inspect, recommend, run, save and check status |
| Skills and MCP | `list_skills`, `load_skill`, `list_mcp_resources`, `read_mcp_resource`, `list_mcp_prompts`, `get_mcp_prompt` |

</details>

## Setup and data

**Manual** - Everything explained in plain words, from the first chat to agents and reviews. Open [DeskPilot-Manual.html](DeskPilot-Manual.html), choose **Download raw file** at the top right and open the downloaded file in your browser. It works offline.

**Windows** - Download and run the installer from the [latest release](https://github.com/shuhdonk/DeskPilot/releases/latest).

**Linux** - Run this line in a terminal, without `sudo` in front. It installs or updates DeskPilot with everything it needs and adds it to your start menu:

```bash
curl -fsSL https://raw.githubusercontent.com/shuhdonk/DeskPilot/main/installer/install-linux.sh | sh
```

In **Settings → Models**, enter your API base URL and key if required, test the connection and select a model. Choose a tool-capable model for agent work.

[Download DeskPilot](https://github.com/shuhdonk/DeskPilot/releases/latest) · [Manual](DeskPilot-Manual.html) · [Windows Installation Instructions](INSTALL_WINDOWS.md) · [Linux Installation Instructions](INSTALL_LINUX.md)

<details>
<summary>Model connections and consultant settings</summary>

![DeskPilot advanced model settings](assets/DeskPilot-Settings.jpg)

</details>

- **Permissions** — File Workspace limits file tools. Shell commands run with your user permissions and can access files outside the workspace.
- **Privacy** — Chats and settings are stored locally. Configured models, embedding servers and other services receive the data needed for their requests.
- **Backups** — DeskPilot stores chats in SQLite with a JSON mirror. Save complete chats, with pictures and tool steps, under **Productivity → Export / import**, and import them on another computer. That file has no project files, settings or keys, so back up your profile and project folders separately.

[MIT License](LICENSE)
