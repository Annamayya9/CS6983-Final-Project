#!/bin/sh
set -eu
mode=${1:-simulated}
case "$mode" in simulated|human) ;; *) echo 'Expected human or simulated'; exit 2;; esac
shift || true
socat TCP-LISTEN:11434,bind=127.0.0.1,reuseaddr,fork TCP:ollama:11434 &
if [ "$mode" = human ]; then
 export DISPLAY=:99
 Xvfb :99 -screen 0 1440x900x24 &
 for i in $(seq 1 50); do [ -S /tmp/.X11-unix/X99 ] && break; sleep .1; done
 x11vnc -display :99 -localhost -forever -shared -nopw -rfbport 5900 >/tmp/vnc.log 2>&1 &
 websockify --web=/usr/share/novnc 6080 localhost:5900 >/tmp/viewer.log 2>&1 &
fi
exec python -u run_resume_study.py --condition baseline --phase pilot --mode "$mode" --output-root /evidence "$@"
