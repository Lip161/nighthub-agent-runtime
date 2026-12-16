"""Tests hub-agent.py + Anbindung an die Unteragenten-Ansicht (AP 7+9, GRUNDLAGE): Start (Lastwächter-Attrappe), Eltern/Chat-Vererbung, Nachricht, Stopp samt Kindern,
Prozess-Lauf mit Fake-KI (Runden, Nachricht, Unteragent aus dem Prozess heraus), Werkzeug-Registrierung für lokale Modelle/Codex.
Aufruf: python3 tests/hub-agent-test.py"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HUB))
sys.dont_write_bytecode = True
import bindestrich  # noqa: E402,F401
import hub_agent as ha  # noqa: E402
import hintergrund_aufgaben as hga  # noqa: E402
import unteragenten_quelle as uq  # noqa: E402
import unteragenten_eingriff as ue  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="nh-hub-agent-test-"))
ha.ORDNER = TMP / "hub-agenten"
GESTARTET, GESTOPPT = [], []
hga.starten = lambda a, von: (GESTARTET.append((a, von)) or "Gestartet: A-20261211-200000-abcd (x)")
hga.stoppen = lambda aid: GESTOPPT.append(aid)


class FakeKI:
    """Ersatz für agent_lauf._KI: antwortet reihum; ruft optional agent_starten aus dem Prozess heraus (Unteragent)."""
    antworten, aufrufe = [], []

    def __init__(self, ai, term=None, opts=None):
        self.lokal, self.ai, self.modell, self.term = False, ai, ai, None
        self.kichat = self

    def reply(self, ai, msgs, term, opts):
        FakeKI.aufrufe.append(msgs[0]["content"])
        if callable(opts and opts.get("on_step")):
            opts["on_step"]("befehl_ausfuehren", "ok")
        if FakeKI.antworten and FakeKI.antworten[0] == "UNTERAGENT":
            FakeKI.antworten.pop(0)
            ha.mcp_call("agent_starten", {"ziel": "Unteraufgabe vom Enkel bearbeiten"}, "agent")
        return {"reply": FakeKI.antworten.pop(0) if FakeKI.antworten else "fertig"}


class T(unittest.TestCase):
    def setUp(self):
        GESTARTET.clear(); GESTOPPT.clear(); FakeKI.antworten, FakeKI.aufrufe = [], []
        os.environ.pop("NH_AGENT_ID", None); os.environ.pop("NH_HUB_CHAT_ID", None)
        uq._cache.clear()

    def test_01_starten_und_liste(self):
        a = ha.starten("Prüfe die Logdatei auf Fehler", None, "chat-lokal", None, "chat-1")
        self.assertRegex(a["id"], r"^H-\d{8}-\d{6}-[0-9a-f]{4}$")
        self.assertEqual((a["status"], a["chat"], a["aufgabe"]), ("laeuft", "chat-1", "A-20261211-200000-abcd"))
        self.assertIn("--lauf %s" % a["id"], GESTARTET[0][0]["befehl"])
        self.assertEqual([x["id"] for x in ha.liste(chat="chat-1")], [a["id"]])
        self.assertEqual(ha.liste(chat="anderer"), [])

    def test_02_validierung(self):
        with self.assertRaises(ValueError):
            ha.starten("x")
        with self.assertRaises(ValueError):
            ha.status("../../etc")
        with self.assertRaises(KeyError):
            ha.status("H-20260101-000000-0000")

    def test_03_nachricht_stopp_kinder(self):
        e = ha.starten("Elternagent mit Unteragenten", None, "c", None, "chat-2")
        k = ha.starten("Unteragent des Elternagenten", None, "c", e["id"], None)
        self.assertEqual(k["chat"], "chat-2")                                   # Chat geerbt
        self.assertEqual(ha.nachricht(e["id"], "bitte kürzer")["weg"], "direkt")
        self.assertIn("bitte kürzer", (ha.ORDNER / e["id"] / "nachrichten.jsonl").read_text())
        ha.stoppen(e["id"])
        self.assertEqual(ha.status(e["id"])["status"], "abgebrochen")
        self.assertEqual(ha.status(k["id"])["status"], "abgebrochen")            # Kind mitgestoppt
        self.assertEqual(len(GESTOPPT), 2)
        with self.assertRaises(RuntimeError):
            ha.nachricht(e["id"], "noch eine")
        with self.assertRaises(RuntimeError):
            ha.stoppen(e["id"])

    def test_04_lauf_runden_nachricht_und_unteragent(self):
        import agent_lauf as al
        orig = al._KI
        al._KI = FakeKI
        try:
            a = ha.starten("Ein Ziel mit Unteragent", "claude:cc", "chat-x", None, "chat-3")
            ha.nachricht(a["id"], "Zusatz von psyko")
            FakeKI.antworten = ["UNTERAGENT", "Erste Antwort", "Zweite Antwort nach Nachricht"]
            ha.lauf(a["id"])
        finally:
            al._KI = orig
        s = ha.status(a["id"])
        self.assertEqual((s["status"], s["ergebnis"]), ("fertig", "Zweite Antwort nach Nachricht"))
        self.assertEqual(len(FakeKI.aufrufe), 2)
        self.assertIn("Zusatz von psyko", FakeKI.aufrufe[1])
        arten = [x["art"] for x in s["log"]]
        self.assertIn("werkzeug", arten)
        self.assertIn("psyko", arten)
        kinder = ha.liste(eltern=a["id"])                                       # Unteragent aus dem Prozess: Eltern + Chat aus der Umgebung
        self.assertEqual(len(kinder), 1)
        self.assertEqual((kinder[0]["eltern"], kinder[0]["chat"]), (a["id"], "chat-3"))

    def test_05_lauf_stopp_und_fehler(self):
        import agent_lauf as al
        orig = al._KI
        al._KI = FakeKI
        try:
            a = ha.starten("Zielstopp wird gesetzt", "claude:cc", "c", None, None)
            (ha.ORDNER / a["id"] / "stopp").write_text("1")
            FakeKI.antworten = ["x"]
            ha.lauf(a["id"])
            self.assertEqual(ha.status(a["id"])["status"], "abgebrochen")

            class Kaputt(FakeKI):
                def reply(self, *a, **k):
                    raise RuntimeError("Modell weg")
            al._KI = Kaputt
            b = ha.starten("Ziel mit Fehler im Modell", "claude:cc", "c", None, None)
            ha.lauf(b["id"])
            s = ha.status(b["id"])
            self.assertEqual(s["status"], "fehler")
            self.assertIn("Modell weg", s["ergebnis"])
        finally:
            al._KI = orig

    def test_06_quelle_hub_agenten_und_ereignisse(self):
        a = ha.starten("Ziel für die Ansicht", None, "chat-4", None, "chat-4")
        ha._log(ha.ORDNER / a["id"], "auftrag", "Ziel für die Ansicht")
        ha._log(ha.ORDNER / a["id"], "werkzeug", "🔧 datei_lesen → ok token=GEHEIM123")
        ha._log(ha.ORDNER / a["id"], "text", "Ergebnis da")
        ag = uq.liste_chat({"cwd": "", "sid": ""}, "chat-4")
        self.assertEqual([x["id"] for x in ag], [a["id"]])
        self.assertEqual((ag[0]["zustand"], ag[0]["quelle"], ag[0]["schritte_n"]), ("laeuft", "lokal", 1))
        ev, n = uq.ereignisse_fuer({"cwd": "", "sid": ""}, a["id"], 0)
        self.assertEqual([e["art"] for e in ev], ["auftrag", "werkzeug", "text"])
        self.assertNotIn("GEHEIM123", json.dumps(ev))
        ev2, _ = uq.ereignisse_fuer({"cwd": "", "sid": ""}, a["id"], 2)
        self.assertEqual([e["art"] for e in ev2], ["text"])

    def test_07_eingriff_direkt_ohne_hauptsitzung(self):
        a = ha.starten("Ziel für den Eingriff", None, "chat-5", None, "chat-5")
        z = {"cwd": "", "sid": ""}
        r = ue.ausfuehren(z, "chat-5", True, {"op": "nachricht", "agent": a["id"], "text": "Stufe 2 geht direkt"})
        self.assertEqual(r["weg"], "direkt")
        self.assertIn("Stufe 2", (ha.ORDNER / a["id"] / "nachrichten.jsonl").read_text())
        r = ue.ausfuehren(z, "chat-5", True, {"op": "stopp", "agent": a["id"]})
        self.assertEqual(r["weg"], "direkt")
        with self.assertRaises(RuntimeError):
            ue.ausfuehren(z, "chat-5", True, {"op": "stopp", "agent": a["id"]})

    def test_08_werkzeuge_fuer_jeden_chat(self):
        """GRUNDLAGE: die Agenten-Werkzeuge sind im Hub-Werkzeugverzeichnis und für lokale Modelle/Codex freigegeben."""
        import mcp_werkzeuge as mw
        frei = set(json.load(open(HUB / "lokale-werkzeuge.json"))["erlaubt"])
        for n in ("agent_starten", "agent_status", "agent_nachricht", "agent_stoppen"):
            self.assertIn(n, mw.NAMES)
            self.assertIn(n, frei)
        self.assertEqual(json.load(open(HUB / "lokale-werkzeuge.json"))["codex_nicht"], [])
        out = mw.call("agent_starten", {"ziel": "Werkzeugweg prüfen: ein Satz", "_eltern": "H-20200101-000000-0000"}, "test")
        self.assertIn("Gestartet: H-", out)
        hid = out.split("Gestartet: ")[1].split(" ")[0]
        self.assertIsNone(ha.status(hid)["eltern"], "_eltern vom Modell darf nicht wirken")

    def test_09_modell_kann_chat_nicht_faelschen_kichat(self):
        import kichat
        src = (HUB / "kichat.py").read_text()
        self.assertIn('"agent_starten", "agent_status"', src)


if __name__ == "__main__":
    r = unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromTestCase(T))
    os.system("gio trash '%s' 2>/dev/null" % TMP)
    print("ERGEBNIS: %s (%d Tests, %d Fehler)" % ("OK" if r.wasSuccessful() else "FEHLER", r.testsRun, len(r.failures) + len(r.errors)))
    sys.exit(0 if r.wasSuccessful() else 1)
