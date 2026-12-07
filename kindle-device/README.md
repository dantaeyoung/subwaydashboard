# Kindle 4 side

Scripts that run on the jailbroken Kindle 4 (firmware 4.1.x, kernel 2.6.31) that
displays the dashboard. Reached over SSH (`ssh kindle`) via Wi-Fi or Tailscale.

| File | Installed as | What it does |
|---|---|---|
| `ferrydash.sh` | `/var/local/ferrydash/ferrydash.sh` | Always-awake display loop: fetches the dashboard PNG every 30 s (NAS as fallback), redraws only when it changes, full e-ink refresh at most every 5 min, toggles Wi-Fi after repeated failures, shows a "NO CONNECTION" warning when data goes stale. Replaces kindle-dash, whose suspend-between-refreshes loop kept losing Wi-Fi |
| `ferrydash.init` | `/etc/init.d/ferrydash` + `/etc/rc5.d/S99ferrydash` | Starts it at boot. `stop` brings back the normal Kindle UI. Create `/mnt/us/ferrydash/DISABLE` to skip it at boot |
| `tailscale.init` | `/etc/init.d/tailscale` + `/etc/rc5.d/S83tailscale` | Starts `tailscaled` (userspace networking: the kernel has no TUN driver) |
| `patch_epoll.py` | run on your computer | Patches Go `linux/arm` binaries (Tailscale) to call `epoll_wait` instead of `epoll_pwait`, which this kernel stubs out. Needed for every new Tailscale version |

Other setup on the device: the usbnetwork hack (`/mnt/us/usbnet`) runs SSH over
Wi-Fi only (`K3_WIFI="true"`, `K3_WIFI_SSHD_ONLY="true"` in `usbnet/etc/config`),
`tailscaled` lives in `/usr/local/bin` (system partition, survives USB drive mode),
and `ferrydash` uses `/var/local/ferrydash` (with its own copy of `xh`).
