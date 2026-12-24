# Remote access: SSH and an adb watchdog

- **SSH:** Termux OpenSSH on port 8022, root, keys only. Starts at boot.
- **adb watchdog:** the Tonal's `adbd` serves one TCP client at a time, so a session killed by a Wi-Fi dropout blocks
  every new one (`adb devices` says `offline`). The watchdog spots that and restarts `adbd` after about a minute.

Put your public key in `authorized_keys` here (git ignores it), then:

```bash
adb push scripts/remote-access /data/local/tmp/
adb shell "su -c 'sh /data/local/tmp/remote-access/install.sh'"
ssh -p 8022 root@<tonal-ip>
```

Copy large files with `scp -P 8022`: it is much faster than `adb push` over Wi-Fi. Run `pm` and `am` through
`adb shell`; they crash in the SSH session, which has Termux's libraries on its path.
