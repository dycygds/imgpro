#!/bin/bash
# Uptime monitor for imgpro.xyz
# This script checks the service health and logs results
# Designed to be run via cron every 5 minutes

URL="${1:-https://imgpro.xyz}"
LOG="/tmp/imgpro-uptime.log"

HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 10 "$URL" 2>/dev/null)

if [ "$HTTP_CODE" = "200" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] OK - $URL responded $HTTP_CODE" >> "$LOG"
    exit 0
else
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] DOWN - $URL responded $HTTP_CODE" >> "$LOG"
    # Try to recover: check PM2
    echo "  Checking PM2 processes..." >> "$LOG"
    pm2 list 2>/dev/null | head -10 >> "$LOG"
    exit 1
fi
