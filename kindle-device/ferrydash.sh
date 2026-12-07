#!/bin/sh
# ferrydash: always-awake dashboard loop for a Kindle 4 (firmware 4.1.x).
#
# Replaces kindle-dash's suspend-every-minute loop, which kept losing Wi-Fi
# after resume ("Couldn't connect to Wi-Fi" ~3000 times in its log).
# Here the Kindle never suspends: it stays on Wi-Fi (so SSH/Tailscale keep
# working) and is meant to live on a charger.
#
# Lives in /var/local/ferrydash (persistent ext3, survives USB drive mode).
# Started at boot by /etc/init.d/ferrydash. Create /mnt/us/ferrydash/DISABLE
# (e.g. over USB) to stop it starting at boot.

export PATH="$PATH:/usr/sbin:/sbin"
DIR=/var/local/ferrydash
# Rendered every minute by kindle-dash.timer on public-tools.exe.xyz.
URL="${FERRYDASH_URL:-https://public-tools.exe.xyz/kindledashboard/dashboard.png}"
# Older renderer on the home NAS, used if the primary is unreachable.
FALLBACK_URL="${FERRYDASH_FALLBACK_URL:-http://192.168.1.246/kindle_screensaver/dashboard.png}"
POLL_SECS=30          # how often to check for a new image
FULL_REFRESH_SECS=300 # full (flashing) e-ink refresh at most this often; clears ghosting
STALE_AFTER=6         # consecutive failed fetches (~3 min) before showing a warning
WIFI_KICK_AFTER=4     # consecutive failed fetches before toggling the Wi-Fi radio
LOG="$DIR/ferrydash.log"
CUR="$DIR/current.png"
NEW="$DIR/new.png"

log() {
    # Keep the log small: /var/local is a 31 MB partition.
    if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 200000 ]; then
        tail -n 500 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
    fi
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"
}

cleanup() {
    log "stopping; restarting Kindle UI"
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
    /etc/init.d/framework start >/dev/null 2>&1
    exit 0
}
trap cleanup TERM INT

is_png() {
    # A real PNG starts with \x89PNG; anything else is an error page.
    [ -s "$1" ] && [ "$(dd if="$1" bs=1 skip=1 count=3 2>/dev/null)" = "PNG" ]
}

fetch() {
    "$DIR/xh" --check-status -d -q -o "$NEW" get "$1" >/dev/null 2>&1 && is_png "$NEW"
}

log "starting, url=$URL fallback=$FALLBACK_URL"
/etc/init.d/framework stop >/dev/null 2>&1
lipc-set-prop com.lab126.powerd preventScreenSaver 1
eips -c >/dev/null 2>&1

fails=0
last_full=0   # time of the last full refresh (0 = never, so the first draw is full)
warned=0
while true; do
    if fetch "$URL" || { log "primary failed, trying fallback"; fetch "$FALLBACK_URL"; }; then
        if [ $fails -gt 0 ]; then log "fetch ok again after $fails failures"; fi
        fails=0
        if [ $warned -eq 1 ] || ! cmp -s "$NEW" "$CUR"; then
            mv "$NEW" "$CUR"
            now=$(date +%s)
            if [ $((now - last_full)) -ge $FULL_REFRESH_SECS ] || [ $warned -eq 1 ]; then
                eips -f -g "$CUR" >/dev/null 2>&1
                last_full=$now
                log "full refresh"
            else
                eips -g "$CUR" >/dev/null 2>&1
            fi
            warned=0
        fi
    else
        fails=$((fails + 1))
        rm -f "$NEW"
        log "fetch failed ($fails in a row)"
        if [ $fails -eq $WIFI_KICK_AFTER ]; then
            log "toggling Wi-Fi radio"
            lipc-set-prop com.lab126.cmd wirelessEnable 0
            sleep 3
            lipc-set-prop com.lab126.cmd wirelessEnable 1
        fi
        if [ $fails -ge $STALE_AFTER ] && [ $warned -eq 0 ]; then
            # Don't let old arrival times pass for current ones.
            eips 1 1 "  NO CONNECTION - times below are stale  " >/dev/null 2>&1
            warned=1
        fi
    fi
    sleep $POLL_SECS
done
