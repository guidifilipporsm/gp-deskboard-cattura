#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AGGIUNTA (15/12/2026, Filippo: nel 2027 e' in trasferta a ogni GP e non vede il display): fa partire il BANCO REPLAY
(workflow "Banco replay" del repository privato motogp-display) sull'evento appena catturato, alle 7 di mattina ORA
DEL CIRCUITO del giorno dopo l'ultima sessione (GP: il lunedi'; test: il giorno dopo l'ultimo giorno). A quell'ora la
cattura e' chiusa da ~5 ore (finisce 12 ore dopo l'inizio della gara, quando.py).

Gira ogni ora (workflow banco.yml di questo repository: pubblico, minuti gratis). Dalle 7 locali, se il banco
automatico di quell'evento non e' ancora partito, lo fa partire (le partenze pianificate di GitHub a volte saltano o
ritardano: 48 ore di margine). Il fuso e' quello degli orari del BROADCAST (offset vero, trappola 1 del firmware).

Richieste: calendario (come quando.py) e un broadcast per evento finito da meno di 4 giorni; API di GitHub per la
cartella della cattura (catture_uuid.json) e per le corse del banco. Token: CATTURA_TOKEN (lettura del repository
delle catture + "Actions: Read and write" su motogp-display).
"""
import base64
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import requests

import quando

GITHUB = "https://api.github.com"
PROPRIETARIO = "guidifilipporsm"
REPO_BANCO = f"{PROPRIETARIO}/motogp-display"
REPO_CATTURE = f"{PROPRIETARIO}/motogp-ricognizione-api"
WORKFLOW = "banco-replay.yml"
ORA_LOCALE = 7                    # le 7 di mattina, ora del circuito
# CORRETTO (18/12): era 8 ore. Misurato 16-18/12: con "ogni ora" GitHub parte ogni 4-11 ore, il banco poteva saltare.
# Nessun doppione: gia_partito() guarda le corse gia' fatte.
MARGINE = timedelta(hours=48)


def gh(metodo, percorso, **kw):
    token = os.environ.get("CATTURA_TOKEN", "")
    if not token:
        sys.exit("::error::manca il secret CATTURA_TOKEN")
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    return requests.request(metodo, f"{GITHUB}{percorso}", headers=h, timeout=30, **kw)


def fine_locale(ev):
    """Inizio dell'ultima sessione col fuso del circuito (offset del broadcast), None se non si sa."""
    toad = ev.get("toad_api_uuid") or ev.get("id")
    try:
        r = quando.chiedi(f"{quando.BROADCAST}/events/{toad}")   # MODIFICATO (18/12): 3 tentativi
        inizi = [datetime.fromisoformat(b["date_start"]) for b in r.json().get("broadcasts") or []
                 if b.get("type") == "SESSION" and b.get("date_start")]
        inizi = [x for x in inizi if x.tzinfo is not None]
        return max(inizi) if inizi else None
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        print(f"::warning::broadcast di {ev.get('short_name')} non letto ({e})")
        return None


def cartella_di(ev):
    """Sigla della cartella della cattura (dati/cattura_<SIGLA>): catture_uuid.json (la sigla dell'API puo' cambiare,
    Valencia Test VC1 -> VC2 -> VC1), altrimenti la sigla dell'evento."""
    r = gh("GET", f"/repos/{REPO_CATTURE}/contents/dati/catture_uuid.json")
    mappa = {}
    if r.status_code == 200:
        try:
            mappa = json.loads(base64.b64decode(r.json()["content"]))
        except (ValueError, KeyError):
            print("::warning::catture_uuid.json illeggibile: uso la sigla dell'evento")
    else:
        print(f"::warning::catture_uuid.json non letto (HTTP {r.status_code}): uso la sigla dell'evento")
    return mappa.get(quando.uuid_di(ev)) or ev.get("short_name")


def gia_partito(sigla, dal):
    """True se il banco automatico di questa sigla e' gia' partito dopo 'dal' (titolo della corsa, vedi run-name)."""
    r = gh("GET", f"/repos/{REPO_BANCO}/actions/workflows/{WORKFLOW}/runs",
           params={"event": "workflow_dispatch", "created": f">={dal:%Y-%m-%dT%H:%M:%SZ}", "per_page": 50})
    if r.status_code != 200:
        sys.exit(f"::error::corse del banco non lette (HTTP {r.status_code}): token senza 'Actions: Read' su motogp-display?")
    return any(x.get("display_title") == f"Banco automatico {sigla}" for x in r.json().get("workflow_runs", []))


def avvia(sigla):
    r = gh("POST", f"/repos/{REPO_BANCO}/actions/workflows/{WORKFLOW}/dispatches",
           json={"ref": "main", "inputs": {"sigle": sigla, "automatico": "1"}})
    if r.status_code not in (200, 204):
        sys.exit(f"::error::banco di {sigla} non avviato (HTTP {r.status_code}: {r.text[:200]}). "
                 "Il token CATTURA_TOKEN ha 'Actions: Read and write' su motogp-display?")
    print(f"{sigla}: banco automatico AVVIATO")


def main():
    # AGGIUNTA (16/12): Run workflow con una sigla = parte SUBITO, senza guardare l'ora. Prova tutta la strada vera:
    # lettura delle catture, lettura delle corse e avvio, col token del secret.
    sigla = os.environ.get("SIGLA", "").strip().upper()
    if sigla:
        r = gh("GET", f"/repos/{REPO_CATTURE}/contents/dati/cattura_{sigla}/richieste.csv")
        if r.status_code != 200:
            sys.exit(f"::error::cattura_{sigla} non trovata nel repository delle catture (HTTP {r.status_code})")
        gia_partito(sigla, datetime.now(timezone.utc))   # solo per provare la lettura: si ferma se il token non basta
        avvia(sigla)
        return
    # Prova: python banco_quando.py --prova 2026-11-30T06:30Z  (ora finta, niente GitHub ne' avvii)
    prova = sys.argv[1:2] == ["--prova"]
    adesso = datetime.fromisoformat(sys.argv[2].replace("Z", "+00:00")) if prova else datetime.now(timezone.utc)
    s = quando.chiedi(f"{quando.RESULTS}/results/seasons")   # MODIFICATO (18/12): 3 tentativi
    stagioni = quando.lista(s.json(), "seasons")
    cur = next((x for x in stagioni if x.get("current")), None) or max(stagioni, key=lambda x: x.get("year", 0))
    anno = cur.get("year", 0)
    eventi = []
    for st in [x for x in stagioni if anno - 1 <= x.get("year", 0) <= anno + 1]:
        eventi += quando.eventi_stagione(st, test_dal_broadcast=st.get("year", 0) >= anno)
    visti = set()
    for ev in eventi:
        u = quando.uuid_di(ev)
        if u in visti:
            continue
        visti.add(u)
        try:
            fine = datetime.fromisoformat(str(ev["date_end"])[:10]).replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            continue
        if not (adesso - timedelta(days=4) <= fine <= adesso + timedelta(days=1)):
            continue
        ultima = fine_locale(ev)
        if not ultima:
            continue
        giorno = ultima.date() + timedelta(days=1)
        bersaglio = datetime(giorno.year, giorno.month, giorno.day, ORA_LOCALE, tzinfo=ultima.tzinfo)
        print(f"{ev.get('short_name')}: ultima sessione {ultima:%d/%m %H:%M %z}, banco alle {bersaglio:%d/%m %H:%M %z} "
              f"({bersaglio.astimezone(timezone.utc):%d/%m %H:%M} UTC)")
        if not (bersaglio <= adesso < bersaglio + MARGINE):
            continue
        if prova:
            print(f"PROVA: adesso partirebbe il banco di {ev.get('short_name')}")
            continue
        sigla = cartella_di(ev)
        if gia_partito(sigla, bersaglio.astimezone(timezone.utc) - timedelta(hours=1)):
            print(f"{sigla}: banco automatico gia' partito")
            continue
        avvia(sigla)


if __name__ == "__main__":
    main()
