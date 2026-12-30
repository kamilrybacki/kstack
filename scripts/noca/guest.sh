#!/bin/bash
set -euo pipefail

controller=/opt/noca-pilot/computer_controller
install -d -o ubuntu -g ubuntu -m 0700 /run/noca-pilot
runuser -u ubuntu -- bash -c '
    set -eu
    cd /run/noca-pilot
    umask 077
    openssl rand -hex 32 > token
    openssl req -x509 -nodes -days 1 -newkey rsa:2048 -keyout server.key -out server.crt -subj /CN=localhost -addext subjectAltName=DNS:localhost,IP:127.0.0.1 >/dev/null 2>&1
'
install -o ubuntu -g ubuntu -m 0600 /dev/null /run/noca-pilot/Xauthority
export XAUTHORITY=/run/noca-pilot/Xauthority
export DISPLAY=:1
runuser -u ubuntu -- xauth -f "$XAUTHORITY" add :1 MIT-MAGIC-COOKIE-1 "$(mcookie)"
Xorg :1 -noreset -nolisten tcp -auth "$XAUTHORITY" -config /etc/X11/noca-pilot.conf >/run/noca-pilot/xorg.log 2>&1 &
xorg_pid=$!
trap 'kill "$xorg_pid" 2>/dev/null || true' EXIT
for attempt in $(seq 1 30); do
    if runuser -u ubuntu -- env DISPLAY="$DISPLAY" XAUTHORITY="$XAUTHORITY" xdpyinfo >/dev/null 2>&1; then break; fi
    sleep 0.3
done
runuser -u ubuntu -- env DISPLAY="$DISPLAY" XAUTHORITY="$XAUTHORITY" dbus-run-session -- bash -c '
    set -eu
    cd /run/noca-pilot
    export COMPUTER_INTERACTION_HOST=127.0.0.1
    export NOCA_SERVICE_AUTH_TOKEN_FILE="$PWD/token"
    export NOCA_SERVICE_TLS_CERT_FILE="$PWD/server.crt"
    export NOCA_SERVICE_TLS_KEY_FILE="$PWD/server.key"
    openbox > openbox.log 2>&1 &
    for attempt in $(seq 1 30); do
        if xprop -root _NET_SUPPORTING_WM_CHECK | grep -q "window id #"; then break; fi
        if [[ "$attempt" -eq 30 ]]; then
            echo "Openbox did not register with Xorg" >&2
            exit 1
        fi
        sleep 0.1
    done
    if [[ -x /usr/local/bin/noca-visual-app ]]; then
        /bin/bash /usr/local/bin/noca-visual-app &
    else
        xterm -title "NOCA visual verification" -geometry 61x12+70+100 -fa "DejaVu Sans Mono" -fs 18 -e bash -c "printf \"\\n   NOCA visual verification\\n   Application ready\\n\"; sleep 180" &
    fi
    for attempt in $(seq 1 50); do
        if xprop -root _NET_CLIENT_LIST | grep -q "window id #"; then break; fi
        if [[ "$attempt" -eq 50 ]]; then
            echo "The application did not open a window" >&2
            exit 1
        fi
        sleep 0.3
    done
    "$1" > controller.log 2>&1 &
    sleep 1
    python3 /usr/local/lib/noca-pilot-capture.py
' bash "$controller" || {
    for log in /run/noca-pilot/{controller,openbox,xorg}.log; do
        if [[ -f "$log" ]]; then tail -n 12 "$log" >&2; fi
    done
    exit 1
}
cat /run/noca-pilot/screenshot.png > /dev/virtio-ports/org.kstack.noca.capture
