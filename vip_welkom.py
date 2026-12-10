# -*- coding: utf-8 -*-
"""Welkomstbericht vanaf Jaspers eigen Telegram-account naar nieuwe VIP-abonnees.

  .venv/bin/python vip_welkom.py            # versturen (LaunchAgent, elke 10 min)
  .venv/bin/python vip_welkom.py --dry      # alleen tonen

Kijkt in Stripe naar abonnementen van de laatste 3 dagen. Staat er een geldige Telegram-gebruikersnaam
in het checkoutveld, dan krijgt die persoon één keer een persoonlijk bericht met de aanvraaglinks.
Veilig tegen spamblokkades: alleen nieuwe betalers, max. 5 per run, 30-60 s pauze, stopt bij PeerFlood.
Log: state/vip/welkom_log.json (ook handmatig verstuurde berichten staan daar als 'handmatig')."""
import asyncio, datetime as dt, json, os, random, re, sys, time
import requests
from telethon import TelegramClient, errors

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "state", "vip", "welkom_log.json")
PLAN = {
    "plink_1NkN04EbH2EIpuOZR99NdbAi": "maandabonnement",
    "plink_1NkNKeEbH2EIpuOZKbF6C14E": "abonnement van 3 maanden",
    "plink_1NkNPgEbH2EIpuOZZw12KYaQ": "jaarabonnement",
}
LINKS = {"Prebet VIP": "https://t.me/+CTu6YgGT3k9mNTc0", "Livebet": "https://t.me/+AkQ-BPaJOvFmMTZk",
         "Praat": "https://t.me/betexpertspraat",
         "Portaal": "https://t.me/Betexpertsagentbot/portaal"}   # VIP-portaal (Mini App)   # openbare praatgroep (optioneel)
# Persoonlijk welkom (27-10-2026). Sluit aan op de welkomstpagina (/vip/welkom) en het korte botbericht bij toelating
# (Worker stripe-vip-melding): hier staat het hele verhaal, de bot bevestigt alleen. HTML-opmaak (Telethon parse_mode).
TEKST = ("Hoi{naam}! 👋\n\n"
         "Welkom bij <b>Bet Experts VIP</b> en bedankt voor je {plan}! 🎉 In vier stappen ben je helemaal klaar:\n\n"
         "<b>1. Kom binnen in beide kanalen</b>\n"
         "🆕 Prebet VIP: {prebet}\n"
         "⚡ Livebet: {livebet}\n"
         "Tik op een link en kies <i>Verzoek om lid te worden</i>. Onze bot herkent je abonnement en laat je direct toe.\n\n"
         "<b>2. Open je VIP-portaal</b>\n"
         "📊 {portaal}\n"
         "Al je picks overzichtelijk per dag (vandaag, morgen, overmorgen), met de odd waarop we ze vastzetten én de odd van nu. "
         "Je vindt er ook onze topkeuzes ⭐, de lage odds voor combi's, een combi-builder en alle resultaten met ROI en hit rate. "
         "Het portaal opent zodra je in het Prebet VIP-kanaal zit, en staat ook altijd onder de menuknop in de chat met @Betexpertsagentbot.\n\n"
         "<b>3. Dit krijg je</b>\n"
         "🎯 Elke dag de VIP-lijst: beste tips, meeste value, sterke trends en lage odds (1.30–1.45)\n"
         "🔔 Staat er een nieuwe pick in het portaal, dan krijg je een seintje in het VIP-kanaal\n"
         "⚡ In Livebet: tips tijdens de wedstrijden\n\n"
         "<b>4. Zo haal je er het meeste uit</b>\n"
         "🔔 Zet je meldingen aan voor beide kanalen: live-tips zijn vaak maar kort speelbaar\n"
         "💶 Speel met een vaste inzet per tip en jaag verlies nooit na\n\n"
         "💬 <b>Optioneel:</b> praat mee met onze community in de praatgroep: {praat}\n\n"
         "Vragen of lukt er iets niet? Stuur me hier gewoon een berichtje. Je abonnement beheren of opzeggen kan via de link in je bevestigingsmail van Stripe.\n\n"
         "Veel succes! 💪\nJasper\n\n"
         "<i>Wat kost gokken jou? Stop op tijd. 18+</i>")


def env():
    for line in open(os.path.join(HERE, ".env"), encoding="utf-8"):
        if "=" in line and not line.startswith("#"):
            k, v = line.strip().split("=", 1)
            os.environ.setdefault(k, v)


def handle(raw):
    h = re.sub(r"^https?://(t|telegram)\.me/", "", (raw or "").strip(), flags=re.I).lstrip("@")
    return h if re.fullmatch(r"[A-Za-z0-9_]{5,32}", h) else None


def nieuwe_abonnees():
    S = requests.Session(); S.auth = (os.environ["STRIPE_RESTRICTED_KEY"], "")
    since = int((dt.datetime.now() - dt.timedelta(days=3)).timestamp())
    subs = S.get("https://api.stripe.com/v1/subscriptions", params={"limit": 50, "status": "all", "created[gte]": since},
                 timeout=30).json().get("data", [])
    out = []
    for s in subs:
        if s["status"] not in ("active", "trialing"):
            continue
        cs = S.get("https://api.stripe.com/v1/checkout/sessions", params={"subscription": s["id"], "limit": 1}, timeout=30).json()["data"]
        if not cs:
            continue
        raw = next((f["text"]["value"] for f in cs[0].get("custom_fields", []) if f["key"] == "gebruikersnaamtelegram"), None)
        out.append({"sub": s["id"], "raw": raw, "handle": handle(raw), "plan": PLAN.get(cs[0].get("payment_link"), "abonnement"),
                    "naam": (cs[0].get("customer_details") or {}).get("name") or ""})
    return out


def kv_tg_ids(sub_id):
    """Telegram-ID's die de bot (Worker stripe-vip-melding) aan dit abonnement koppelde, o.a. via naam-matching."""
    try:
        h = {"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]}
        acc = requests.get("https://api.cloudflare.com/client/v4/accounts", headers=h, timeout=30).json()["result"][0]["id"]
        r = requests.get(f"https://api.cloudflare.com/client/v4/accounts/{acc}/storage/kv/namespaces/"
                         f"e60e4b46dfee41c984a67d2bdedfc66c/values/sub:{sub_id}", headers=h, timeout=30)
        return (r.json().get("tg_ids") or []) if r.status_code == 200 else []
    except Exception:
        return []


async def vind_via_id(c, uid):
    """Iemand zonder gebruikersnaam: entity via de VIP-kanalen opzoeken (Jasper is daar beheerder)."""
    try:
        return await c.get_entity(uid)
    except Exception:
        pass
    for kanaal in (-1003300794018, -1003613655782):
        try:
            async for p in c.iter_participants(kanaal):
                if p.id == uid:
                    return p
        except Exception:
            continue
    return None


async def main(dry):
    env()
    log = json.load(open(LOG, encoding="utf-8")) if os.path.exists(LOG) else {}
    todo = [a for a in nieuwe_abonnees() if a["sub"] not in log]
    if not todo:
        return
    c = TelegramClient(os.path.join(HERE, "state", "telegram", "jasper"), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await c.connect()
    if not await c.is_user_authorized():
        print("niet ingelogd"); return
    for n, a in enumerate(todo[:5]):
        u = None
        if a["handle"]:
            try:
                u = await c.get_entity(a["handle"])
            except Exception as e:
                print(f"niet gevonden: @{a['handle']} ({type(e).__name__})")
        if u is None:
            # Geen (bruikbare) gebruikersnaam: wacht tot de bot dit abonnement aan een Telegram-account koppelt
            # (gebruikersnaam of naam-matching bij het toegangsverzoek) en stuur dan via het Telegram-ID.
            ids = kv_tg_ids(a["sub"])
            u = await vind_via_id(c, ids[0]) if ids else None
            if u is None:
                print(f"nog niet gekoppeld, volgende run opnieuw: {a['raw']!r}"); continue
        voornaam = (getattr(u, "first_name", None) or (a["naam"].split() or [""])[0]).strip()
        if not re.fullmatch(r"[^\W\d_][\w'-]{1,20}", voornaam):    # emoji/rare tekens -> zonder naam
            voornaam = ""
        tekst = TEKST.format(naam=f" {voornaam}" if voornaam else "", plan=a["plan"], prebet=LINKS["Prebet VIP"], livebet=LINKS["Livebet"], praat=LINKS["Praat"], portaal=LINKS["Portaal"])
        if dry:
            print(f"--- naar @{a['handle']}\n{tekst}\n"); continue
        try:
            await c.send_message(u, tekst, link_preview=False, parse_mode="html")
            log[a["sub"]] = {"status": "verstuurd", "handle": a["handle"], "tg_id": u.id, "tijd": time.strftime("%Y-%m-%d %H:%M")}
            print(f"verstuurd: @{a['handle']}")
        except errors.FloodWaitError as e:
            print(f"FloodWait {e.seconds}s, volgende run verder"); break
        except errors.PeerFloodError:
            print("STOP: spamlimiet (PeerFlood)"); break
        except Exception as e:
            log[a["sub"]] = {"status": f"fout: {str(e)[:80]}", "tijd": time.strftime("%Y-%m-%d %H:%M")}
        json.dump(log, open(LOG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if n < len(todo) - 1:
            await asyncio.sleep(random.uniform(30, 60))
    json.dump(log, open(LOG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    await c.disconnect()

if __name__ == "__main__":
    asyncio.run(main("--dry" in sys.argv))
