"""Hub-Agenten mit eigenem Prozess (ADR unteragenten-ansicht-2026-12-11, AP 9 + GRUNDLAGE psyko 11.12.: jeder Chat kann Agenten starten, jeder Agent wieder Unteragenten).
Ein Hub-Agent ist ein Hintergrundprozess (hintergrund-aufgaben.py: systemd-run, Nice 15, Lastwächter, übersteht Hub-Neustart), der EIN Ziel mit allen freigegebenen
Hub-Werkzeugen (kichat.reply_local bzw. Abo-/Cloud-KI) bearbeitet. Er hat dieselben Werkzeuge wie ein Chat – auch agent_starten – und kann so Unteragenten starten.
Ablage daten/hub-agenten/<id>/: auftrag.json (id, ziel, modell, von, eltern, chat, status, start, ende, aufgabe, ergebnis), log.jsonl {ts, art, text},
nachrichten.jsonl {ts, von, text} (Eingriff Stufe 2, echt direkt: wird nach der laufenden Runde zugestellt), stopp (Datei = Stopp).
Zustände: laeuft | fertig | fehler | abgebrochen.  Werkzeuge für KIs (mcp-werkzeuge.py): agent_starten, agent_status, agent_nachricht, agent_stoppen.
Aufruf des Prozesses: python3 hub-agent.py --lauf <id>.  Keine Zahlenobergrenze für Verschachtelung/Anzahl (nur der Lastwächter beim Start)."""
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))
import bindestrich  # noqa: E402,F401

ORDNER = HIER / "daten" / "hub-agenten"
ID_RE = re.compile(r"^H-\d{8}-\d{6}-[0-9a-f]{4}$")
CHAT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
STANDARD_MODELL = "gemma4:26b-a4b"
ZEITLIMIT_S = 4 * 3600
TEXT_MAX = 4000
SYS = ("Du bist ein Hub-Agent im NightHub (Nutzer psyko) und erledigst genau das Ziel, das dir gegeben wird, mit deinen Werkzeugen. Regeln von psyko gelten immer: "
       "Löschen nur in den Papierkorb, secrets/Schlüssel/Passwörter nie, keine Benchmarks starten, Pläne/Rechner/Reihenfolge/Zeit nicht eigenmächtig ändern. "
       "Du darfst Unteragenten starten (Werkzeug agent_starten), ihren Stand ansehen (agent_status), ihnen schreiben (agent_nachricht) und sie stoppen (agent_stoppen). "
       "Schließe mit einer kurzen Zusammenfassung: was du getan hast und was das Ergebnis ist.")

MCP_TOOLS = [
    {"name": "agent_starten", "description": "Startet einen Hub-Agenten (eigener Prozess), der ein Ziel mit Werkzeugen bearbeitet und selbst Unteragenten starten kann. Gibt die Agent-ID zurück; Stand mit agent_status.",
     "inputSchema": {"type": "object", "properties": {"ziel": {"type": "string", "description": "Was der Agent erreichen soll (klar, in sich verständlich)"},
                                                      "modell": {"type": "string", "description": "optional: lokales Modell (Standard gemma4:26b-a4b) oder claude:cc / codex:cx"}}, "required": ["ziel"]}},
    {"name": "teilaufgabe", "description": "Gibt eine abgegrenzte Teilaufgabe an einen Unteragenten (läuft im Hintergrund). Beispiel: teilaufgabe(auftrag=\"Lies tests/x.py und nenne die Testnamen\"). Ergebnis später mit agent_status(id).",
     "inputSchema": {"type": "object", "properties": {"auftrag": {"type": "string", "description": "Die Teilaufgabe in einem klaren Satz"}}, "required": ["auftrag"]}},
    {"name": "agent_status", "description": "Stand und Ergebnis eines Hub-Agenten (mit id) oder Liste der eigenen/aller Agenten (ohne id).",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string", "description": "Agent-ID (H-…)"}}}},
    {"name": "agent_nachricht", "description": "Schreibt einem laufenden Hub-Agenten eine Nachricht; er liest sie nach seiner aktuellen Runde und arbeitet danach weiter.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}}, "required": ["id", "text"]}},
    {"name": "agent_stoppen", "description": "Stoppt einen laufenden Hub-Agenten sofort (auch seine Unteragenten bleiben nicht zurück: sie werden mitgestoppt).",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
]
MCP_NAMES = {t["name"] for t in MCP_TOOLS}


def _dir(hid):
    if not ID_RE.match(str(hid or "")):
        raise ValueError("Ungültige Agent-ID")
    d = ORDNER / hid
    if not d.is_dir():
        raise KeyError("Agent nicht gefunden")
    return d


def _json(p, daten=None):
    if daten is None:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return daten


def _log(d, art, text):
    with open(d / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "art": art, "text": str(text)[:1500]}, ensure_ascii=False) + "\n")


def _setze(d, **kw):
    a = _json(d / "auftrag.json")
    a.update(kw)
    _json(d / "auftrag.json", a)
    return a


def starten(ziel, modell=None, von="ki", eltern=None, chat=None):
    ziel = " ".join(str(ziel or "").split())[:4000]
    if len(ziel) < 5:
        raise ValueError("Ziel fehlt (mindestens ein verständlicher Satz)")
    if eltern is not None and not ID_RE.match(str(eltern)):
        eltern = None
    if chat is not None and not CHAT_RE.match(str(chat)):
        chat = None
    if eltern and not chat:                                    # Unteragent erbt den Chat des Elternagenten
        try:
            chat = _json(_dir(eltern) / "auftrag.json").get("chat")
        except (KeyError, ValueError, OSError):
            pass
    hid = "H-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2))
    d = ORDNER / hid
    d.mkdir(parents=True)
    a = {"id": hid, "ziel": ziel, "modell": str(modell or STANDARD_MODELL)[:80], "von": str(von or "ki")[:40], "eltern": eltern, "chat": chat,
         "status": "laeuft", "start": time.time(), "ende": None, "aufgabe": None, "ergebnis": ""}
    _json(d / "auftrag.json", a)
    import hintergrund_aufgaben as ha
    try:
        out = ha.starten({"befehl": "%s -u %s --lauf %s" % (sys.executable, HIER / "hub-agent.py", hid), "titel": "Hub-Agent: " + ziel[:80],
                          "zeitlimit": ZEITLIMIT_S, "ordner": str(HIER)}, "hub-agent")
    except Exception as exc:  # noqa: BLE001 – Lastwächter/Start abgelehnt: nicht als „läuft“ stehen lassen
        _setze(d, status="fehler", ende=time.time(), ergebnis="Start abgelehnt: %s" % exc)
        _log(d, "fehler", "Start abgelehnt: %s" % exc)
        raise ValueError("Start abgelehnt: %s" % exc)
    return _setze(d, aufgabe=(re.search(r"A-\d{8}-\d{6}-[0-9a-f]{4}", out) or [None])[0])


def status(hid):
    d = _dir(hid)
    a = _json(d / "auftrag.json")
    try:
        log = [json.loads(z) for z in (d / "log.jsonl").read_text(encoding="utf-8").splitlines()[-30:]]
    except (OSError, ValueError):
        log = []
    return dict(a, log=log)


def liste(chat=None, eltern=None):
    aus = []
    for d in sorted(ORDNER.glob("H-*"), reverse=True)[:100] if ORDNER.is_dir() else []:
        try:
            a = _json(d / "auftrag.json")
        except (OSError, ValueError):
            continue
        if (chat and a.get("chat") != chat) or (eltern and a.get("eltern") != eltern):
            continue
        aus.append({k: a.get(k) for k in ("id", "ziel", "status", "modell", "von", "eltern", "chat", "start", "ende")})
    return aus


def nachricht(hid, text, von="psyko"):
    d = _dir(hid)
    a = _json(d / "auftrag.json")
    if a.get("status") != "laeuft":
        raise RuntimeError("Agent ist schon %s" % a.get("status"))
    text = str(text or "").strip()
    if not text:
        raise ValueError("Text fehlt")
    with open(d / "nachrichten.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "von": str(von)[:40], "text": text[:8000]}, ensure_ascii=False) + "\n")
    return {"ok": True, "weg": "direkt", "hinweis": "Agent liest die Nachricht nach seiner aktuellen Runde"}


def stoppen(hid, grund="gestoppt"):
    """Sofortiger Stopp: Stopp-Datei, Prozess beenden, alle noch laufenden Unteragenten (Kinder) mit."""
    d = _dir(hid)
    a = _json(d / "auftrag.json")
    if a.get("status") != "laeuft":
        raise RuntimeError("Agent ist schon %s" % a.get("status"))
    (d / "stopp").write_text("1")
    if a.get("aufgabe"):
        import hintergrund_aufgaben as ha
        try:
            ha.stoppen(a["aufgabe"])
        except Exception as exc:  # noqa: BLE001 – Prozess evtl. schon weg
            _log(d, "status", "Prozess-Stopp: %s" % exc)
    _setze(d, status="abgebrochen", ende=time.time())
    _log(d, "status", "Stopp (%s)" % grund)
    for k in liste(eltern=hid):
        if k["status"] == "laeuft":
            try:
                stoppen(k["id"], "Elternagent gestoppt")
            except (KeyError, ValueError, RuntimeError):
                pass
    return {"ok": True, "weg": "direkt", "hinweis": "Prozess beendet"}


def mcp_call(name, args, client):
    args = args if isinstance(args, dict) else {}
    eltern = os.environ.get("NH_AGENT_ID") or None                                      # nur aus der Umgebung des Agenten-Prozesses, nie vom Modell
    chat = args.get("_chat") or os.environ.get("NH_HUB_CHAT_ID") or None
    if name == "teilaufgabe":
        try:
            a = starten(args.get("auftrag"), None, client, eltern, chat)
        except ValueError as e:
            return "NICHT AUSGEFÜHRT: %s. Beispiel: teilaufgabe(auftrag=\"Lies tests/x.py und nenne die Testnamen\")" % (e.args[0] if e.args else e)
        return "Gestartet: %s. Läuft im Hintergrund; Ergebnis mit agent_status(id=\"%s\")." % (a["id"], a["id"])
    if name == "agent_starten":
        a = starten(args.get("ziel"), args.get("modell"), client, eltern, chat)
        return "Gestartet: %s (Modell %s). Läuft im Hintergrund; Stand mit agent_status(id), Ergebnis steht dann dort." % (a["id"], a["modell"])
    if name == "agent_status":
        if args.get("id"):
            s = status(str(args["id"]))
            return json.dumps({k: s.get(k) for k in ("id", "status", "ziel", "modell", "eltern", "ergebnis")} | {"letzte_zeilen": [x.get("text", "")[:200] for x in s["log"][-5:]]}, ensure_ascii=False)
        return json.dumps(liste(chat=chat) if chat else liste()[:20], ensure_ascii=False)
    if name == "agent_nachricht":
        return json.dumps(nachricht(str(args.get("id") or ""), args.get("text"), client), ensure_ascii=False)
    if name == "agent_stoppen":
        return json.dumps(stoppen(str(args.get("id") or "")), ensure_ascii=False)
    raise ValueError("unbekanntes Werkzeug")


# ---------------------------------------------------------------- der Prozess
def _antwort(ki, prompt, opts, werkzeuge):
    msgs = [{"role": "user", "content": prompt}]
    if ki.lokal:
        return str(ki.kichat.reply_local(ki.modell, msgs, ki.term, dict(opts, memory=True), SYS, agent_werkzeuge=werkzeuge).get("reply") or "")
    return str(ki.kichat.reply(ki.ai, [{"role": "user", "content": SYS + "\n\n" + prompt}], ki.term, opts or None).get("reply") or "")


def _neue(d, gelesen):
    try:
        z = (d / "nachrichten.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return [], gelesen
    neu = []
    for x in z[gelesen:]:
        try:
            neu.append(json.loads(x))
        except ValueError:
            pass
    return neu, len(z)


def lauf(hid):
    d = _dir(hid)
    a = _json(d / "auftrag.json")
    os.environ["NH_AGENT_ID"] = hid                                  # Werkzeugaufrufe dieses Prozesses (agent_starten) bekommen diesen Agenten als Eltern
    if a.get("chat"):
        os.environ["NH_HUB_CHAT_ID"] = a["chat"]
    import agent_lauf as al
    import claude_agent
    cid = a.get("chat") if CHAT_RE.match(str(a.get("chat") or "")) else hid    # S-160: Terminal/Shell brauchen eine Chat-ID (Chat des Auftrags, sonst die Agent-ID)
    claude_agent.CTX.chat_id = cid
    modell = a["modell"]
    ai = modell if modell.split(":")[0] in ("claude", "codex", "cloud", "copilot") else "local:" + modell
    ki = al._KI(ai)
    stopp = lambda: (d / "stopp").exists()                          # noqa: E731

    def schritt(name, out):
        _log(d, "werkzeug", "🔧 %s → %s" % (name, str(out)[:200]))
    opts = {"on_step": schritt}
    import agent_steuerung as ast
    werkzeuge = ast.Steuerung(d)  # Nur dieser Agent speichert die zuletzt benutzten Zusatzwerkzeuge (dict) und nimmt die Monitor-Knöpfe ab (S-99: Kontext/Werkzeuge komprimieren).
    _log(d, "auftrag", a["ziel"])
    status_neu, text, gelesen = "fertig", "", 0
    try:
        text = _antwort(ki, "Ziel: " + a["ziel"], opts, werkzeuge)
        _log(d, "text", text[:1200])
        while not stopp():
            neu, gelesen = _neue(d, gelesen)
            if not neu:
                break
            for n in neu:
                _log(d, "psyko" if n.get("von") == "psyko" else "eltern", "%s: %s" % (n.get("von"), n.get("text")))
            text = _antwort(ki, "Bisheriges Ergebnis:\n%s\n\nNeue Nachricht(en) an dich:\n%s\n\nArbeite danach weiter und fasse das Gesamtergebnis zusammen."
                            % (text[:2000], "\n".join("- %s: %s" % (n.get("von"), n.get("text")) for n in neu)), opts, werkzeuge)
            _log(d, "text", text[:1200])
    except Exception as exc:  # noqa: BLE001 – Fehler sichtbar im Protokoll
        status_neu, text = "fehler", "Fehler: %s" % exc
        _log(d, "fehler", text)
    if stopp():
        status_neu = "abgebrochen"
    cur = _json(d / "auftrag.json")
    if cur.get("status") == "laeuft" or status_neu == "fehler":     # Stopp von außen hat den Status schon gesetzt
        _setze(d, status=status_neu, ende=time.time(), ergebnis=text[:TEXT_MAX])
    else:
        _setze(d, ergebnis=text[:TEXT_MAX])
    _log(d, "status", status_neu)
    print(text)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--lauf":
        sys.exit(lauf(sys.argv[2]))
    print(__doc__)
