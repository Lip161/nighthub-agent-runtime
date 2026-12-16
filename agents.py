"""NightHub Agenten: alle Agenten an einem Ort, mit Live-Anzeige wer woran arbeitet.

Quellen (nichts davon wird ohne Zutun gestartet):
  cli     Claude Code / Codex / ... die in den Hub-Terminals laufen (aus den tmux-Sitzungen erkannt)
  rolle   lokale Ollama-Modelle mit fester Rolle (Datensatz: Modell, Systemprompt, Limits, fuer KIs freigegeben ja/nein)
Auftraege (jobs): Titel, Projekt, Mitglieder mit Status. Agenten melden ihren Status selbst (`nh-tool agent-status`,
MCP-Werkzeug `report_status` oder diese API); ohne Meldung gilt der erkannte Zustand (Terminal-Aktivitaet).
Daten: daten/agenten/agents.json (0600), Laufprotokoll daten/agenten/agent-runs.jsonl (nur Zeit, wer, welche Rolle, Laenge - kein Inhalt).
"""
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

import bindestrich  # noqa: F401  (Module mit Bindestrich im Namen laden)
import agenten_optionen as aopt
import hub_tools
import ollama_gate
import terminal_service as ts
import usage_monitor

HERE = Path(__file__).resolve().parent
DATA = HERE / "daten" / "agenten" / "agents.json"
RUNS = HERE / "daten" / "agenten" / "agent-runs.jsonl"
LOCK = threading.RLock()
STALE = 900          # Meldung "arbeitet" aelter als 15 Minuten gilt als unklar
ACTIVE_WITHIN = 8    # Terminal mit Ausgabe in den letzten 8 s gilt als "arbeitet"
STATES = ("running", "waiting", "done", "error", "blocked")
STATE_DE = {"running": "arbeitet", "waiting": "wartet", "done": "fertig", "error": "Fehler", "blocked": "blockiert", "stale": "unklar"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_running = {}        # rolle -> Anzahl laufender Aufrufe
_recent = {}         # (wer) -> Zeiten der letzten Aufrufe (Rate-Limit)

SEED_ROLES = [
    {"id": "regel-redakteur", "name": "Regel-Redakteur", "model": "llama3.1:8b", "ai_access": True,
     "system": "Du formulierst Regeln und Notizen auf Deutsch knapp, eindeutig und im Imperativ um. Du erfindest nichts und gibst nur den Text zurueck.",
     "max_chars": 8000, "max_tokens": 800, "note": "Regeln, Ideen, Kommunikation"},
    {"id": "code-pruefer", "name": "Code-Pruefer", "model": "qwen2.5-coder:7b", "ai_access": True,
     "system": "Du pruefst kurzen Code oder Fehlermeldungen. Nenne die wahrscheinlichste Ursache und eine konkrete Korrektur. Keine Behauptung ohne Beleg im Text.",
     "max_chars": 8000, "max_tokens": 1000, "note": "Code, Fehlersuche"},
]


def _read():
    try:
        with open(DATA, encoding="utf-8") as fh:
            d = json.load(fh)
        if isinstance(d, dict):
            d.setdefault("roles", [])
            d.setdefault("jobs", [])
            return d
    except (OSError, ValueError):
        pass
    return {"roles": [dict(r) for r in SEED_ROLES], "jobs": []}


def _write(d):
    DATA.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(DATA.parent), prefix=".agents-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, DATA)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _clean(s, n):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(s or "")).strip()[:n]


def _now():
    return int(time.time())


# ---------- erkannte Zustaende ----------
def _terminal_activity():
    """tmux-Sitzung -> Sekunden seit der letzten Ausgabe."""
    out = {}
    try:
        r = ts.tmux_all("list-sessions", "-F", "#{session_name}\t#{window_activity}")
        for line in r.stdout.splitlines():
            n, _, a = line.partition("\t")
            if a.isdigit():
                out[n] = max(0, _now() - int(a))
    except Exception:
        pass
    return out


def _project_of(cwd, projects):
    best, blen = "", -1
    for p in projects:
        for f in p.get("folders", []):
            f = f.rstrip("/")
            if (cwd == f or cwd.startswith(f + "/")) and len(f) > blen:
                best, blen = p["id"], len(f)
    return best


def cli_agents(projects=()):
    act = _terminal_activity()
    out = []
    for s in ts.list_sessions():
        if not s.get("agent"):
            continue
        age = act.get(s["name"], 9999)
        out.append({"id": "cli:" + s["name"], "kind": "cli", "agent": s["agent"], "name": "%s · %s" % (s["agent"], s["title"]),
                    "session": s["name"], "cwd": s["cwd"], "project": _project_of(s["cwd"], projects),
                    "state": "running" if age <= ACTIVE_WITHIN else "waiting", "since": age, "detected": True})
    return out


def installed():
    import shutil
    res = []
    for name, label in (("claude", "Claude Code"), ("codex", "Codex"), ("copilot", "GitHub Copilot CLI"), ("opencode", "OpenCode"), ("gemini", "Gemini CLI")):
        p = shutil.which(name)
        if p:
            res.append({"agent": name, "label": label, "path": p})
    return res


# ---------- Uebersicht ----------
def _member_state(m, now):
    st = m.get("state", "waiting")
    if st == "running" and now - m.get("updated", 0) > STALE:
        return "stale"
    return st


def overview():
    with LOCK:
        d = _read()
    try:
        import office
        projects = office.overview()["projects"]
    except Exception:
        projects = []
    now = _now()
    cli = cli_agents(projects)
    try:
        import claude_sitzungen                        # CH-4: Claude-Sitzungen ausserhalb der Hub-Terminals (Desktop-App usw.)
        cli += claude_sitzungen.liste(projects, cli)
    except Exception:                                  # noqa: BLE001 – Anzeige darf die Uebersicht nie kaputt machen
        pass
    custom_workers = [{"id": "worker:" + i["id"], "name": i.get("label", i["id"]), "model": i.get("model", ""), "ai_access": False,
                       "system": i.get("system", ""), "from_toolbar": True}
                      for i in hub_tools._load_custom() if i.get("kind") == "worker"]
    roles = []
    for r in d["roles"]:
        q = dict(r)
        q["running"] = _running.get(r["id"], 0)
        roles.append(q)
    jobs = []
    for j in d["jobs"]:
        mem = []
        for m in j.get("members", []):
            q = dict(m)
            q["state"] = _member_state(m, now)
            q["state_de"] = STATE_DE.get(q["state"], q["state"])
            mem.append(q)
        jobs.append(dict(j, members=mem, working=sum(1 for m in mem if m["state"] == "running")))
    live = [{"kind": "cli", "name": c["name"], "state": "running", "project": c["project"], "id": c["id"]} for c in cli if c["state"] == "running"]
    live += [{"kind": "rolle", "name": r["name"], "state": "running", "project": "", "id": r["id"]} for r in roles if r["running"]]
    for j in jobs:
        for m in j["members"]:
            if m["state"] == "running" and not any(x["name"] == m["agent"] for x in live):
                live.append({"kind": "auftrag", "name": m["agent"], "state": "running", "project": j.get("project", ""), "id": j["id"] + ":" + m["agent"]})
    return {"installed": installed(), "cli": cli, "roles": roles, "toolbar_workers": custom_workers, "jobs": jobs,
            "live": live, "working": len(live), "state_de": STATE_DE}


def live():
    o = overview()
    return {"working": o["working"], "items": list(o["live"]), "jobs": [{"id": j["id"], "title": j["title"], "working": j["working"],
                                                                 "total": len(j["members"]), "state": j.get("state", "open")} for j in o["jobs"] if j.get("state") != "done"]}


# ---------- Aendern ----------
def _find(lst, key):
    return next((x for x in lst if x.get("id") == key), None)


def op(name, data):
    data = data if isinstance(data, dict) else {}
    with LOCK:
        d = _read()
        if name == "role.save":
            title = _clean(data.get("name"), 60)
            model = _clean(data.get("model"), 80)
            system = _clean(data.get("system"), 60000)   # psyko 08.12.: Suiten (ai-dev) brauchen lange Regelwerke
            if not title or not model or not system:
                raise ValueError("Name, Modell und Rolle (Systemprompt) angeben")
            rid = _clean(data.get("id"), 40) or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
            if not ID_RE.match(rid):
                raise ValueError("ungueltige Kennung")
            r = _find(d["roles"], rid)
            if r is None:
                if len(d["roles"]) >= 40:
                    raise ValueError("hoechstens 40 Rollen")
                r = {"id": rid}
                d["roles"].append(r)
            r.update({"name": title, "model": model, "system": system, "note": _clean(data.get("note"), 200),
                      "ai_access": bool(data.get("ai_access", r.get("ai_access", False))),
                      "max_chars": max(200, min(20000, int(data.get("max_chars") or r.get("max_chars") or 8000))),
                      "max_tokens": max(64, min(4000, int(data.get("max_tokens") or r.get("max_tokens") or 800)))})
            aopt.apply(r, data)                             # Erweitert: Modellparameter, Denken, Limits, Gedaechtnis
        elif name == "role.delete":
            d["roles"] = [r for r in d["roles"] if r["id"] != _clean(data.get("id"), 40)]
        elif name == "role.access":
            r = _find(d["roles"], _clean(data.get("id"), 40))
            if not r:
                raise ValueError("Rolle nicht gefunden")
            r["ai_access"] = bool(data.get("ai_access"))
        elif name == "job.save":
            title = _clean(data.get("title"), 120)
            if not title:
                raise ValueError("Titel des Auftrags fehlt")
            j = _find(d["jobs"], _clean(data.get("id"), 40)) if data.get("id") else None
            if j is None:
                if len(d["jobs"]) >= 200:
                    raise ValueError("zu viele Auftraege (erledigte entfernen)")
                j = {"id": "j-" + os.urandom(3).hex(), "created": _now(), "members": [], "state": "open"}
                d["jobs"].append(j)
            j["title"] = title
            j["project"] = _clean(data.get("project", j.get("project", "")), 48)
        elif name == "job.state":
            j = _find(d["jobs"], _clean(data.get("id"), 40))
            if j and data.get("state") in ("open", "done"):
                j["state"] = data["state"]
        elif name == "job.delete":
            d["jobs"] = [j for j in d["jobs"] if j["id"] != _clean(data.get("id"), 40)]
        elif name == "job.member":
            _report(d, _clean(data.get("job"), 40), _clean(data.get("agent"), 60), data.get("state", "waiting"), _clean(data.get("note"), 200), add=True)
        elif name == "job.member.remove":
            j = _find(d["jobs"], _clean(data.get("job"), 40))
            if j:
                j["members"] = [m for m in j["members"] if m["agent"] != data.get("agent")]
        else:
            raise ValueError("unbekannte Aktion")
        _write(d)
    return overview()


def _report(d, job, agent, state, note="", add=False):
    if state not in STATES:
        raise ValueError("Status: " + ", ".join(STATES))
    if not agent:
        raise ValueError("Agentenname fehlt")
    j = _find(d["jobs"], job)
    if not j:
        raise ValueError("Auftrag nicht gefunden")
    m = next((x for x in j["members"] if x["agent"] == agent), None)
    if m is None:
        if not add and len(j["members"]) >= 30:
            raise ValueError("zu viele Mitglieder")
        m = {"agent": agent}
        j["members"].append(m)
    m.update({"state": state, "note": note, "updated": _now()})


def report(job, agent, state, note=""):
    """Von Agenten (CLI/MCP) aufgerufen: eigenen Status im Auftrag melden. Legt das Mitglied bei Bedarf an."""
    with LOCK:
        d = _read()
        _report(d, _clean(job, 40), _clean(agent, 60), state, _clean(note, 200), add=True)
        _write(d)


# ---------- Lokale Rollen fuer Nutzer UND KIs ----------
TIMEOUT_MSG = "Lokales Modell antwortet nicht rechtzeitig (ausgelastet?)"


def ask_role(role_id, text, by="nutzer", memory=True, model=None, *, denken=None, abbruch=None, verlauf=()):
    """Text hinein, Text heraus. Keine Werkzeuge, keine Dateien, kein Netz. KIs nur bei freigegebenen Rollen.
    Gedaechtnis (brain.py): die Rolle liest ihren Bereich (rolle:<id>) + gemeinsam + aktives Projekt. "Merke dir …" und
    Vorschlaege nur, wenn der Nutzer selbst fragt (by="nutzer"); Text von KIs (MCP/nh-tool) wird nie als Merkbefehl gelesen."""
    with LOCK:
        d = _read()
    role = _find(d["roles"], role_id)
    if not role:
        raise ValueError("Rolle nicht gefunden: %s" % role_id)
    if by != "nutzer" and not role.get("ai_access"):
        raise PermissionError("Rolle ist fuer KIs nicht freigegeben")
    text = text if isinstance(text, str) else ""
    if by == "nutzer" and text.lstrip().startswith("/suite"):     # psyko 08.12.: Chatbefehl – Suite anziehen, ohne KI
        import suiten
        return {"output": suiten.befehl(text.strip()), "model": "-", "role": role["name"]}
    if not text.strip():
        raise ValueError("Keine Eingabe")
    if role.get("art") == "lumo":                          # 12.12.: Coder-Geruest Lumo (ADR lumo-code-einbindung) – startet den Hub-Worker, nicht blockierend
        import lumo_rolle
        return lumo_rolle.ask(role, text, by)
    system, own = role["system"], None
    try:                                                    # S-104 (lip161 14.12.): Rollen-Einweisung der Suite (Workflows, Werkzeuge, Modelle) vorn
        import suiten
        ew = suiten.einweisung(role_id)
        if ew and "ROLLEN-EINWEISUNG Suite" not in system:
            system = ew + "\n\n" + system
    except Exception:  # noqa: BLE001 - ohne Einweisung läuft die Rolle wie bisher
        pass
    if memory and aopt.memory_on(role):
        import brain
        own = brain.role_scope(role_id)
        note = brain.command(text, own, "rolle") if by == "nutzer" else None
        if note:
            return {"output": note["reply"], "model": role["model"], "role": role["name"], "memory": note}
        ctx, _rows, _how = brain.recall(text, own, "rolle/" + str(by)[:20])
        if ctx:
            system += "\n\n" + ctx
    try:                                                    # Einstellungs-Worker: passender Auszug aus ai-memory/einstellungen/stand.md
        import settings_worker
        system += settings_worker.hint(text, "rolle")
    except Exception:
        pass
    now = time.time()
    with LOCK:
        if _running.get(role_id, 0) >= 1:
            raise RuntimeError("Die Rolle arbeitet gerade - bitte kurz warten")
        key, limit = (by, role_id), aopt.rate(role)     # Limit je Aufrufer und Rolle (Standard 12/min)
        hist = [t for t in _recent.get(key, []) if now - t < 60]
        if len(hist) >= limit:
            raise RuntimeError("Zu viele Aufrufe in einer Minute (Limit %d)" % limit)
        _recent[key] = hist + [now]
        _running[role_id] = 1
    try:
        use = ollama_gate.modell_ersatz(model or role["model"])
        import koordinator_ablauf as _ka                    # S-199/S-334: Modelltrennung im Code, nicht im Rollentext
        pruefe_end = by != "nutzer" and _ka.ist_endpruefer(role_id)
        if pruefe_end:
            _ka.vor_start(by, role_id, use)                 # Verstoß -> PermissionError „KEINE FREIGABE“, kein Modellaufruf
        if denken is not None:
            role = {**role, "denken": denken}
        body = {"model": use, "stream": False,
                "messages": [{"role": "system", "content": system}, *verlauf, {"role": "user", "content": text}],
                "options": aopt.options(role, use)}
        body["options"] = __import__("kichat_optionen").kontext_optionen(use,body["options"],body["messages"])
        body.update(aopt.extras(role, use))                 # denken: think=true, Denktext kommt getrennt und wird verworfen
        try:
            result = ollama_gate.chat(use, body["messages"], quelle="rolle", options=body["options"], think=body.get("think", False if denken is not None and aopt.is_qwen3(use) else None),
                                      timeout=aopt.timeout(role), abbruch=abbruch)
        except ollama_gate.GateError as exc:
            # Zeitgrenze (zeitlimit_s, Standard 170 s) ueberschritten: Ollama laeuft, ist aber ausgelastet - nicht als "nicht erreichbar" melden
            cause = exc.__cause__
            if isinstance(cause, TimeoutError) or isinstance(getattr(cause, "reason", None), TimeoutError):
                raise TimeoutError(TIMEOUT_MSG) from None
            raise
    finally:
        with LOCK:
            _running[role_id] = 0
    out = (result.get("message", {}).get("content") or "").strip()
    try:
        with open(RUNS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": _now(), "by": by[:40], "role": role_id, "in": len(text), "out": len(out)}) + "\n")
        os.chmod(RUNS, 0o600)
    except OSError:
        pass
    if not out:
        raise RuntimeError("Die Rolle hat nichts geliefert")
    res = {"output": out, "model": model or role["model"], "role": role["name"]}
    echt = _ka.id_aus_antwort(result, use)                  # ID aus der Ollama-Antwort (Feld model), nicht aus dem Modelltext
    _ka.merke(by, role_id, echt)
    if pruefe_end:
        pruefung = _ka.antwort_pruefen(out, _ka.ids_fuer(by, echt))
        res["freigabe"] = pruefung["freigabe"]
        if not pruefung["freigabe"]:
            res["output"] = pruefung["grund"] + " (Antwort des Endprüfers verworfen, Neuzuweisung nötig)"
    if own and by == "nutzer":
        proposal = brain.suggest(text, own, "rolle")
        if proposal:
            res["memory_suggestion"] = {"id": proposal["id"], "text": proposal["text"]}
    return res


def roles_for_ai(*, available=False):
    with LOCK:
        return [{"id": r["id"], "name": r["name"], "model": r["model"],
                 "note": r.get("note", ""), "max_chars": r.get("max_chars", 8000)}
                for r in _read()["roles"] if r.get("ai_access")
                and (not available or not _running.get(r["id"]))]


# ---------- HTTP ----------
def handle_get(handler):
    from urllib.parse import urlsplit
    path = urlsplit(handler.path).path
    if path not in ("/api/agents", "/api/agents/live"):
        return False
    if not ts._host_ok(handler):
        handler.reply(403, {"error": "Nur lokal verfuegbar"})
        return True
    try:
        handler.reply(200, overview() if path == "/api/agents" else live())
    except Exception as exc:
        handler.reply(500, {"error": "Agenten nicht lesbar: %s" % type(exc).__name__})
    return True


def handle_post(handler, path, incoming):
    if not ts._host_ok(handler) or not ts._origin_ok(handler):
        return handler.reply(403, {"error": "Nur aus der NightHub-Oberflaeche erlaubt"})
    if not ts._token_ok(handler.headers.get("X-Term-Token", "")):
        return handler.reply(403, {"error": "Token ungueltig - Seite neu laden"})
    try:
        if path == "/api/agents/op":
            return handler.reply(200, op(str(incoming.get("op", "")), incoming.get("data")))
        if path == "/api/agents/ask":
            return handler.reply(200, ask_role(str(incoming.get("role", "")), incoming.get("text"), "nutzer"))
    except (ValueError, TypeError) as exc:
        return handler.reply(400, {"error": str(exc)})
    except ollama_gate.GateError as exc:               # Gate: Text schon klar (belegt / nicht erreichbar / HTTP-Fehler)
        cause = exc.__cause__
        if isinstance(cause, TimeoutError) or isinstance(getattr(cause, "reason", None), TimeoutError):
            return handler.reply(504, {"error": TIMEOUT_MSG})
        return handler.reply(502, {"error": str(exc)})
    except (PermissionError, RuntimeError) as exc:
        return handler.reply(409, {"error": str(exc)})
    except TimeoutError as exc:
        return handler.reply(504, {"error": str(exc) or TIMEOUT_MSG})
    except OSError as exc:
        return handler.reply(502, {"error": "Ollama nicht erreichbar: %s" % type(exc).__name__})
    return handler.reply(404, {"error": "Nicht gefunden"})
