"""Restart adbd when a dead session is blocking new ones.

The Tonal's adbd serves one TCP client at a time. If Wi-Fi drops mid-session, the dead session
keeps the slot: new clients connect but are never read, and `adb devices` shows "offline".
So look for that signature in /proc/net/tcp instead of probing (a probe would queue up too):
a client whose handshake sits unread, while the slot is held by an older connection from the same
machine, or by nobody. A Mac only reconnects once its own session is gone, so that holder is dead.
A client waiting behind a different machine's session is left to wait.
"""
import subprocess, sys, time

INTERVAL_S, STRIKES, COOLDOWN_S = 20, 3, 120
PORT, HEADER_BYTES = "15B3", 24  # :5555; an unread CNXN is at least one 24-byte header
ESTABLISHED, CLOSE_WAIT = "01", "08"


def blocked(table):
    """Return the hex IPs of clients stuck behind a dead session, given /proc/net/tcp text."""
    holders, waiting = set(), set()
    for line in table.splitlines()[1:]:
        f = line.split()
        if len(f) < 5 or f[1].split(":")[1] != PORT or f[3] not in (ESTABLISHED, CLOSE_WAIT):
            continue
        ip, unread = f[2].split(":")[0], int(f[4].split(":")[1], 16)
        if unread >= HEADER_BYTES:
            waiting.add(ip)
        elif f[3] == ESTABLISHED:
            holders.add(ip)
    return {ip for ip in waiting if not holders or ip in holders}


def log(msg):
    print(time.strftime("%F %T"), msg, flush=True)


def main():
    strikes = 0
    log("watchdog started")
    while True:
        time.sleep(INTERVAL_S)
        with open("/proc/net/tcp") as f:
            strikes = strikes + 1 if blocked(f.read()) else 0
        if strikes >= STRIKES:
            log("adbd blocked by a dead session; restarting it")
            subprocess.call(["/system/bin/sh", "-c",
                "setprop service.adb.tcp.port 5555; stop adbd; sleep 1; start adbd"])
            strikes = 0
            time.sleep(COOLDOWN_S)


if __name__ == "__main__":
    sys.exit(main())
