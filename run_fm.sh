#!/bin/bash
# Wrapper voor de FootyMetrics value-scanner (LaunchAgent com.betexperts.fmvalue).
cd "$(dirname "$0")" || exit 1
mkdir -p logs
set -a
[ -f .env ] && . ./.env
set +a
# Slot (31-10): handmatige wijzigingen in state/*.json (fm_slot.py) en deze run mogen niet tegelijk schrijven; anders
# overschrijft de run wat er tussendoor is aangepast (Alvarado, afrekeningen 30-10). Slot ouder dan 60 min = vergeten.
LOCK=state/fm.lock
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +60 2>/dev/null)" ]; then rm -rf "$LOCK"; mkdir "$LOCK" || exit 0
  else echo "===== $(date '+%Y-%m-%d %H:%M:%S') slot bezet, run overgeslagen =====" >> logs/fm_value.log; exit 0; fi
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT
echo "===== $(date '+%Y-%m-%d %H:%M:%S') =====" >> logs/fm_value.log
.venv/bin/python fm_value.py >> logs/fm_value.log 2>&1
# Team-parels (los script, na de spelers-scan: zelfde Chrome-profiel mag niet tegelijk open)
.venv/bin/python fm_team.py >> logs/fm_team.log 2>&1
# Perfecte picks: aparte melding als er een écht sterke pick bijkomt (aftrap tot morgen 06:00)
.venv/bin/python fm_perfect.py >> logs/fm_perfect.log 2>&1
# Bet builder-finder (Jasper 3-11): zoekt hooguit 1x per 4 uur, rekent af na de wedstrijd; sinds 24-11 gaan builders
# vanaf odd 1.50 als ROI-pick in fm_picks.json (vóór vip_portaal), de rest blijft privé proef
.venv/bin/python betbuilder.py >> logs/betbuilder.log 2>&1
# Passes (Jasper 24-11): eigen kansmodel Vbet-passes, kans ≥60% + value ≥8%; zoekt hooguit 1x per 4 uur, rekent af via
# API-Football; sinds 24-11 ook in de VIP-ROI à 0.5u (naar_roi, schrijft fm_picks.json binnen dit slot: FM_SLOT=1)
# GESTOPT 29-11 (Jasper: "passes proef mag je stoppen, die gaat slecht. 5 op 16")
# FM_SLOT=1 .venv/bin/python fm_passes.py >> logs/fm_passes.log 2>&1
# Verdubbelaar-proef (Jasper 27-11, 2 weken): beste combi ≥2.00 bij één bookmaker, privé naar Jasper; rekent zelf af.
# Zoekt hooguit 1x per 2 uur (09:00-22:00), een tweede pas als de eerste helemaal af is.
FM_SLOT=1 .venv/bin/python verdubbelaar.py auto >> logs/verdubbelaar.log 2>&1
# VIP-portaal (www.bet-experts.nl/vip/portaal): picks + uitslagen naar Cloudflare KV, alleen bij wijzigingen
.venv/bin/python vip_portaal.py >> logs/vip_portaal.log 2>&1
# VIP-banner in de artikelen bijwerken als ROI/hit rate veranderen (hooguit 1x per 3 uur, Jasper 30-10)
.venv/bin/python vip_cta.py >> logs/vip_cta.log 2>&1
