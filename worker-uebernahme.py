"""worker-uebernahme.py (Hub-Umzug U11, Coder 10.12.2026, psyko-Freigabe): Worker-Läufe überleben einen Hub-Neustart.

Hub-Worker (Art normal) laufen seit U11 in einer eigenen systemd-Scope-Einheit nh-worker-<id>-<rnd>.scope; Ausgabe und Rückgabewert
stehen in worker/<id>/lauf/ (out, err, code), dazu lauf.json (pid, unit, start, Zeitlimit). Holt der Hub den Lauf selbst ab, wird
lauf.json zu lauf.json.fertig. Steht beim Hub-Start noch eine lauf.json da, hat der Lauf den Neustart überlebt:
 - läuft er noch (pid lebt und gehört zur Einheit): als laufend eintragen (Status „läuft“, stoppbar über systemd), abwarten,
   Zeitlimit weiter durchsetzen;
 - ist er fertig: Ergebnis wie bei einem normalen Lauf ins Protokoll (ws.log_run) und in die Ausgabe (_write).
Wiederholungen (wiederholen) und der Lastplatz (worker_platz) gelten für übernommene Läufe nicht mehr."""
import json
import os
import threading
import time
from pathlib import Path

import bindestrich  # noqa: F401
import worker_store as ws
import worker_optionen as wo

TAKT_S = 5


def _meta(d):
    try:
        return json.loads((d / "lauf.json").read_text())
    except (OSError, ValueError):
        return None


def _lebt(m):
    """pid lebt UND gehört zur Scope-Einheit des Laufs (nach Neustart des Rechners könnte die Nummer neu vergeben sein)."""
    try:
        cg = Path("/proc/%d/cgroup" % int(m.get("pid"))).read_text()
    except (OSError, TypeError, ValueError):
        return False
    return bool(m.get("unit")) and m["unit"] in cg


def _code(d):
    try:
        return int((d / "code").read_text().strip())
    except (OSError, ValueError):
        return None


def abschliessen(wid, d, m, abgebrochen=""):
    """Ergebnis eines übernommenen Laufs protokollieren (wie worker-run._job/_do für Art normal)."""
    import worker_run as wr
    from worker_sandbox import _datei_lesen
    code, out, err = _code(d), _datei_lesen(d / "out"), _datei_lesen(d / "err")
    t0 = float(m.get("start") or m.get("lauf_start") or time.time())
    rec = {"start": round(t0, 1), "ausloeser": m.get("ausloeser") or "?", "uebernommen": True}
    try:
        w = ws.load(wid)
        if abgebrochen or code is None:
            raise RuntimeError(abgebrochen or "Lauf endete ohne Rückgabewert (abgebrochen/getötet)")
        if code == 1 and wo.get(w, "exit_befunde") and out.strip():
            out = out + ("\n--- stderr (Ende) ---\n" + err.strip()[-600:] if err.strip() else "")
            rec["befunde"] = True
        elif code != 0:
            raise RuntimeError("Befehl endete mit Code %d: %s" % (code, (err or out).strip()[-600:]))
        wr._write(w, out)
        rec.update(ok=True, auszug=out.strip()[-2000:])
    except Exception as exc:  # noqa: BLE001 – jeder Fehler ins Protokoll
        rec.update(ok=False, fehler=str(exc)[:800])
    rec["dauer"] = round(time.time() - t0, 1)
    if not rec["ok"] and abgebrochen != "gestoppt":     # Review-Auflage: wie _job – Fehler nach Übernahme nicht still
        try:
            rec["benachrichtigt"] = wo.benachrichtigen(ws.load(wid), rec["fehler"], ws.wdir(wid))
        except Exception as exc:  # noqa: BLE001 – Protokoll geht vor
            rec["benachrichtigt"] = False
            print("worker-uebernahme: Benachrichtigung %s fehlgeschlagen: %s" % (wid, exc), flush=True)
    try:
        ws.log_run(wid, rec)
        ws.trim_runs(wid, int(wo.get(ws.load(wid), "behalten_laeufe")))
    except (KeyError, OSError, ValueError):
        pass
    try:
        os.replace(d / "lauf.json", d / "lauf.json.fertig")
    except OSError:
        pass
    return rec


def _beobachten(wid, d, m, keep):
    import worker_run as wr
    from worker_sandbox import abbrechen
    grenze = float(m.get("lauf_start") or time.time()) + int(m.get("limit") or 3600)
    grund = ""
    try:
        while _lebt(m) and _code(d) is None:
            if time.time() > grenze and not grund:
                grund = "Zeitlimit von %d s überschritten" % int(m.get("limit") or 0)
                abbrechen(keep, sofort=True)
            if keep.get("gestoppt") and not grund:
                grund = "gestoppt"
            time.sleep(TAKT_S)
        time.sleep(0.5)                                  # code.tmp -> code (mv) abwarten
        abschliessen(wid, d, m, grund)
    finally:
        with wr._lock:
            if wr._running.get(wid) is keep:
                wr._running.pop(wid, None)


def uebernehmen():
    """Beim Hub-Start: alle noch offenen Läufe übernehmen. Gibt {wid: 'laeuft'|'abgeschlossen'} zurück."""
    import worker_run as wr
    aus = {}
    for w in ws.all_workers():
        wid = w["id"]
        d = next((x for x in ws.lauf_dirs(wid) if _meta(x)), None)    # neuer Ort (S-83-Pruefung) oder alter worker/<id>/lauf
        m = _meta(d) if d else None
        if not m:
            continue
        if _lebt(m) and _code(d) is None:
            keep = {"start": float(m.get("start") or time.time()), "proc": None, "ausloeser": m.get("ausloeser"),
                    "uebernommen_unit": m.get("unit"), "sig": threading.Lock()}
            with wr._lock:
                if wid in wr._running:
                    continue
                wr._running[wid] = keep
                wr._last[wid] = keep["start"]
            threading.Thread(target=_beobachten, args=(wid, d, m, keep), name="worker-uebernommen-" + wid, daemon=True).start()
            aus[wid] = "laeuft"
        else:
            abschliessen(wid, d, m)
            aus[wid] = "abgeschlossen"
    if aus:
        print("worker-uebernahme: %s" % ", ".join("%s=%s" % kv for kv in sorted(aus.items())), flush=True)
    return aus


def starten():
    try:
        return uebernehmen()
    except Exception as exc:  # noqa: BLE001 – Hub-Start nie daran scheitern lassen
        print("worker-uebernahme: Fehler %s" % exc, flush=True)
        return {}
