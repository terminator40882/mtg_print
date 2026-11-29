#!/bin/sh
set -e

mkdir -p /data

# CUPS-Loglevel (info reicht für Job-Status; "debug" für tiefe Fehlersuche).
# Muss VOR dem Start von cupsd gesetzt werden – cupsctl braucht einen laufenden cupsd.
sed -i "s/^LogLevel .*/LogLevel ${CUPS_LOG_LEVEL:-info}/" /etc/cups/cupsd.conf
grep -q "^MaxLogSize" /etc/cups/cupsd.conf || echo "MaxLogSize 2m" >> /etc/cups/cupsd.conf
if ! lpstat -r >/dev/null 2>&1; then
  cupsd
fi
i=0
until lpstat -r >/dev/null 2>&1 || [ $i -ge 40 ]; do
  i=$((i + 1))
  sleep 0.25
done

if [ -n "$PRINTER_URI" ]; then
  echo "Inkjet: $PRINTER_URI"
elif [ -n "$PRINTER_IP" ]; then
  echo "Inkjet: ipp://$PRINTER_IP:631/ipp/print"
else
  echo "WARNUNG: PRINTER_IP ist nicht gesetzt – PDF-Erzeugung funktioniert, normales Drucken nicht."
fi
if [ -n "$LASER_PRINTER_URI" ]; then
  echo "Laserdrucker: $LASER_PRINTER_URI"
elif [ -n "$LASER_PRINTER_IP" ]; then
  echo "Laserdrucker: ipp://$LASER_PRINTER_IP:631/ipp/print"
else
  echo "Hinweis: LASER_PRINTER_IP ist nicht gesetzt – Folieren (Laserdrucker) ist deaktiviert."
fi

exec uvicorn mtgprint.main:app --host 0.0.0.0 --port "${APP_INTERNAL_PORT:-8087}" --proxy-headers
