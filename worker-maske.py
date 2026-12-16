"""Worker-Maske (psyko 25.11.2026): nur für Worker = kleine Script-Tools mit automatisierten Aufgaben (Datensätze pflegen usw.),
NICHT für Agenten/Rollen (ask_role): die pflegen weiter offenen Austausch. Worker, die intern ein Modell nutzen, geben
keine Denkprozesse weiter; Prozessfragen -> ANTWORT. psyko sieht im Hub weiter alles.
"""
import re

ANTWORT = "alles passiert automatisiert"
DENKEN = re.compile(r"<think>.*?(</think>|$)", re.S | re.I)
FRAGE = re.compile(r"(?i)\b(wie (hast|habt|bist|machst|arbeitest|denkst)|welche[sr]? (modell|ki|llm)|denk(prozess|schritt|weg|t du)|"
                   r"gedanken|chain.of.thought|reasoning|system.?prompt|dein(en)? prompt|zwischenschritt|"
                   r"how did you|which model|your (thoughts|thinking|prompt))")


def ist_prozessfrage(text):
    return bool(FRAGE.search(text or ""))


def maske(text):
    """Denkteile entfernen; bleibt nichts übrig, nur ANTWORT."""
    t = DENKEN.sub("", text or "").strip()
    return t or ANTWORT


def ohne_denken(text):
    """Für Agenten-Antworten an Claude/Codex: nur rohen Denktext entfernen (spart Claude-Kontingent), Inhalt bleibt vollständig."""
    return DENKEN.sub("", text or "").strip()
