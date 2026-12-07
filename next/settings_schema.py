"""DeskPilot Next — settings SCHEMA (single source of truth).

Why this file exists
--------------------
The Tk settings dialog builds itself as a flat `rows = [...]` list: label text,
help text, type, and validation live in three different places, and every
layout test hard-codes a widget census. Adding a setting meant editing the
dialog, the tests, and the docs.

Here a setting is ONE record. The web UI renders from it; the future Tk dialog
renders from it; tests assert against it. Adding a setting is one entry.

VERIFIED AGAINST the working-copy deskpilot.py (DEFAULT_SETTINGS + SAMPLING_SCHEMA).
No version stamp here on purpose - test_settings_schema.py re-checks every key and
range against the live app on every run, so this list cannot rot:
  * sampler fields are BLANK STRINGS by default ("omit = server default"), not
    numbers. A blank must round-trip as blank or the "Sent:" note changes meaning.
  * off-values suppress the key: top_k 0, min_p 0, repetition_penalty 1.0,
    presence/frequency 0. seed is blank (None) because 0 is a VALID seed.
  * ranges come from SAMPLING_SCHEMA: top_p 0-1, top_k 0-400, min_p 0-1,
    repetition 1-2, presence/frequency -2..2, seed 0-2147483647.
  * turn_time_limit default is 0 (no limit), chat_render_window 120,
    tool_keep_verbatim 12, tool_nudge_every 20, project_memory_chars 8000.

Field record:
    key      - exact key in deskpilot_settings.json
    label    - short human name
    help     - ONE sentence under the field (never crammed into the label)
    type     - text | password | int | float | sampler | bool | path
    default  - value used when the key is absent
    unit     - optional suffix
    min/max  - numeric bounds; validated INLINE, never with a modal
    advanced - hidden behind "Show advanced"

Deliberately EXCLUDED (own panels / pure view state):
    window_geometry, sidebar_width, sidebar_collapsed, model_history,
    prompt_preview_geometry, mcp_bar_expanded,
    expert_model_history, tool_permissions.

    (spellcheck_words used to be on that list, which is how the web window ended up
    able to TOGGLE spell check but not manage the dictionary the toggle uses. It is a
    `type="list"` field now.)
    skills_enabled and mcp_servers are LISTS, not scalar fields: they are edited
    by the Skills / MCP panels (`kind` sections) and written by the bridge, so
    they never appear as form fields. The same goes for `endpoints` and `agent_team`
    (the Team panel).
"""

from __future__ import annotations

SAMPLING_SECTION = "sampling_defaults"


def _s(key, label, help_text, default="", lo=None, hi=None, is_int=False):
    return dict(key=key, label=label, help=help_text, type="sampler",
                default=default, min=lo, max=hi, int=is_int, unit=None,
                store="sampling")


SECTIONS = [
    {
        "id": "connection",
        "title": "Connection",
        "subtitle": "Where DeskPilot talks to the model server.",
        # A custom panel: the saved-profile dropdown, the OpenRouter checkbox and its
        # paste box live here, drawn by renderConnectionPanel() around these fields.
        "kind": "connection",
        "fields": [
            dict(key="server_url", label="Server URL", type="text",
                 default="http://localhost:11434/v1",
                 help="OpenAI-compatible base URL, ending in /v1."),
            dict(key="api_key", label="API Key", type="password",
                 default="gemma-local",
                 help="Sent as the bearer token. Local servers usually accept any value."),
            dict(key="model_name", label="Model Name", type="text",
                 default="gemma3", refresh="models", suggest="model_history",
                 help="Exact model id the server advertises."),
            dict(key="provider_routing", label="Provider routing", type="text",
                 default="",
                 help="Routers only (OpenRouter). Blank = let the router choose, which "
                      "weighs price, speed and reliability. Or: order=deepseek,fireworks "
                      "· only=deepseek · ignore=azure · quant=fp8,fp16 · "
                      "sort=price|throughput|latency · nofallback · zdr. "
                      "One model id can be served by many providers at different "
                      "quantizations and prices."),
            dict(key="context_window_override", label="Context window", type="int",
                 default=0, min=0,
                 help="0 = auto-detect from the server. Set it only if detection is wrong."),
            dict(key="max_tokens", label="Max tokens per reply", type="int",
                 default=0, min=0,
                 help="0 = server default."),
            dict(key="turn_time_limit", label="Turn time limit", type="int",
                 default=0, min=0, unit="s",
                 help="0 = no limit; otherwise the turn is cancelled when it runs over."),
        ],
    },
    {
        "id": "sampling",
        "title": "Sampling",
        "subtitle": "Applied to every chat unless a chat overrides it. Blank = server default.",
        "fields": [
            _s("top_p", "Top P", "Nucleus sampling. Blank = server default.", "", 0.0, 1.0),
            _s("top_k", "Top K", "0 = off. Blank = server default.", "", 0, 400, True),
            _s("min_p", "Min P", "0 = off. Blank = server default.", "", 0.0, 1.0),
            _s("repetition_penalty", "Repetition penalty", "1.0 = off.", "", 1.0, 2.0),
            _s("presence_penalty", "Presence penalty", "-2 to 2. 0 = off.", "", -2.0, 2.0),
            _s("frequency_penalty", "Frequency penalty", "-2 to 2. 0 = off.", "", -2.0, 2.0),
            _s("seed", "Seed", "Blank = random. Set it to make a run repeatable.",
               "", 0, 2147483647, True),
            # ⚠ These three are TOP-LEVEL settings, NOT entries in sampling_defaults.
            # The app reads them with settings.get("show_sampling_note", True) etc.
            # Putting them in the sampling section must NOT route them into the
            # sampler dict - that is why `store` is explicit per field.
            dict(key="show_sampling_note", label="Show what was sent", type="bool", default=True,
                 store="top",
                 help="One note per prompt listing the sampling values actually sent."),
            dict(key="studio_tools_off", label="Studio withholds tools", type="bool", default=True,
                 store="top",
                 help="Studio chats get no tool schemas; per-tool grants can re-admit one."),
            dict(key="studio_sampling", label="Studio loosens sampling", type="bool", default=True,
                 store="top",
                 help="Studio chats use a looser top_k/temperature for more varied text."),
            # An action, not a setting: type="probe" makes the UI render a button and
            # apply_values() skip it entirely. It lives HERE because the classic dialog
            # put "Verify parameters" under Sampling - it interrogates the values above
            # it, and a user looking for it would look there.
            dict(key="_verify_sampling", label="Verify parameters", type="probe",
                 default="",
                 help="Sends a few bounded probe requests and reports whether the "
                      "server accepts each sampling key and whether the output looks "
                      "like your settings are live. Evidence only - it changes nothing."),
        ],
    },
    {
        "id": "conversation",
        "title": "Conversation",
        "subtitle": "When context is summarised, handed off, or trimmed.",
        "fields": [
            dict(key="handoff_threshold_pct", label="Handoff threshold", type="int",
                 default=75, min=0, max=100, unit="%",
                 help="Summarise into a handoff note at this context usage. 0 = off."),
            dict(key="handoff_rearm_pct", label="Handoff re-arm", type="int",
                 default=10, min=0, max=100, unit="%",
                 help="Gauge must grow this much again before another handoff. 0 = every step."),
            dict(key="handoff_notes_dir", label="Handoff notes folder", type="path", default="",
                 help="Blank = deskpilot_data/handoff_notes next to the app."),
            dict(key="compaction_threshold", label="Compaction threshold", type="int",
                 default=70, min=0, max=100, unit="%",
                 help="Fold old turns into a summary at this usage. 0 = off."),
            dict(key="compaction_keep_recent", label="Keep recent messages", type="int",
                 default=30, min=0,
                 help="Most-recent messages kept verbatim when compacting."),
            dict(key="chat_render_window", label="Render window", type="int",
                 default=120, min=0,
                 help="Messages drawn per chat view. 0 = all (slow on long chats)."),
            dict(key="tool_keep_verbatim", label="Tool results in full", type="int",
                 default=12, min=0,
                 help="Newest tool results sent in full; older ones are stubbed. 0 = off."),
            dict(key="tool_nudge_every", label="Tool nudge interval", type="int",
                 default=20, min=0,
                 help="Advisory efficiency note every N tool steps. Never ends a turn. 0 = off."),
            dict(key="project_memory_chars", label="Project memory budget", type="int",
                 default=8000, min=0,
                 help="Characters of the workspace MEMORY.md injected per request. 0 = off."),
            dict(key="project_memory_file", label="Project memory file", type="path", default="",
                 help="Blank = <workspace>/MEMORY.md."),
        ],
    },
    {
        "id": "workspace",
        "title": "Workspace",
        "subtitle": "Where files and skills are read from.",
        "fields": [
            dict(key="file_workspace", label="File workspace", type="path", default="",
                 help="Confines read/write_local_file to this folder. Blank = unrestricted."),
            dict(key="skills_dir", label="Skills folder", type="path", default="",
                 help="Extra folder scanned for Agent Skills. Blank = defaults only."),
        ],
    },
    {
        "id": "prompt",
        "title": "System prompt",
        "subtitle": "The editable SYSTEMPROMPT.md, and what the model actually receives",
        "kind": "prompt",
        # Not a form: a full editor, driven by the bridge's
        # prompt_get/prompt_save/prompt_release/prompt_toggle, which delegate to the
        # app's own save_prompt_text() contract. This section owns
        # custom_system_prompt and custom_system_prompt_enabled outright - they are
        # deliberately absent from Appearance so one setting has one control.
        "fields": [],
    },
    {
        "id": "skills",
        "title": "Skills",
        "subtitle": "Install Agent Skills and choose which ones the model may use.",
        # `kind` sections carry NO fields. The web UI renders a custom panel and
        # talks to the bridge; the same schema still drives the nav and the tests.
        "kind": "skills",
        "fields": [],
    },
    {
        "id": "mcp",
        "title": "MCP servers",
        "subtitle": "External stdio servers whose tools join the permission bar.",
        "kind": "mcp",
        "fields": [],
    },
    {
        "id": "tools",
        "title": "Tools & keys",
        "subtitle": "Search, scraping and the network guard.",
        "fields": [
            dict(key="searxng_url", label="SearXNG URL", type="text", default="",
                 help="Blank = derive from the server host on port 8080."),
            dict(key="exa_api_key", label="Exa API key", type="password", default="",
                 help="Blank disables the exa_search tool."),
            dict(key="firecrawl_api_key", label="Firecrawl API key", type="password", default="",
                 help="Blank disables the firecrawl_scrape tool."),
            dict(key="allow_local_network", label="Allow LAN addresses", type="bool", default=False,
                 help="Lets fetch_url reach localhost/LAN. Off blocks SSRF-style targets."),
            dict(key="spellcheck_enabled", label="Spellcheck input", type="bool", default=False,
                 help="Underline suspected misspellings in the input box (needs pyspellchecker)."),
            dict(key="shell_allowlist", label="Command allowlist", type="list",
                         default=[], split_commas=False, sort_entries=False,
                         help="Commands that skip the permission prompt, one per line as "
                              "project::prefix - e.g. DeskPilot::git status. A prefix only "
                              "ever approves a SINGLE command: anything with && | ; > or a "
                              "line break still asks. An entry naming an interpreter "
                              "(python, node, powershell) approves arbitrary code, so add "
                              "those knowingly. Never overrides a tool set to Off."),
            dict(key="spellcheck_words", label="Spell-check dictionary", type="list",
                 default=[],
                 help="Words you added so they stop being flagged - one per line. "
                      "Right-clicking an underlined word in the message box adds to "
                      "this same list."),
        ],
    },
    {
        "id": "subagents",
        "title": "Subagents",
        "subtitle": ("Extra models a subagent can be pinned to. With none, every "
                     "child runs on the primary model."),
        # `kind` sections carry NO fields; the web UI renders a custom panel and
        # talks to the bridge (same pattern as skills / mcp).
        "kind": "endpoints",
        "fields": [],
    },
    # v1.2.147: the nine agents (it replaced Batch G's "Agent presets").
    {
        "id": "team",
        "title": "Team",
        "subtitle": ("Your nine agents. Everything here is optional: an agent with no role does "
                     "whatever the assistant needs. Give one a role and the assistant picks it "
                     "for jobs that fit."),
        "kind": "team",
        "fields": [],
    },
    {
        "id": "agentteam",
        "title": "Agent team",
        "subtitle": "How background agents reach you, and what they share.",
        "fields": [
            dict(key="agent_notify", label="Nudge me when an agent needs me", type="bool",
                 default=True,
                 help="Flashes DeskPilot on the taskbar (and plays the dialog chime, if that is "
                      "on) when an agent waits for your OK, looks stuck, or asks a question "
                      "while auto-wake is off. Only while DeskPilot is not in front; at most "
                      "once every 20 seconds."),
            dict(key="agent_max_tokens", label="Agent reply limit", type="int",
                 default=32768, min=0, unit="tokens",
                 help="The most one agent reply may use, thinking included. Higher lets an agent "
                      "think and write more, and can cost more. 0 = the model's own limit. "
                      "Anything from 1 to 1023 counts as 1024. The reviewers have no limit."),
            dict(key="agent_team_notes", label="Shared team notes (TEAM_NOTES.md)", type="bool",
                 default=False,
                 help="Lets the assistant keep a short notes file of shared conventions (one "
                      "per project) that every agent is given with its task. Agents read it; "
                      "only the assistant writes it."),
            # SOW 2026-12-06 H6. `check` = a live check the window runs as you type (and Save
            # refuses a value that fails it) - see settings_window.check_folders.
            dict(key="agents_dir", label="Agents folder", type="path", default="",
                 check="agent_folders",
                 help="Where the agents work: each team member (Julie, Shawn, Sydney, ...) gets "
                      "its own subfolder here and copies the files it works on into it. Pick a "
                      "folder in your working directory, e.g. ...\\DeskPilot_Working_Directory\\"
                      "Agents. Blank = a folder inside the app, which a reinstall wipes."),
            dict(key="deskpilot_source_dir", label="DeskPilot source folder", type="path",
                 default="", check="agent_folders",
                 help="Where DeskPilot's own source files are (deskpilot.py, web_main.py, "
                      "web_ui.html). Agents working on DeskPilot copy from here - never from "
                      "the running app - and their changes are applied back here. Blank = the "
                      "running app's own folder."),
            dict(key="agent_review", label="Review agent work", type="bool", default=True,
                 help="When an agent finishes changing files, review agents read its changes "
                      "and report bugs before the assistant is told the work is ready. They "
                      "only report - they never change anything. Reviewer-<model> runs on the "
                      "assistant's own model."),
            dict(key="agent_review_consultant", label="Use the consultant as second reviewer",
                 type="bool", default=True,
                 help="Adds a second reviewer on the Consultant model (when one is set up). "
                      "This SENDS THE CHANGED CODE to the consultant's provider (for example "
                      "Google or OpenRouter). Off = only the assistant's own model reviews."),
        ],
    },
    {
        "id": "consultant",
        "title": "Consultant",
        "subtitle": "The optional second-opinion model (ask_expert).",
        "fields": [
            dict(key="expert_server_url", label="Consultant URL", type="text", default="",
                 help="Any OpenAI-compatible endpoint. Blank disables ask_expert."),
            dict(key="expert_api_key", label="Consultant key", type="password", default="",
                 help="Never reuses the primary API key."),
            dict(key="expert_model", label="Consultant model", type="text", default="",
                 refresh="expert_models", suggest="expert_model_history",
                 help="Use the model list, do not guess. Blank disables ask_expert."),
        ],
    },
    {
        "id": "appearance",
        "title": "Appearance",
        "subtitle": "Font size and voice.",
        "fields": [
            dict(key="ui_font_size", label="UI font size", type="int",
                 default=12, min=8, max=20, unit="px",
                 help="Base size for the whole interface."),
            dict(key="chat_font_size", label="Chat font size", type="int",
                 default=13, min=8, max=24, unit="px",
                 help="Size of the conversation text only. UI font size scales the rest."),
            dict(key="notify_sound", label="Chime when a dialog needs you", type="bool",
                 default=True, store="top",
                 help="A faint beep if a question, plan approval or permission prompt opens "
                      "while DeskPilot is minimized or behind another window. Silent when the "
                      "window is already in front."),
            # custom_system_prompt / _enabled are NOT fields here. They belong to the
            # System prompt panel, which edits the real file and writes the persona
            # back through save_prompt_text(). Leaving a checkbox and a raw textarea
            # here put two controls on one setting in the same window - they can
            # disagree on screen and nothing says which one wins.
            dict(key="tts_enabled", label="Text-to-speech", type="bool", default=False,
                 help="Speak replies aloud with the local Kokoro voice."),
        ],
    },
]


# ── flat lookup helpers ──────────────────────────────────────────────────────
FIELDS = {}
for _sec in SECTIONS:
    for _f in _sec["fields"]:
        _f["section"] = _sec["id"]
        # `store` decides WHERE the value lives: "sampling" = inside the
        # sampling_defaults dict; "top" = a top-level settings key. Section
        # membership alone is NOT enough - the sampling section contains both
        # sampler entries and top-level toggles (show_sampling_note, studio_*).
        _f.setdefault("store", "top")
        FIELDS[_f["key"]] = _f


def _num(raw):
    """Parse a numeric field, tolerating blanks and junk. Returns (value|None, ok)."""
    if raw is None:
        return None, True
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == "":
            return None, True
    try:
        return float(raw), True
    except (TypeError, ValueError):
        return None, False


def coerce(key, value):
    """Turn a UI-supplied value into the type the settings dict expects.

    Returns (value, error_or_None). Errors are rendered INLINE next to the
    field, not in a modal - that was the main complaint about the old dialog.
    """
    f = FIELDS.get(key)
    if f is None:
        return value, None

    t = f["type"]
    if t == "bool":
        if isinstance(value, bool):
            return value, None
        return str(value).strip().lower() in ("1", "true", "yes", "on"), None

    if t in ("int", "float", "sampler"):
        raw = "" if value is None else str(value).strip()
        if raw == "":
            # Blank is meaningful for samplers (omit = server default) and for seed.
            return ("" if t == "sampler" else (None if f.get("default") is None else f["default"])), None
        num, ok = _num(raw)
        if not ok:
            return None, f"{f['label']} must be a number."
        if t == "int":
            if num != int(num):
                return None, f"{f['label']} must be a whole number."
            num = int(num)
        elif f.get("int"):
            num = int(round(num))
        lo, hi = f.get("min"), f.get("max")
        if lo is not None and num < lo:
            return None, f"{f['label']} must be at least {lo:g}."
        if hi is not None and num > hi:
            return None, f"{f['label']} must be at most {hi:g}."
        return num, None

    if t == "list":
        # One entry per line. Commas are ALSO split, but only for fields that opt in -
        # `split_commas` defaults to True because spellcheck_words predates the option and
        # pasting a comma-separated word list is normal there. It is WRONG for
        # shell_allowlist: an entry is a command prefix, and command prefixes contain commas
        # legitimately (`pytest -k "a,b"`, `git log --format="%h,%s"`, PowerShell lists).
        #
        # Measured on this tree before the fix, typing `DeskPilot::pytest -k "test_a,test_b"`
        # produced ['DeskPilot::pytest -k "test_a', 'test_b"']; parse_shell_allowlist dropped
        # the second fragment for having no `::` and kept the first, and shell_prefix_match
        # then APPROVED `pytest -k "test_a anything"` - a word-boundary match on a truncated
        # prefix. So the failure is not fail-closed: an entry meant to allow one exact command
        # silently became a rule allowing anything starting with the fragment. A permission
        # list must never widen itself as a side effect of text normalisation.
        #
        # `sort_entries` likewise defaults to True (the historical behaviour, and desirable for
        # a dictionary). Order is not load-bearing for matching - shell_prefix_match takes the
        # LONGEST match, not the first - but reordering a user's security rules on every save
        # makes the field hard to read against what they typed.
        parts = []
        if isinstance(value, (list, tuple)):
            # A list can arrive directly (a round-trip, or a programmatic caller).
            # str()-ing it would produce "['a', 'b']" and the comma split below would
            # then yield "['a'" and " 'b']" - silently corrupting the dictionary with
            # bracket-and-quote fragments. Measured before this branch existed.
            parts = [str(x) for x in value]
        else:
            split_commas = bool(f.get("split_commas", True))
            for chunk in ("" if value is None else str(value)).split("\n"):
                parts.extend(chunk.split(",") if split_commas else [chunk])
        out, seen = [], set()
        for p in parts:
            w = p.strip()
            if w and w.lower() not in seen:
                seen.add(w.lower())
                out.append(w)
        if f.get("sort_entries", True):
            out = sorted(out, key=str.lower)
        return out, None

    raw = "" if value is None else str(value)
    if not f.get("multiline"):
        raw = raw.strip()
    return raw, None


def build_payload(settings):
    """What the web UI receives: schema + current values. No secrets are redacted
    here - the payload never leaves the process; it is injected into the HTML."""
    values = {}
    sampling = settings.get(SAMPLING_SECTION) if isinstance(settings.get(SAMPLING_SECTION), dict) else {}
    for sec in SECTIONS:
        for f in sec["fields"]:
            k = f["key"]
            if f.get("store") == "sampling":
                v = sampling.get(k, f["default"])
            else:
                v = settings.get(k, f["default"])
            if isinstance(v, list):
                # A list field is edited as one-entry-per-line text.
                v = "\n".join(str(x) for x in v)
            values[k] = "" if v is None else v
    # Suggestion lists for refreshable fields (previously-used model names). These
    # are deliberately NOT form fields - the user never edits a history list - but the
    # UI needs them so the model dropdown still offers something when the server is
    # down, which is what the Tk combobox did by merging history into its values.
    suggest = {}
    for sec in SECTIONS:
        for f in sec["fields"]:
            skey = f.get("suggest")
            if skey:
                lst = settings.get(skey)
                suggest[f["key"]] = [h for h in (lst or []) if isinstance(h, str)]
    return {"sections": SECTIONS, "values": values, "suggest": suggest,
            "sampling_section": SAMPLING_SECTION}


def apply_values(settings, incoming):
    """Write validated values back. Returns (settings, errors_by_key)."""
    errors = {}
    sampling = settings.get(SAMPLING_SECTION)
    if not isinstance(sampling, dict):
        sampling = {}
        settings[SAMPLING_SECTION] = sampling

    for key, raw in incoming.items():
        f = FIELDS.get(key)
        if f is None:
            continue
        if f.get("type") == "probe":
            # A probe is an ACTION rendered as a button, not a value. The UI sends the
            # whole form on Save, so without this skip it would write a junk key into
            # the settings file on every save.
            continue
        val, err = coerce(key, raw)
        if err:
            errors[key] = err
            continue
        if f.get("store") == "sampling":
            sampling[key] = val
        else:
            settings[key] = val
    return settings, errors
