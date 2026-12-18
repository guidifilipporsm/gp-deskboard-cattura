#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Weekend di gara in corso? Stampa "sigla=<SIGLA>" (+ "minuti=" e, AGGIUNTA 06/12, "evento=<uuid>") (formato di $GITHUB_OUTPUT) se adesso e' dentro la
finestra di cattura di un GP, altrimenti "sigla=". Lo usa la GitHub Action di questo repository.

Vale anche per i test (29/10), della stagione corrente e di quella dopo. Finestra: dal giorno PRIMA della data di inizio (le 16:00 UTC, cioe' giovedi' sera in Italia) al lunedi'
alle 06:00 UTC: copre tutto il weekend in ogni fuso, Australia e Americhe comprese (gara americana finita la
domenica sera UTC, classifica e mondiale arrivano entro poche ore). CORRETTO (26/10): era fino al lunedi'
alle 18:00 UTC, si catturava mezza giornata a weekend finito. Due richieste all'API pubblica dei risultati (stagioni e calendario), niente altro.

AGGIUNTA (30/10, Filippo): stampa anche "minuti=<N>", la durata del blocco: mai oltre la fine della finestra
(al massimo 345). CORRETTO (30/10, Filippo): la finestra finisce 12 ORE DOPO L'INIZIO DELL'ULTIMA SESSIONE
(la gara), non piu' il lunedi' alle 06:00 UTC: una gara americana finisce la domenica sera UTC e con l'ora
fissa restava poco tempo dopo la gara. L'orario vero viene dal BROADCAST (gli orari dell'host results sono
sbagliati di un fuso, trappola 1 del firmware), chiesto solo per gli eventi vicini ad adesso; se il broadcast
non risponde, si torna all'ora fissa. Se l'evento dopo (un test il giorno dopo il GP) inizierebbe prima, la
sua finestra parte alla fine di quella del GP: prima il blocco del GP (fino a 5 h 45 min) gli rubava le
prime ore.
"""
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

MINUTI_MAX = 345   # durata massima di un blocco (timeout del job: 358 min)
MINUTI_MIN = 10    # sotto, niente blocco
RESULTS = "https://api.motogp.pulselive.com/motogp/v1"
BROADCAST = "https://api.pulselive.motogp.com/motogp/v1"
DOPO_GARA = timedelta(hours=12)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}


ATTESE_S = (30, 60)   # attese fra un tentativo e l'altro: larghe, mai retry stretti (WAF)


def chiedi(url, timeout=30):
    """AGGIUNTA (18/12): GET con 3 tentativi distanziati. La notte del 18/12 l'API ha risposto 401 a una richiesta
    sola (stagioni) e la corsa e' fallita; quella dopo era a posto. Se falliscono tutti e tre l'errore esce come prima
    (requests.RequestException): un guasto vero deve vedersi."""
    for attesa in ATTESE_S + (None,):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attesa is None:
                raise
            print(f"richiesta non riuscita ({e}): riprovo fra {attesa} s", file=sys.stderr)
            time.sleep(attesa)


def lista(x, chiave):
    return x if isinstance(x, list) else (x or {}).get(chiave, [])


def ultima_sessione(ev):
    """Inizio (UTC) dell'ultima sessione dell'evento dal broadcast, None se non si sa."""
    toad = ev.get("toad_api_uuid") or ev.get("id")
    try:
        r = chiedi(f"{BROADCAST}/events/{toad}")   # MODIFICATO (18/12): 3 tentativi
        inizi = [datetime.fromisoformat(b["date_start"]) for b in r.json().get("broadcasts") or []
                 if b.get("type") == "SESSION" and b.get("date_start")]
        return max(inizi).astimezone(timezone.utc) if inizi else None
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        print(f"broadcast di {ev.get('short_name')} non letto ({e}): fine finestra all'ora fissa", file=sys.stderr)
        return None


def eventi_broadcast(anno):
    """Eventi di una stagione dal broadcast (events?seasonYear=, ~0,5 MB: va bene da GitHub, MAI dal display,
    trappola 4), coi campi che servono qui. None se non risponde."""
    try:
        b = requests.get(f"{BROADCAST}/events", params={"seasonYear": anno}, headers=HEADERS, timeout=60)
        b.raise_for_status()
        return [{"short_name": x.get("shortname"), "date_start": x.get("date_start"), "date_end": x.get("date_end"),
                 "toad_api_uuid": x.get("id"), "test": x.get("kind") == "TEST"} for x in lista(b.json(), "events")]
    except (requests.RequestException, ValueError) as x:
        print(f"calendario {anno} non letto dal broadcast ({x})", file=sys.stderr)
        return None


def eventi_stagione(st, test_dal_broadcast=False):
    """AGGIUNTA (30/11): eventi di una stagione dall'host results; se non risponde, dal broadcast.
    AGGIUNTA (06/12, Shakedown): con test_dal_broadcast anche i TEST che il broadcast ha e i results no (il
    calendario results 2027 non ha lo Shakedown di Sepang). Stesso evento = stesso uuid sui due host."""
    try:
        e = requests.get(f"{RESULTS}/results/events", params={"seasonUuid": st["id"]}, headers=HEADERS, timeout=20)
        e.raise_for_status()
        evs = lista(e.json(), "events")
    except (requests.RequestException, ValueError) as x:
        print(f"calendario {st.get('year')} non letto dai results ({x}): provo il broadcast", file=sys.stderr)
        evs = None
    if evs is not None and not test_dal_broadcast:
        return evs
    bevs = eventi_broadcast(st.get("year"))
    if evs is None:
        if bevs is None:
            print(f"::error::calendario {st.get('year')} non letto nemmeno dal broadcast: stagione saltata",
                  file=sys.stderr)
        return bevs or []
    noti = {uuid_di(x) for x in evs}
    solo_bc = [x for x in (bevs or []) if x["test"] and x["toad_api_uuid"] not in noti]
    for x in solo_bc:
        print(f"test {x['short_name']} solo nel broadcast ({str(x['date_start'])[:10]}): aggiunto", file=sys.stderr)
    return evs + solo_bc


def uuid_di(ev):
    """AGGIUNTA (06/12): l'identita' dell'evento e' l'uuid (uguale sui due host), NON la sigla. Misurato sul
    Valencia Test 2026: la stessa sigla e' cambiata VC1 -> VC2 -> VC1 nel giro di un giorno, su ENTRAMBI gli host,
    e la cattura si era divisa in due cartelle."""
    return ev.get("toad_api_uuid") or ev.get("id")


def main():
    adesso = datetime.now(timezone.utc)
    s = chiedi(f"{RESULTS}/results/seasons")   # MODIFICATO (18/12): 3 tentativi
    stagioni = lista(s.json(), "seasons")
    cur = next((x for x in stagioni if x.get("current")), None) or max(stagioni, key=lambda x: x.get("year", 0))
    # CORRETTO (29/10, pausa invernale): anche i TEST, e anche la stagione DOPO la corrente: il test dopo
    # Valencia sta nella stagione dell'anno dopo (VC1 del 18/11/2025 era nella 2026). Prima i test si
    # saltavano e si guardava solo la stagione corrente: il test di dicembre 2026 non sarebbe stato catturato.
    # Una richiesta in piu' solo quando la stagione dopo esiste gia'.
    # CORRETTO (30/11, cambio d'anno): la notte dopo Valencia l'API ha messo "current" sulla 2027, il cui
    # calendario risponde 500 (pagina HTML): quando.py si fermava e il test VC1 del 1/12 non sarebbe stato
    # catturato. Ora: stagioni dell'anno PRIMA, corrente e DOPO (la "current" non e' piu' quella del GP appena
    # finito); una stagione che non risponde si legge dal broadcast, e se manca anche quello si salta (a log).
    anno = cur.get("year", 0)
    eventi = []
    for st in [x for x in stagioni if anno - 1 <= x.get("year", 0) <= anno + 1]:
        # CORRETTO (06/12): test solo nel broadcast (Shakedown) per la corrente e la dopo; l'anno prima e' finito
        eventi += eventi_stagione(st, test_dal_broadcast=st.get("year", 0) >= anno)
    if not eventi:
        sys.exit("nessun calendario leggibile (results e broadcast): niente cattura")
    finestre = []
    for ev in eventi:
        try:
            inizio = datetime.fromisoformat(str(ev["date_start"])[:10]).replace(tzinfo=timezone.utc)
            fine = datetime.fromisoformat(str(ev["date_end"])[:10]).replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            continue
        da = inizio - timedelta(days=1) + timedelta(hours=16)
        a = fine + timedelta(days=1) + timedelta(hours=6)   # ora fissa: solo se il broadcast non risponde
        # Broadcast solo per gli eventi vicini ad adesso (una richiesta da ~42 KB ciascuno, di solito uno)
        if da - timedelta(days=1) <= adesso <= a + timedelta(days=1):
            ultima = ultima_sessione(ev)
            if ultima:
                a = ultima + DOPO_GARA
        finestre.append([da, a, ev.get("short_name"), uuid_di(ev)])   # MODIFICATO (06/12): + uuid
    # CORRETTO (30/10): finestre che si sovrappongono (test il giorno dopo il GP): vince il GP fino alla sua
    # fine, la finestra del test parte da li'. Prima la finestra del GP veniva tagliata.
    finestre.sort(key=lambda f: f[0])
    for prima, dopo in zip(finestre, finestre[1:]):
        if dopo[0] < prima[1]:
            dopo[0] = prima[1]
    for da, a, sigla, uuid in finestre:
        if da <= adesso < a:
            minuti = min(MINUTI_MAX, int((a - adesso).total_seconds() // 60))
            if minuti < MINUTI_MIN:
                break   # finestra quasi finita: il blocco non servirebbe a niente
            print(f"sigla={sigla}")
            print(f"minuti={minuti}")
            print(f"evento={uuid or ''}")   # AGGIUNTA (06/12): la cattura riconosce l'evento dall'uuid
            print(f"weekend {sigla}: cattura da {da:%d/%m %H:%M} a {a:%d/%m %H:%M} UTC, blocco di {minuti} min",
                  file=sys.stderr)
            return
    print("sigla=")
    print("nessun weekend di gara adesso: niente cattura", file=sys.stderr)

if __name__ == "__main__":
    main()
