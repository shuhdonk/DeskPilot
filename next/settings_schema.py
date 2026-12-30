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
    more     - optional longer help, behind the row's "?"
    panel    - edited by that panel, not drawn as a form row (see SECTIONS)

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
    (the Agents page).
"""

from __future__ import annotations

import math

SAMPLING_SECTION = "sampling_defaults"


def _s(key, label, help_text, default="", lo=None, hi=None, is_int=False):
    return dict(key=key, label=label, help=help_text, type="sampler",
                default=default, min=lo, max=hi, int=is_int, unit=None,
                store="sampling")


# v1.2.156: seven pages. A page is a list of GROUPS, drawn top to bottom. A group holds fields, or
# a `kind` the web page draws itself (connections, skills, ...), or both. `advanced` groups start
# folded. `help` is the one line always on screen; `more` is the long version behind the "?".
# A field with `panel` is edited by that panel through its own bridge calls: it stays a FIELD (same
# validation, same key) but is never drawn as a form row and never sent by the form's Save.
SECTIONS = [
    {
        "id": "models", "title": "Models", "icon": "plug",
        "subtitle": "Choose the model for each role and adjust how it responds.",
        "groups": [
            {"id": "connections", "title": "", "kind": "connections",
             "words": "connection server url api key model name openrouter provider routing profile "
                      "saved switch context window max tokens per reply test",
             "label": "Connections",
             "fields": [
                 dict(key="server_url", label="Server URL", type="text", panel="connections",
                      default="http://localhost:11434/v1", help="Ends in /v1."),
                 dict(key="api_key", label="API key", type="password", panel="connections",
                      default="gemma-local", help="Local servers usually accept any value."),
                 dict(key="model_name", label="Model", type="text", panel="connections",
                      default="gemma3", refresh="models", suggest="model_history",
                      help="The exact model ID the server lists."),
                 dict(key="provider_routing", label="Provider routing", type="text",
                      panel="connections", default="",
                      help="OpenRouter only. Blank lets the router choose.",
                      more="For example: order=deepseek,fireworks · only=deepseek · ignore=azure · "
                           "quant=fp8,fp16 · sort=price|throughput|latency · nofallback · zdr. "
                           "One model ID can be served by many providers at different "
                           "quantizations and prices."),
                 dict(key="context_window_override", label="Context window", type="int",
                      panel="connections", default=0, min=0, unit="tokens",
                      help="0 = ask the server. Set it only if that is wrong."),
                 dict(key="max_tokens", label="Max tokens per reply", type="int",
                      panel="connections", default=0, min=0, unit="tokens",
                      help="0 = the server's own limit."),
             ]},
            {"id": "modeladv", "title": "Main chat sampling", "advanced": True,
             "note": "Shared defaults", "label": "Main chat sampling",
             "words": "main model settings parameters top p top k penalties seed",
             "fields": [
                 _s("top_p", "Top P", "Nucleus sampling, 0 to 1. Blank = server default.",
                    "", 0.0, 1.0),
                 _s("top_k", "Top K", "0 = off. Blank = server default.", "", 0, 400, True),
                 _s("min_p", "Min P", "0 = off. Blank = server default.", "", 0.0, 1.0),
                 _s("repetition_penalty", "Repetition penalty",
                    "1.0 = off. Blank = server default.", "", 1.0, 2.0),
                 _s("presence_penalty", "Presence penalty", "-2 to 2. 0 = off.", "", -2.0, 2.0),
                 _s("frequency_penalty", "Frequency penalty", "-2 to 2. 0 = off.", "", -2.0, 2.0),
                 _s("seed", "Seed", "Blank = random. Set it to make a run repeatable.",
                    "", 0, 2147483647, True),
                 # An action, not a setting: apply_values() skips it.
                 dict(key="_verify_sampling", label="Verify parameters", type="probe", default="",
                      help="Checks that the server accepts these sampling values.",
                      more="Sends a few bounded probe requests and reports whether the server "
                           "accepts each sampling key and whether the output looks like your "
                           "settings are live. Evidence only - it changes nothing."),
                 # The following flags are TOP-LEVEL settings, not entries in sampling_defaults.
                 dict(key="show_sampling_note", label="Show what was sent", type="bool",
                      default=True, store="top",
                      help="One note per prompt with the sampling values sent."),
             ]},
            {"id": "consultant", "title": "Consultant models", "kind": "consultant",
             "help": "Choose up to two models for advice and delegated work. Settings are saved per connection and model.",
             "words": "second opinion ask_expert expert thinking reasoning effort parameters overrides sampling temperature top p top k", "label": "Consultant",
             "fields": [
                 dict(key="expert_server_url", label="Consultant URL", type="text", default="",
                      panel="consultant", help="Any OpenAI-compatible server."),
                 dict(key="expert_api_key", label="Consultant key", type="password", default="",
                      panel="consultant", help="Kept separate from your connections."),
                 dict(key="expert_model", label="Consultant model", type="text", default="",
                      panel="consultant", refresh="expert_models", suggest="expert_model_history",
                      help="Blank turns the consultant off."),
             ]},
            {"id": "claude", "title": "Claude Code", "kind": "claude",
             "help": "Your own Claude Code program on this PC, on your Claude plan. Choose it as a reviewer under Agents > Reviews.",
             "words": "claude anthropic opus sonnet plan subscription reviewer consultant advice", "label": "Claude Code",
             "fields": [
                 dict(key="claude_model", label="Model", type="choice", default="opus", choices=[("opus", "Opus"), ("sonnet", "Sonnet")],
                      help="Opus finds more. Sonnet uses less of your plan."),
                 dict(key="claude_effort", label="Reasoning effort", type="choice", default="medium",
                      choices=[("low", "Low"), ("medium", "Medium"), ("high", "High")], help="More effort takes longer and uses more of your plan."),
                 dict(key="claude_consult", label="Let the main model ask it for advice", type="bool", default=False,
                      help="Sends the question and the files it names to Anthropic.",
                      more="Works like the consultants above: only on request, up to five times for each message, and your permission for "
                           "asking an expert applies. DeskPilot never sees your sign-in and never uses an API key. It shares your "
                           "plan's limits with everything else you do in Claude."),
             ]},
            {"id": "subagents", "title": "Extra models for agents", "kind": "endpoints",
             "help": "Optional connections for delegated work. Edit a connection here and assign it in Agents.",
             "words": "subagents endpoint pin second model", "label": "Extra models for agents",
             "fields": []},
            {"id": "execution", "title": "Chat execution limits", "advanced": True,
             "note": "Concurrent tools and turn length",
             "fields": [
                 dict(key="parallel_commands", label="Concurrent shell commands", type="int",
                      default=2, min=1, max=4,
                      help="Lead chat only. Overlap commands with declared, independent resources and Always permission. Set to 1 for sequential execution."),
                 dict(key="parallel_reads", label="Concurrent local reads", type="int",
                      default=3, min=1, max=4,
                      help="Lead chat only. Up to 4 independent reads at once. Use 1 for sequential execution."),
                 dict(key="turn_time_limit", label="Turn time limit", type="int",
                      default=0, min=0, unit="seconds",
                      help="Stops a turn that runs longer than this. 0 = no limit."),
             ]},
            {"id": "studiomodel", "title": "Studio chats", "advanced": True,
             "note": "Tools and sampling",
             "fields": [
                 dict(key="studio_tools_off", label="Studio withholds tools", type="bool",
                      default=True, store="top",
                      help="Studio chats get no tools unless you grant one."),
                 dict(key="studio_sampling", label="Studio loosens sampling", type="bool",
                      default=True, store="top",
                      help="Studio chats use looser sampling for more varied text."),
             ]},
        ],
    },
    {
        "id": "agents", "title": "Agents", "icon": "users",
        "subtitle": "Your nine agents, and how their work is checked.",
        "groups": [
            {"id": "team", "title": "The team", "kind": "team",
             "help": "All optional. An agent with no role does whatever the assistant needs.",
             "words": "team agent role instructions", "label": "The team", "fields": []},
            {"id":"tester", "title":"Independent adversarial testing", "fields":[
                dict(key="adversarial_enabled", label="Test main edits independently", type="bool", default=False,
                     help="Requires main review and Always allow file reads. Sends requirements and source excerpts to the selected model for planning and verification. Up to two additional paid requests per review. No shell or project code execution."),
                dict(key="adversarial_model", label="Testing model", type="choice", default="main",
                     choices=[("main","Main"),("consultant","Consultant 1"),("consultant2","Consultant 2")], help="Uses this connection only. Missing routes block completion."),
                dict(key="adversarial_effort", label="Reasoning effort", type="choice", default="default",
                     choices=[(x,x) for x in ("default","minimal","low","medium","high","xhigh")], help="Provider default unless supported and selected."),
                dict(key="adversarial_seconds", label="Total time budget",type="int", default=120,min=15,max=600,unit="seconds",help="15–600 seconds including replay."),
                dict(key="adversarial_tools", label="Permitted checks",type="choice",default="both",
                     choices=[("source","Source + bounded predicates"),("scenario","Fake release scenarios"),("both","Both")], help="Frozen text and single-function integer predicates, or synthetic gate checks. Synthetic/static evidence alone cannot verify behavior. Never grants tool access.") ]},
            {"id": "review", "title": "Reviews", "kind": "reviewers", "fields": [
                 dict(key="reviewer_1", label="First reviewer", type="choice", default="main", connections=True,
                      choices=[("main", "Main model"), ("consultant", "Consultant 1"), ("consultant2", "Consultant 2"), ("claude", "Claude Code")],
                      help="Checks agents' work and the assistant's own edits. Pick any of your saved models.",
                      more="Used wherever a review is switched on below. A choice that is not set up does not review, and no "
                           "other model takes its place."),
                 dict(key="reviewer_2", label="Second reviewer", type="choice", default="consultant", connections=True,
                      choices=[("main", "Main model"), ("consultant", "Consultant 1"), ("consultant2", "Consultant 2"), ("claude", "Claude Code"), ("off", "Off")],
                      help="A second opinion. Its provider GETS THE CHANGED CODE (with Claude Code, that is Anthropic).",
                      more="Works on its own, next to the first. The same model twice counts as one reviewer. A paid model "
                           "costs money for every review."),
                 dict(key="reviewer_3", label="Third reviewer", type="choice", default="off", connections=True,
                      choices=[("main", "Main model"), ("consultant", "Consultant 1"), ("consultant2", "Consultant 2"), ("claude", "Claude Code"), ("off", "Off")],
                      help="One more opinion, if you want it. Its provider GETS THE CHANGED CODE too.",
                      more="A review is done when the slowest reviewer is done."),
                 dict(key="reviewer_backup", label="Backup reviewer", type="choice", default="off", connections=True,
                      choices=[("main", "Main model"), ("consultant", "Consultant 1"), ("consultant2", "Consultant 2"), ("claude", "Claude Code"), ("off", "Off")],
                      help="Steps in when a reviewer cannot finish, for example without usage left or when its server does not answer. Its provider then GETS THE CHANGED CODE.",
                      more="Once in each review. A slow reviewer is not replaced, and neither is one that you cancel. Pick a model that is "
                           "not a reviewer already."),
                 dict(key="skip_plan_titles",label="Skip ChatGPT title requests",type="bool",default=False,
                      help="Use the opening message as the chat title to save a plan request."),
                 dict(key="lead_acceptance", label="Require lead acceptance for delegated edits", type="bool", default=False,
                      help="The lead defines scope and checks, then records evidence before applying agent edits.",
                      more="Use for new jobs. Read-only work and manual Apply are unchanged. Run a fresh assignment after restart. Visual work needs rendered evidence. No extra reviewer is started."),
                 dict(key="agent_review", label="Review agent work", type="bool", default=True,
                      help="Review agents report bugs before work is called ready.",
                      more="When an agent finishes changing files, review agents read its changes "
                           "and report bugs before the assistant is told the work is ready. They "
                           "only report - they never change anything."),
                 dict(key="agent_review_shell", label="Reviewers may run commands",
                      type="bool", default=True,
                      help="In a throwaway copy, deleted afterwards.",
                      more="Lets a reviewer run the tests or a short script to prove a bug, as a "
                           "hired agent can. Each reviewer gets its own copy of the work and its "
                           "commands start there, but they run with your account like any "
                           "command. So run_shell's setting applies: Always allow runs anything; "
                           "Ask runs only commands on that project's shell allowlist (nobody is "
                           "there to approve others); Off runs nothing. Off here = reviewers only "
                           "read."),
             ]},
            # v1.2.177: the same reviewers, checking the assistant's OWN edits
            {"id": "mainreview", "title": "Review the assistant's edits", "fields": [
                 dict(key="main_review", label="Review the assistant's own edits", type="bool",
                      default=True,
                      help="After each turn that changes files, reviewers check the changes.",
                      more="The changed files are copied to a review folder (before and after) "
                           "and checked in the background by the reviewers chosen above, each in "
                           "its own conversation. Changes made by commands and scripts are found too, by "
                           "comparing the project folder with a copy of its text files taken "
                           "before the turn. They only report; they never change anything."),
                 dict(key="main_review_rounds", label="Review rounds per message", type="int",
                      default=2, min=1, max=10, unit="rounds",
                      help="Reviews per message you send; fixes after that are not reviewed.",
                      more="The first review checks what the assistant did for your message. If "
                           "it fixes the findings, that fix is reviewed too, and so on, up to this "
                           "many reviews. Your next message starts a new count. If a review has small points "
                           "(nits) only, the fixes start no new round: they are reviewed with the next changes."),
                 dict(key="main_review_send", label="Send findings to the assistant",
                      type="bool", default=True,
                      help="Off = you see the findings; the assistant does not.",
                      more="On: findings reach the assistant at its next step, or wake it to fix "
                           "them when it is idle (auto-wake and its hourly limit apply). Off: the "
                           "review is shown to you only."),
                 dict(key="main_review_shell", label="Reviewers may run commands",
                      type="bool", default=True,
                      help="In a throwaway copy of the project's text files, deleted afterwards.",
                      more="run_shell's own setting still applies: Ask runs only commands on the "
                           "project's shell allowlist; Off runs nothing."),
             ]},
            {"id": "agentteam", "title": "Working together", "fields": [
                 dict(key="agent_notify", label="Nudge me when an agent needs me", type="bool",
                      default=True,
                      help="Flashes DeskPilot on the taskbar.",
                      more="Also plays the dialog chime, if that is on. Happens when an agent "
                           "waits for your OK, looks stuck, or asks a question while auto-wake is "
                           "off. Only while DeskPilot is not in front, at most once every 20 "
                           "seconds."),
                 dict(key="agent_team_notes", label="Shared team notes", type="bool",
                      default=False,
                      help="Gives every agent the project's TEAM_NOTES.md.",
                      more="Lets the assistant keep a short notes file of shared conventions (one "
                           "per project) that every agent is given with its task. Agents read "
                           "it; only the assistant writes it."),
             ]},
            {"id": "agentadv", "title": "Advanced", "advanced": True,
             "note": "reply limit, folders", "fields": [
                 dict(key="agent_max_steps", label="Agent step limit", type="int",
                      default=40, min=0, blank=0, unit="steps",
                      help="Tool steps one agent may take on a task. Blank or 0 = unlimited.",
                      more="Step limits and cumulative token limits are independent."),
                 dict(key="agent_task_tokens", label="Agent task token limit", type="int",
                      default=0, min=0, blank=0, unit="tokens",
                      help="Total input and output per delegated task, including repeated input. 0 = unlimited.",
                      more="Checked after each response. A follow-up starts a new budget. "
                           "With no step or token limit, a stuck agent can keep using paid requests."),
                 dict(key="review_task_tokens", label="Reviewer token limit", type="int",
                      default=0, min=0, blank=0, unit="tokens",
                      help="Total input and output per reviewer per round. 0 = unlimited.",
                      more="Counts repeated input. At the limit, the reviewer gets one final request "
                           "to report findings without tools."),
                 dict(key="agent_autowake_max_per_hour", label="Auto-wake limit", type="int",
                      default=6, min=0, blank=0, unit="per hour",
                      help="Turns your agents' reports may start on their own, per chat per hour. "
                           "Blank or 0 = unlimited.",
                      more="When agents finish, their reports start a new turn for the assistant "
                           "without you typing. Past this many in an hour it waits for your next "
                           "message instead. Unlimited lets a delegate-review-edit loop run "
                           "unattended, which can use a lot of tokens with nobody watching."),
                 dict(key="agent_review_max_steps", label="Reviewer step limit", type="int",
                      default=40, min=0, blank=0, unit="steps",
                      help="Tool steps one reviewer may take. Blank or 0 = unlimited.",
                      more="On its last step a reviewer must write its findings. Without a limit, or "
                           "with a higher one, it is reminded once after 40 steps."),
                 dict(key="agent_hires_per_turn", label="Hires per turn", type="int",
                      default=3, min=0, unit="hires",
                      help="How many times the assistant may hire agents in one reply. "
                           "0 = no limit.",
                      more="One hire can start several agents at once. The limit stops a "
                           "model that keeps delegating in a loop; the team size, the 4 agents "
                           "working at once and any configured task limits still apply."),
                 dict(key="agent_max_tokens", label="Agent reply limit", type="int",
                      default=32768, min=0, unit="tokens",
                      help="The most one agent reply may use. 0 = the model's own limit.",
                      more="Thinking is included. Higher lets an agent think and write more, and "
                           "can cost more. Anything from 1 to 1023 counts as 1024. This does not "
                           "set a cumulative task limit."),
                 # SOW 2026-12-06 H6. `check` = a live check as you type; Save refuses a bad value.
                 dict(key="agents_dir", label="Agents folder", type="path", default="",
                      check="agent_folders",
                      help="Where the agents work.",
                      more="Each team member (Julie, Shawn, Sydney, ...) gets its own subfolder "
                           "here and copies the files it works on into it. Pick a folder in your "
                           "working directory, e.g. ...\\DeskPilot_Working_Directory\\Agents. "
                           "Blank = an Agents folder in the DeskPilot folder in your Documents."),
                 dict(key="deskpilot_source_dir", label="DeskPilot source folder", type="path",
                      default="", check="agent_folders",
                      help="Where DeskPilot's own source files are.",
                      more="Holds deskpilot.py, web_main.py and web_ui.html. Agents working on "
                           "DeskPilot copy from here - never from the running app - and their "
                           "changes are applied back here. Blank = the running app's own folder."),
             ]},
        ],
    },
    {
        "id": "prompt", "title": "System prompt", "icon": "file",
        "subtitle": "Your instructions to the model, and what it actually receives.",
        # Owns custom_system_prompt and custom_system_prompt_enabled outright: one control each.
        "groups": [{"id": "promptedit", "title": "", "kind": "prompt", "label": "System prompt",
                    "words": "system prompt persona custom instructions systemprompt.md",
                    "fields": []}],
    },
    {
        "id": "chats", "title": "Chats and memory", "icon": "chat",
        "subtitle": "What happens when a chat gets long, and what is remembered.",
        "groups": [
            {"id": "longchats", "title": "Long chats", "fields": [
                 dict(key="handoff_threshold_pct", label="Handoff threshold", type="int",
                      default=75, min=0, max=100, unit="%",
                      help="Write a handoff note when the context is this full. 0 = off."),
                 dict(key="compaction_threshold", label="Compaction threshold", type="int",
                      default=70, min=0, max=100, unit="%",
                      help="Fold old turns into a summary when this full. 0 = off."),
             ]},
            {"id": "memory", "title": "Project memory", "fields": [
                 dict(key="project_memory_chars", label="Workspace index budget", type="int",
                      default=8000, min=0, max=24000, unit="characters",
                      help="Workspace MEMORY.md only. 0 = off. Use Memory for individual project limits."),
             ]},
            {"id": "chatadv", "title": "Advanced", "advanced": True,
             "note": "fine control and file locations", "fields": [
                 dict(key="handoff_rearm_pct", label="Handoff re-arm", type="int",
                      default=10, min=0, max=100, unit="%",
                      help="Growth needed before another handoff. 0 = every step."),
                 dict(key="handoff_notes_dir", label="Handoff notes folder", type="path",
                      default="", help="Blank = deskpilot_data/handoff_notes next to the app."),
                 dict(key="compaction_keep_recent", label="Keep recent messages", type="int",
                      default=30, min=0, help="Newest messages kept word for word."),
                 dict(key="chat_render_window", label="Render window", type="int",
                      default=120, min=0,
                      help="Messages drawn per chat. 0 = all (slow on long chats)."),
                 dict(key="tool_keep_verbatim", label="Tool results in full", type="int",
                      default=12, min=0,
                      help="Newest tool results that always stay in full. 0 = keep all.",
                      more="Older ones are shortened only when the chat gets long."),
                 dict(key="loop_pause", label="Pause on repeats", type="int",
                      default=6, min=0, unit="times",
                      help="When the model repeats the same step this often. 0 = never.",
                      more="Only the same call with the same result counts, and commands get twice as many. Your next message goes on from there."),
                 dict(key="reply_silence_min", label="End a silent reply", type="int",
                      default=10, min=0, unit="minutes",
                      help="When nothing readable arrives for this long. 0 = never.",
                      more="Reviewers have this limit too. With 0 they still end after 15 minutes. It includes the time a server "
                           "needs to read a long chat, so do not set this too low."),
                 dict(key="tool_nudge_every", label="Tool nudge interval", type="int",
                      default=20, min=0, unit="steps",
                      help="How often to remind the model to be efficient. 0 = off.",
                      more="Advice only. It never ends a turn."),
                 dict(key="project_memory_file", label="Workspace index file", type="path",
                      default="", help="Blank = MEMORY.md in the workspace."),
             ]},
        ],
    },
    {
        "id": "tools", "title": "Skills and tools", "icon": "tool",
        "subtitle": "Extra abilities for the assistant.",
        "groups": [
            {"id": "skills", "title": "Skills", "kind": "skills", "label": "Skills",
             "words": "skills agent skill install catalog", "fields": [
                 dict(key="skills_dir", label="Skills folder", type="path", default="",
                      help="An extra folder to scan. Blank = the usual ones."),
             ]},
            {"id": "mcp", "title": "MCP servers", "kind": "mcp", "label": "MCP servers",
             "words": "mcp server stdio external tools", "fields": []},
            {"id": "websearch", "title": "Web search", "fields": [
                 dict(key="searxng_url", label="SearXNG URL", type="text", default="",
                      help="Blank = port 8080 on your model server."),
                 dict(key="exa_api_key", label="Exa API key", type="password", default="",
                      help="Blank turns exa_search off."),
                 dict(key="firecrawl_api_key", label="Firecrawl API key", type="password",
                      default="", help="Blank turns firecrawl_scrape off."),
             ]},
        ],
    },
    {
        "id": "safety", "title": "Files and safety", "icon": "shield",
        "subtitle": "What the assistant can reach.",
        "groups": [
            {"id": "workspace", "title": "", "fields": [
                 dict(key="file_workspace", label="File workspace", type="path", default="",
                      help="Keeps file tools inside this folder. Blank = unrestricted.",
                      more="Your projects are kept here too. Blank = they go to a DeskPilot folder in "
                           "your Documents, or in your home folder if OneDrive uploads your Documents."),
                 dict(key="allow_local_network", label="Allow LAN addresses", type="bool",
                      default=False,
                      help="Lets fetch_url open addresses on this PC and network.",
                      more="Off blocks web pages from steering the assistant to your router, "
                           "your other PCs or services on this one."),
                 dict(key="shell_allowlist", label="Command allowlist", type="list",
                      default=[], split_commas=False, sort_entries=False,
                      help="Run without asking. One per line: DeskPilot::git status",
                      more="Each line is project::prefix. A prefix only ever approves a "
                           "SINGLE command: anything with && | ; > or a line break still asks. An entry "
                           "naming an interpreter (python, node, powershell) approves "
                           "arbitrary code, so add those knowingly. Never overrides a tool set "
                           "to Off."),
             ]},
        ],
    },
    {
        "id": "general", "title": "General", "icon": "sliders",
        "subtitle": "How DeskPilot looks and sounds.",
        "groups": [
            {"id": "text", "title": "Text size", "fields": [
                 dict(key="ui_font_size", label="UI font size", type="int",
                      default=12, min=8, max=20, unit="px", help="Everything except the chat."),
                 dict(key="chat_font_size", label="Chat font size", type="int",
                      default=13, min=8, max=24, unit="px", help="The conversation only."),
             ]},
            {"id": "minimal", "title": "Minimalist mode", "fields": [
                 dict(key="minimal_times", label="Show time stamps", type="bool", default=True,
                      help="The normal view always shows them."),
             ]},
            {"id": "alerts", "title": "Notification center", "fields": [
                 dict(key="notify_"+kind, label=title, type="bool", default=True,
                      help=description)
                 for kind,title,description in [
                    ("reply","Completed replies","Show completed chat replies in Productivity."),
                    ("agent","Agent results","Include agent reports and completion states."),
                    ("review","Reviews","Include agent and code review results."),
                    ("error","Chat errors","Keep errors here as well as in the conversation.")]]},
            {"id": "sound", "title": "Sound", "fields": [
                 dict(key="notify_sound", label="Chime when a dialog needs you", type="bool",
                      default=True, store="top",
                      help="Only while DeskPilot is minimized or behind another window."),
                 dict(key="tts_enabled", label="Text-to-speech", type="bool", default=False,
                      help="Reads DeskPilot's replies aloud, one after the other, with a voice on your computer."),
                 dict(key="tts_speed", label="Reading speed", type="choice", default="1.0",
                      choices=[("0.75", "0.75\u00d7"), ("1.0", "1\u00d7"), ("1.25", "1.25\u00d7"), ("1.5", "1.5\u00d7"), ("1.75", "1.75\u00d7"), ("2.0", "2\u00d7")],
                      help="You can also change it while a reply is read."),
             ]},
            {"id": "spelling", "title": "Spelling", "fields": [
                 dict(key="spellcheck_enabled", label="Check spelling as I type", type="bool",
                      default=False, help="Needs pyspellchecker."),
                 dict(key="spellcheck_words", label="Your dictionary", type="list", default=[],
                      help="Words to stop flagging, one per line.",
                      more="Right-clicking an underlined word in the message box adds to this "
                           "same list."),
             ]},
        ],
    },
]

# `fields` is the flat list every reader uses; the groups keep only their keys, in order.
for _sec in SECTIONS:
    _sec["fields"] = []
    for _g in _sec["groups"]:
        _g["keys"] = [_f["key"] for _f in _g["fields"]]
        for _f in _g.pop("fields"):
            _f["group"] = _g["id"]
            _sec["fields"].append(_f)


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
        v = float(raw)
    except (TypeError, ValueError):
        return None, False
    # v1.2.165: "nan" / "inf" parse as floats; they crashed int() and wrote bare NaN into the
    # JSON (which is not valid JSON).
    return (v, True) if math.isfinite(v) else (None, False)


def coerce(key, value):
    """Turn a UI-supplied value into the type the settings dict expects.

    Returns (value, error_or_None). Errors are rendered INLINE next to the
    field, not in a modal - that was the main complaint about the old dialog.
    """
    f = FIELDS.get(key)
    if f is None:
        return value, None

    t = f["type"]
    if t == "choice":
        saved = value[4:] if f.get("connections") and isinstance(value, str) and value.startswith("use:") else ""
        if not 0 < len(saved.strip()) <= 60 and value not in [v for v,label in f["choices"]]:
            return None, "Choose a listed option."
        return value, None
    if t == "bool":
        if isinstance(value, bool):
            return value, None
        return str(value).strip().lower() in ("1", "true", "yes", "on"), None

    if t in ("int", "float", "sampler"):
        raw = "" if value is None else str(value).strip()
        if raw == "":
            # Blank is meaningful for samplers (omit = server default) and for seed.
            # v1.2.167: a field may say what blank means ("blank": 0 = unlimited for step limits).
            if "blank" in f:
                return f["blank"], None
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
            if f.get("panel") and f["type"] == "password":
                values[k] = ""      # v1.2.156: saved server keys never reach the page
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
