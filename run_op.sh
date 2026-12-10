#!/bin/bash
# Wrapper voor de Oranje Palace Super Odd-LaunchAgent.
cd "$(dirname "$0")" || exit 1
mkdir -p logs
set -a
[ -f .env ] && . ./.env
set +a
echo "===== $(date '+%Y-%m-%d %H:%M:%S') =====" >> logs/oranjepalace.log
# Live verversen (--publish) + Telegram-teaser bij een nieuwe boost (--post).
# Partnership + affiliatelink live sinds 24-09-2026.
.venv/bin/python op_superodd.py --publish --post >> logs/oranjepalace.log 2>&1

# 711 Super Boost (Kambi, 28-10-2026) — zelfde ritme; Telegram alleen bij een nieuwe boost.
echo "===== $(date '+%Y-%m-%d %H:%M:%S') =====" >> logs/711superboost.log
.venv/bin/python s7_superodd.py --publish --post >> logs/711superboost.log 2>&1

# Starcasino Gouden Boost (publiek Altenar-feed, geen browser nodig) — zelfde ritme als de Lucky's Boost.
echo "===== $(date '+%Y-%m-%d %H:%M:%S') =====" >> logs/starcasino_goudenboost.log
# 20-10-2026 (gebruiker): Telegram-posts van de Gouden Boost UIT (postte steeds dezelfde boost). Alleen de site bijwerken.
.venv/bin/python sc_goudenboost.py --publish >> logs/starcasino_goudenboost.log 2>&1

# Bet365-streamschema (4-11-2026): nieuw 'Live streaming schedule*.xlsx' in ~/Downloads (of live-kijken-agent/data/bet365_streams/)
# -> data/bet365_streams.json in de live-kijken-repo + push, zodat de live-kijken-agent (GitHub Actions) hem gebruikt.
LK="$(cd .. && pwd)/live-kijken-agent"
NIEUW=$(ls -t "$HOME"/Downloads/Live\ streaming\ schedule*.xlsx "$LK"/data/bet365_streams/*.xlsx 2>/dev/null | head -1)
if [ -n "$NIEUW" ] && [ "$NIEUW" -nt "$LK/data/bet365_streams.json" ]; then
  echo "===== $(date '+%Y-%m-%d %H:%M:%S') =====" >> logs/bet365_streams.log
  .venv/bin/python "$LK/bet365_streams.py" "$NIEUW" --push >> logs/bet365_streams.log 2>&1 || true
  touch "$LK/data/bet365_streams.json"
fi

# TOTO December Mania (25-11-2026): dagelijkse gratis spin uit toto.nl/acties -> /promoties/toto-december-mania.
# Campagnenaam + slot komen uit de alt-tekst van de actieafbeelding; werkt vanzelf door als "Warm Up" op 1 december
# overgaat in "December Mania". Telegram staat uit (voeg --post toe voor het casinokanaal).
echo "===== $(date '+%Y-%m-%d %H:%M:%S') =====" >> logs/toto_december_mania.log
.venv/bin/python tm_december_mania.py --publish >> logs/toto_december_mania.log 2>&1
