#!/system/bin/sh
# Boot script: keep key-only sshd (:8022) and the adbd watchdog running.
R=/data/swonal/remote
P=/data/data/com.termux/files/usr
(
    while [ "$(getprop sys.boot_completed)" != "1" ]; do sleep 2; done
    ( while true; do
        LD_LIBRARY_PATH=$P/lib $P/bin/sshd -D -e -f $R/sshd_config >$R/sshd.log 2>&1
        sleep 10
      done ) &
    ( while true; do
        PYTHONHOME=$P LD_LIBRARY_PATH=$P/lib $P/bin/python3 $R/adb_watchdog.py >$R/adb_watchdog.log 2>&1
        sleep 10
      done ) &
) </dev/null >/dev/null 2>&1 &
