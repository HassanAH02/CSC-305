#!/usr/bin/env bash
# Starts the desktop app on the codespace's virtual display (:1) in the
# background. Open the "Desktop (app)" port (6080) to see it in the browser.
# The app is restarted automatically if its window is closed.
cd "$(dirname "$0")/.."
LOG=/tmp/suro-app.log

if pgrep -f "suro-app-loop" >/dev/null 2>&1; then
    echo "App launcher already running (log: $LOG)."
    exit 0
fi

nohup setsid bash -c '
    exec -a suro-app-loop bash -c "
        export DISPLAY=:1
        # Wait up to 60 s for the virtual desktop to come up.
        for i in \$(seq 1 60); do
            [ -S /tmp/.X11-unix/X1 ] && break
            sleep 1
        done
        while true; do
            echo \"[\$(date)] starting python -m app\"
            python -m app
            echo \"[\$(date)] app exited with \$?, restarting in 3 s\"
            sleep 3
        done
    "
' >>"$LOG" 2>&1 < /dev/null &

# The web version on port 8000 (shares the same database as the desktop app).
if ! pgrep -f "app --web" >/dev/null 2>&1; then
    nohup python -m app --web --host 0.0.0.0 --port 8000 >>/tmp/suro-web.log 2>&1 < /dev/null &
fi

echo "Started the app on the browser desktop. Open the 'Desktop (app)' port (6080). Log: $LOG"
echo "The web version is on the 'Web app' port (8000). Log: /tmp/suro-web.log"
