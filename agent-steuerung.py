"""agent-steuerung.py (S-99, lip161 15.12.2026): zwei Knöpfe je Agentenzeile im Systemmonitor – „Kontext sichern + komprimieren“ und „Werkzeuge komprimieren“.
Sie wirken NUR auf den einen Agenten, fragen nicht nach und fälschen nichts. Ein echter Weg besteht nur für einen laufenden Hub-Agenten mit lokalem Modell
(Prozess hub-agent.py → kichat.reply_local): dort liegen Verlauf und geladene Werkzeuge im Prozess. Für alle anderen Agentenarten gibt es technisch keinen Weg
von außen (Claude-Unteragent: /compact gilt nur für die ganze Sitzung; Cloud-/Abo-Agent: Kontext liegt im Anbieter-Prozess) – dort liefert fähig() den Grund
für den ausgegrauten Knopf.
Ablauf: der Monitor ruft anfordern(id, art) → Flaggendatei im Agentenordner (daten/hub-agenten/<id>/) + steuerung.json (stand „angefordert“).
Der Agentenprozess nimmt die Flagge zu Beginn der nächsten Modellrunde ab (Steuerung.abholen), führt sie aus und meldet das Ergebnis in steuerung.json und im
Protokoll des Agenten (log.jsonl, Art „status“):
  werkzeuge  alle nachgeladenen Zusatzwerkzeuge sofort entladen (wie die Auto-Bereinigung S-98, nur ohne Wartezeit; Kernwerkzeuge bleiben)
  kontext    1) Sicherung: kompletter Verlauf (maskiert) als kontext-sicherung-<zeit>.md im Agentenordner, 2) älterer Verlauf wird durch eine Zusammenfassung
             des lokalen Modells ersetzt; Ziel (erste Nachricht) und die jüngste Runde bleiben."""
import json
import time
from pathlib import Path

import bindestrich  # noqa: F401

ARTEN = ("werkzeuge", "kontext")
FLAGGE = {"werkzeuge": "werkzeuge-komprimieren", "kontext": "kontext-komprimieren"}
STATUS_DATEI = "steuerung.json"
CLOUD_VORSILBEN = ("claude", "codex", "cloud", "copilot")      # wie hub_agent.lauf: diese Modelle laufen über Anbieter-Prozesse, nicht über reply_local
MIN_MITTE = 4                                                  # weniger ältere Nachrichten (≈ 2 Runden) lohnen die Komprimierung nicht
BLOCK_ZEICHEN = 12000                                          # ein Zusammenfassungs-Abschnitt (rollend, vorherige Zusammenfassung wird mitgegeben)
MAX_BLOECKE = 6
MSG_KLIPP = 900

GRUND_UNTERAGENT = {
    "kontext": "Unteragent einer Claude-Sitzung: Claude Code komprimiert (/compact) nur die ganze Sitzung, nicht einen einzelnen Unteragenten – kein Weg von außen.",
    "werkzeuge": "Unteragent einer Claude-Sitzung: Claude Code lädt und entlädt Werkzeuge selbst – kein Eingriff je Unteragent von außen möglich.",
}
GRUND_CLOUD = "Hub-Agent mit Claude-/Codex-/Cloud-Modell: Verlauf und Werkzeuge liegen im Anbieter-Prozess – kein Weg von außen."


def _ordner():
    import hub_agent as ha
    return ha.ORDNER


def lokal(modell):
    """Gleiche Regel wie hub_agent.lauf: Modelle mit Anbieter-Vorsilbe laufen nicht über reply_local."""
    return str(modell or "").split(":")[0] not in CLOUD_VORSILBEN


def faehig(agent_id, modell="", zustand=""):
    """{art: {"ok": bool, "grund": str}} – ok nur für einen laufenden Hub-Agenten mit lokalem Modell. Grund = Text für den Tooltip des ausgegrauten Knopfs."""
    import hub_agent as ha
    if not ha.ID_RE.match(str(agent_id or "")):
        return {a: {"ok": False, "grund": GRUND_UNTERAGENT[a]} for a in ARTEN}
    if not lokal(modell):
        return {a: {"ok": False, "grund": GRUND_CLOUD} for a in ARTEN}
    if zustand not in ("laeuft", "wartet"):
        g = "Der Agent läuft nicht mehr (%s) – nur ein laufender Agent kann Kontext oder Werkzeuge ändern." % (zustand or "unbekannt")
        return {a: {"ok": False, "grund": g} for a in ARTEN}
    return {a: {"ok": True, "grund": ""} for a in ARTEN}


def _schreiben(p, daten):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def stand(agent_id):
    """steuerung.json eines Hub-Agenten ({} wenn keine)."""
    try:
        return json.loads((_ordner() / agent_id / STATUS_DATEI).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _stand_setzen(d, art, wert, text):
    try:
        s = json.loads((d / STATUS_DATEI).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    s[art] = {"stand": wert, "ts": time.time(), "text": str(text)[:300]}
    _schreiben(d / STATUS_DATEI, s)


def anfordern(agent_id, art):
    """Aus dem Monitor: Wunsch für einen Agenten ablegen. Prüft Agent, Zustand und Modell – sonst ValueError/RuntimeError mit dem Grund (kein stilles Ignorieren)."""
    import hub_agent as ha
    if art not in ARTEN:
        raise KeyError("unbekannte Aktion: " + str(art))
    d = ha._dir(agent_id)                                       # ValueError (ungültige ID) / KeyError (nicht gefunden)
    a = ha._json(d / "auftrag.json")
    f = faehig(agent_id, a.get("modell"), "laeuft" if a.get("status") == "laeuft" else str(a.get("status") or ""))[art]
    if not f["ok"]:
        raise RuntimeError(f["grund"])
    (d / FLAGGE[art]).write_text(str(time.time()), encoding="utf-8")
    _stand_setzen(d, art, "angefordert", "angefordert – der Agent führt es zu Beginn seiner nächsten Modellrunde aus")
    ha._log(d, "status", "Monitor: %s angefordert" % ("Kontext sichern + komprimieren" if art == "kontext" else "Werkzeuge komprimieren"))
    return {"ok": True, "art": art, "stand": "angefordert", "hinweis": "Der Agent führt es zu Beginn seiner nächsten Modellrunde aus."}


class Steuerung(dict):
    """Ersatz für das Werkzeug-Wörterbuch eines Hub-Agenten (agent_werkzeuge in kichat.reply_local: Name → letzte Nutzung). Zusätzlich nimmt der Agent hier
    die Wünsche aus dem Monitor ab. Ein normales dict (z. B. im Chat) hat diese Methoden nicht – dort ändert sich nichts."""

    def __init__(self, ordner):
        super().__init__()
        self.ordner = Path(ordner)

    def abholen(self):
        """Liegende Flaggen abnehmen (löschen) und ihre Arten zurückgeben."""
        aus = []
        for art in ARTEN:
            try:
                (self.ordner / FLAGGE[art]).unlink()
                aus.append(art)
            except OSError:
                pass
        return aus

    def melden(self, art, wert, text):
        """Ergebnis in steuerung.json und ins Protokoll des Agenten."""
        import hub_agent as ha
        _stand_setzen(self.ordner, art, wert, text)
        ha._log(self.ordner, "status", ("Werkzeuge komprimieren: " if art == "werkzeuge" else "Kontext sichern + komprimieren: ") + str(text))


# ---------------------------------------------------------------- Kontext
def _text(m):
    """Eine Nachricht als Text (Werkzeugaufrufe mit Namen und Argumenten, gekürzt)."""
    t = str(m.get("content") or "")
    for c in m.get("tool_calls") or []:
        f = (c or {}).get("function") or {}
        t += "\n[Aufruf %s %s]" % (f.get("name"), json.dumps(f.get("arguments"), ensure_ascii=False)[:400])
    return t


def _maskieren(t):
    import claude_sitzung as cs                                 # gleiche Maskierung wie die Agenten-Ansicht (Schlüssel, Kennwörter)
    return cs._maskieren(t)


def teilung(msgs):
    """(mitte_start, tail_start): msgs[0]=System und msgs[1]=Ziel bleiben, ab der letzten Assistentennachricht (samt Werkzeugergebnissen) bleibt alles; dazwischen wird zusammengefasst.
    None, wenn keine jüngste Runde existiert."""
    j = max((i for i, m in enumerate(msgs) if i >= 2 and m.get("role") == "assistant"), default=None)
    return (2, j) if j is not None else None


def komprimieren(msgs, zusammenfassen, ordner):
    """Verlauf in-place komprimieren. zusammenfassen(text) -> str (lokales Modell). Rückgabe {"stand": erledigt|nichts|fehler, "text": …, "sicherung": Dateiname|""}.
    Reihenfolge: erst Sicherung schreiben, dann zusammenfassen, erst bei nicht leerer Zusammenfassung wird der Verlauf ersetzt (nie Verlust bei Fehler)."""
    t = teilung(msgs)
    if not t or t[1] - t[0] < MIN_MITTE:
        return {"stand": "nichts", "text": "Verlauf noch zu kurz (%d Nachrichten) – nichts komprimiert, nichts verändert" % len(msgs), "sicherung": ""}
    von, bis = t
    ordner = Path(ordner)
    name = "kontext-sicherung-%s.md" % time.strftime("%Y%m%d-%H%M%S")
    try:
        voll = "\n\n".join("## %s\n%s" % (m.get("role"), _text(m)) for m in msgs)
        (ordner / name).write_text("# Kontext-Sicherung (S-99, %s)\n\n%s\n" % (time.strftime("%d.%m.%Y %H:%M:%S"), _maskieren(voll)), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 – ohne Sicherung wird nichts gekürzt
        return {"stand": "fehler", "text": "Sicherung nicht möglich (%s) – nichts komprimiert" % type(exc).__name__, "sicherung": ""}
    mitte = msgs[von:bis]
    teile = ["%s: %s" % (m.get("role"), _text(m)[:MSG_KLIPP]) for m in mitte]
    summe, i, n = "", 0, 0
    try:
        while i < len(teile) and n < MAX_BLOECKE:
            kopf = ("Bisherige Zusammenfassung:\n" + summe + "\n\nNeuer Abschnitt:\n") if summe else ""
            block = ""
            while i < len(teile) and len(kopf) + len(block) + len(teile[i]) + 2 <= BLOCK_ZEICHEN:
                block += teile[i] + "\n\n"
                i += 1
            if not block:
                block = teile[i][:max(200, BLOCK_ZEICHEN - len(kopf) - 2)]
                i += 1
            summe = _maskieren(str(zusammenfassen(kopf + block) or "").strip())
            n += 1
        if i < len(teile):                                        # sehr langer Verlauf: Rest nur gekürzt anhängen, nie stillschweigend weglassen
            summe += "\n(Weitere %d ältere Nachrichten stehen nur in der Sicherung %s.)" % (len(teile) - i, name)
    except Exception as exc:  # noqa: BLE001
        return {"stand": "fehler", "text": "Zusammenfassung fehlgeschlagen (%s) – Verlauf unverändert, Sicherung %s liegt vor" % (type(exc).__name__, name), "sicherung": name}
    if not summe:
        return {"stand": "fehler", "text": "Zusammenfassung leer – Verlauf unverändert, Sicherung %s liegt vor" % name, "sicherung": name}
    vorher = sum(len(_text(m)) for m in msgs)
    msgs[von:bis] = [{"role": "system", "content": "Kontext komprimiert (auf Anforderung aus dem Systemmonitor; Sicherung des vollen Verlaufs: %s). "
                      "Zusammenfassung der %d älteren Nachrichten:\n%s" % (name, len(mitte), summe)}]
    nachher = sum(len(_text(m)) for m in msgs)
    return {"stand": "erledigt", "sicherung": name,
            "text": "%d ältere Nachrichten zusammengefasst, Verlauf %d → %d Zeichen, Sicherung %s" % (len(mitte), vorher, nachher, name)}
