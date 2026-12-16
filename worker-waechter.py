"""Worker-Waechter (B-02, 02.12.2026): laeuft in der Sandbox als PID 1 eines eigenen PID-Namensraums (bwrap --as-pid-1).

stdin ist das Leseende einer Pipe; das Schreibende haelt nur der Hub. Der Hub schreibt nie – wird stdin lesbar, ist die Pipe
zu (Stopp, Zeitlimit, Hub abgestuerzt). Dann endet der Waechter, und Linux beendet alle Prozesse des Namensraums, auch
abgekoppelte Kinder. Endet der Befehl normal, endet der Waechter mit dessen Exit-Code (Hintergrundreste enden mit).
Sammelt verwaiste Kinder ein (PID-1-Pflicht). Kein Signal an eine Prozessnummer ausserhalb des eigenen Namensraums."""
import os
import select
import subprocess
import sys


def _ende(timeout):
    return bool(select.select([0], [], [], timeout)[0])


def laufen(argv):
    if os.getpid() != 1:
        raise RuntimeError("Worker-Waechter braucht Namespace-PID 1")
    if not argv or _ende(0):
        return 125
    kind = subprocess.Popen(argv, stdin=subprocess.DEVNULL)
    while True:
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                pid = 0
            if pid == 0:
                break
            if pid == kind.pid:
                code = os.waitstatus_to_exitcode(status)
                return code if code >= 0 else 128 - code
        if _ende(0.1):
            return 125


if __name__ == "__main__":
    sys.exit(laufen(sys.argv[1:]))
