"""agent-felder.py (AG-1, 26.11.2026): welche Felder jede App fuer einen eigenen Agenten kennt – Grundlage der Maske „Neuer Agent“.

Quelle: docs/agent-formate-2026-11-26.md (offizielle Doku + lokale --help der installierten Versionen).
Jedes Feld: (schluessel, beschriftung, typ, werte/hinweis). Typen: text, area (mehrzeilig), wahl (feste Werte), janein, zahl,
liste (Komma-getrennt), roh (komplexe Struktur als YAML bzw. TOML, unveraendert uebernommen).
„prompt“ ist der Anweisungstext (Markdown-Body bzw. developer_instructions). Unbekannte Schluessel in bestehenden Dateien bleiben erhalten."""
from pathlib import Path

HOME = Path.home()

APPS = {
    "claude": {
        "label": "Claude Code", "format": "md", "global": HOME / ".claude" / "agents", "projekt": ".claude/agents", "endung": ".md",
        "name_feld": "name", "pflicht": ("name", "description"), "neu_laden": "automatisch (kein Neustart)",
        "start": "claude --agent {name}",
        "felder": [
            ("name", "Name (ohne Doppelpunkt)", "text", ""), ("description", "Wann soll Claude diesen Agenten nutzen?", "text", ""),
            ("prompt", "Anweisungen (Systemprompt)", "area", ""),
            ("model", "Modell (sonnet, opus, haiku, fable, inherit oder volle Modell-ID)", "text", "leer = erbt; z. B. sonnet oder claude-sonnet-4-6"),
            ("effort", "Denktiefe", "wahl", ["", "low", "medium", "high", "xhigh", "max"]),
            ("tools", "Erlaubte Werkzeuge (leer = alle)", "liste", "z. B. Read, Grep, Glob, Bash"),
            ("disallowedTools", "Verbotene Werkzeuge", "liste", "z. B. Write, Edit"),
            ("permissionMode", "Rechte-Modus", "wahl", ["", "default", "acceptEdits", "auto", "dontAsk", "plan", "manual", "bypassPermissions"]),
            ("maxTurns", "Max. Runden", "zahl", ""), ("autoCompactWindow", "Auto-Kompaktieren ab Token (>= 100000)", "zahl", ""),
            ("memory", "Gedächtnis", "wahl", ["", "user", "project", "local"]),
            ("isolation", "Isolation", "wahl", ["", "worktree"]),
            ("color", "Farbe", "wahl", ["", "red", "blue", "green", "yellow", "purple", "orange", "pink", "cyan"]),
            ("background", "Im Hintergrund", "janein", ""), ("omitClaudeMd", "CLAUDE.md weglassen", "janein", ""),
            ("skills", "Skills (Namen)", "liste", "max. 32"), ("initialPrompt", "Erste Nachricht (nur als Hauptsitzung)", "text", ""),
            ("mcpServers", "MCP-Server (YAML)", "roh", "Liste von Servernamen oder Definitionen"),
            ("hooks", "Hooks (YAML)", "roh", "z. B. PreToolUse mit matcher/hooks"),
            ("experimental", "Experimentell (YAML)", "roh", "z. B. cacheTtl: 1h"),
        ]},
    "codex": {
        "label": "Codex", "format": "toml", "global": HOME / ".codex" / "agents", "projekt": ".codex/agents", "endung": ".toml",
        "name_feld": "name", "pflicht": ("name", "description", "prompt"), "neu_laden": "neue Codex-Sitzung",
        "start": "codex \"Nutze den Agenten {name} für diese Sitzung.\"",
        "felder": [
            ("name", "Name", "text", ""), ("description", "Beschreibung (wann nutzen)", "text", ""),
            ("prompt", "Anweisungen (developer_instructions)", "area", ""),
            ("model", "Modell", "text", "leer = wie Hauptsitzung"),
            ("model_reasoning_effort", "Denktiefe", "text", "Wert laut Codex-Konfig-Referenz, z. B. medium"),
            ("model_reasoning_summary", "Zusammenfassung des Denkens", "text", "Wert laut Codex-Konfig-Referenz"),
            ("model_verbosity", "Ausführlichkeit", "text", "Wert laut Codex-Konfig-Referenz"),
            ("nickname_candidates", "Anzeigenamen (Liste)", "liste", "nur ältere Doku, lokal vorhanden"),
            ("features", "Funktionen ein/aus (TOML, Tabelle [features])", "roh", "z. B. shell_tool = false"),
            ("skills", "Skills (TOML, Tabelle [skills])", "roh", "z. B. include_instructions = false"),
        ]},
    "copilot": {
        "label": "GitHub Copilot CLI", "format": "md", "global": HOME / ".copilot" / "agents", "projekt": ".github/agents", "endung": ".agent.md",
        "name_feld": None, "pflicht": ("description",), "neu_laden": "Copilot neu starten",
        "start": "copilot --agent {name}",
        "felder": [
            ("name", "Anzeigename", "text", "Dateiname = ID"), ("description", "Beschreibung", "text", ""),
            ("prompt", "Anweisungen", "area", "max. 30 000 Zeichen"),
            ("model", "Modell (provider-qualifiziert)", "text", "z. B. local/qwen3:8b; leer = Standard"),
            ("model-policy", "Modell erzwingen", "wahl", ["", "required"]),
            ("tools", "Werkzeuge (leer = alle)", "liste", "execute, read, edit, search, agent, web, todo, server/tool"),
            ("strict-tools-list", "Nur gelistete Werkzeuge", "janein", ""),
            ("include-custom-instructions", "Repo-Anweisungen einbeziehen", "janein", ""),
            ("disable-model-invocation", "Nur manuell wählbar", "janein", ""),
            ("user-invocable", "Vom Nutzer wählbar", "wahl", ["", "true", "false"]),
            ("target", "Ziel", "wahl", ["", "vscode", "github-copilot"]),
            ("mcp-servers", "MCP-Server (YAML)", "roh", "type: local, command, args, tools, env"),
            ("metadata", "Metadaten (YAML)", "roh", "Schlüssel: Wert"),
        ]},
    "opencode": {
        "label": "OpenCode", "format": "md", "global": HOME / ".config" / "opencode" / "agents", "projekt": ".opencode/agents", "endung": ".md",
        "name_feld": None, "pflicht": (), "neu_laden": "opencode reload",
        "start": "opencode",
        "felder": [
            ("name", "Name (= Dateiname)", "text", ""), ("description", "Beschreibung", "text", ""),
            ("prompt", "Anweisungen (Systemprompt)", "area", ""),
            ("mode", "Art", "wahl", ["", "primary", "subagent", "all"]),
            ("model", "Modell", "text", "provider/model#variante; leer = erbt"),
            ("steps", "Max. Schritte", "zahl", ""), ("hidden", "Versteckt", "janein", ""), ("disabled", "Abgeschaltet", "janein", ""),
            ("color", "Farbe (#rrggbb)", "text", ""),
            ("permissions", "Rechte (YAML-Liste action/resource/effect)", "roh", "effect: allow | ask | deny"),
            ("request", "Request (YAML, headers/body)", "roh", "laut Doku noch nicht gesendet"),
        ]},
}
