#!/system/bin/sh
# Run as root on the Tonal from the pushed folder.
T=/data/local/tmp/remote-access; R=/data/swonal/remote; P=/data/data/com.termux/files/usr
if [ ! -x $P/bin/sshd ]; then
  su u0_a61 -c "export PREFIX=$P HOME=/data/data/com.termux/files/home LD_LIBRARY_PATH=$P/lib PATH=$P/bin:/system/bin TMPDIR=$P/tmp DEBIAN_FRONTEND=noninteractive; apt-get install -y openssh" 2>&1 | tail -6
fi
[ -x $P/bin/sshd ] || { echo "FAIL openssh"; exit 1; }
mkdir -p $R; chmod 0700 $R; chown 0:0 $R
cp $T/sshd_config $T/authorized_keys $T/adb_watchdog.py $R/ || exit 1
chmod 0600 $R/sshd_config $R/authorized_keys $R/adb_watchdog.py; chown 0:0 $R/*
export LD_LIBRARY_PATH=$P/lib
[ -f $R/ssh_host_ed25519_key ] || $P/bin/ssh-keygen -q -t ed25519 -N "" -C tonal -f $R/ssh_host_ed25519_key
$P/bin/sshd -t -f $R/sshd_config || { echo "FAIL sshd config"; exit 1; }
$P/bin/ssh-keygen -lf $R/ssh_host_ed25519_key.pub
unset LD_LIBRARY_PATH
cp $T/97-swonal-remote.sh /data/adb/service.d/ && chmod 0700 /data/adb/service.d/97-swonal-remote.sh && chown 0:0 /data/adb/service.d/97-swonal-remote.sh
if ps | grep adb_watchdog.py | grep -v grep >/dev/null || [ -f $R/sshd.pid ] && kill -0 $(cat $R/sshd.pid) 2>/dev/null; then echo "already running; reboot to apply changes"
else nohup sh /data/adb/service.d/97-swonal-remote.sh >/dev/null 2>&1; fi
sleep 4; cat $R/sshd.log $R/adb_watchdog.log; echo DONE
