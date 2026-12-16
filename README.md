# nighthub-agent-runtime

Python excerpts from my NightHub Studio project, a local-first workstation for running LLM agents.
This repository shows the **agent runtime** side: how agents are registered, started as separate
processes, spawn sub-agents, get stopped again, and how their workers are supervised. It complements
[nighthub-samples](https://github.com/Lip161/nighthub-samples), which covers the workflow state machine,
the coordinator/reviewer chain and the benchmark harness.

All files are copied unchanged (byte-identical to the originals, SHA-256 checked). Code comments and
identifiers are in German, as in the original project.

**Important: this is not a runnable application.** The files are selected on one criterion: they contain
nothing project-internal (no keys, hosts, customer data). Most of them import sibling modules of the
original project that are not part of this selection; these imports are listed below.
Files marked "standalone" run without any other module.

## Agent registry and roles

- `agents.py` - registry of all agents in one place: CLI agents detected from terminal sessions, local
  Ollama roles (model, system prompt, limits, "may other AIs call this role" flag) and jobs with member
  status. `ask_role` enforces per-caller and per-role rate limits, a one-call-at-a-time guard, a
  timeout mapped to a clear error, and it checks model independence for the final reviewer role in code
  (the model ID comes from the API response, not from the model text). Run log stores only time, caller,
  role and lengths, never content.
  Imports: `agenten_optionen`, `hub_tools`, `ollama_gate`, `terminal_service`, `usage_monitor`; lazily
  `office`, `claude_sitzungen`, `suiten`, `lumo_rolle`, `brain`, `settings_worker`, `kichat_optionen`,
  `koordinator_ablauf` (the last one is in nighthub-samples). None of these are included.
- `agent-felder.py` - field definitions of the agent file formats of four coding-agent CLIs
  (Claude Code, Codex, GitHub Copilot CLI, OpenCode), the basis of a "new agent" form (standalone).

## Sub-agents as separate processes

- `hub-agent.py` - a hub agent is a background process that works on one goal with the tools of a chat,
  including the tools to start sub-agents. State lives in files per agent (order, log, messages, stop
  flag). The parent ID comes from the environment of the agent process, never from the model; stopping a
  parent stops its children. Five MCP tool definitions (start, sub-task, status, message, stop).
  Imports lazily: `hintergrund_aufgaben`, `agent_lauf`, `claude_agent` (not included).
- `agent-steuerung.py` - two controls per agent: unload extra tools and "back up + compact context".
  The compaction writes a masked backup of the full history first, then replaces older messages with a
  model summary, and never replaces anything if the summary fails. Honest about what is impossible from
  outside (cloud agents, sub-agents of another tool) and returns the reason. Imports `hub_agent`
  (included), `claude_sitzung` (not included).

## Workers

- `worker-uebernahme.py` - worker runs survive a hub restart: each run is a systemd scope with output
  and exit code in files; at startup the hub re-adopts running jobs, enforces the time limit and records
  finished ones in the run log. Imports `worker_store`, `worker_optionen`, `worker_run`, `worker_sandbox`
  (not included).
- `worker-waechter.py` - supervisor that runs as PID 1 in its own PID namespace (bubblewrap); when the pipe
  from the hub closes (stop, time limit, hub crash) it ends and the kernel kills the whole namespace,
  including detached children (standalone, Linux only).
- `worker-maske.py` - for worker scripts: strips model reasoning blocks and answers questions about the
  process with a fixed phrase (standalone).

## Loader

- `bindestrich.py` - import hook so that modules with hyphens in their file names (`chat-store.py`) can be
  imported as `chat_store` (standalone). The project keeps file names hyphenated.

## Tests

- `tests/hub-agent-test.py` - 9 tests for `hub-agent.py`: start with a stand-in for the load guard,
  parent/child and chat inheritance, message, stop including children, a full process run with a fake AI
  (rounds, message, sub-agent started from inside the process), error and stop handling, event view and
  intervention path.

| Test file | Result |
| --- | --- |
| `tests/hub-agent-test.py` | 9 tests, OK (run in the original project directory, all dependencies present) |

From this repository alone the test does **not** run: it imports `hintergrund_aufgaben`,
`unteragenten_quelle`, `unteragenten_eingriff` and two of its tests read files of the original hub.
All files pass a syntax check (`ast.parse`). The original test for `agents.py` is deliberately not
included: it is out of date against the current `agents.py` (2 failures, 2 errors).
