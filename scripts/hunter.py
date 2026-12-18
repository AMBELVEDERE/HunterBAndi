#!/usr/bin/env python3
"""Hunter bandi: verifica giornaliera dei bandi con Gemini + Google Search.

1. Legge docs/bandi.json
2. Chiede a Gemini (con Google Search grounding) di verificare i bandi esistenti e cercarne di nuovi
3. Valida la risposta, aggiorna docs/bandi.json e rigenera docs/index.html
4. Invia un'email riepilogativa (novità, modifiche, chiusure, scadenze vicine)

Variabili d'ambiente:
  GEMINI_API_KEY   (obbligatoria, tranne con --mock-response)
  GEMINI_MODEL     (facoltativa, default: gemini-flash-latest)
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO (per l'email; EMAIL_TO accetta più indirizzi separati da virgola)
  SITE_URL         (facoltativa, link al report; default derivato da GITHUB_REPOSITORY)
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import DATA_FILE, render_report  # noqa: E402

TZ = ZoneInfo("Europe/Rome")
REQUIRED = ["id", "titolo", "ente", "categoria", "scadenza", "scadenza_testo",
            "importo", "forma", "requisiti", "affinita", "motivazione", "url"]
CATEGORIE = {"UE", "Nazionale", "Veneto"}
TRACKED = {"scadenza": "Scadenza", "scadenza_testo": "Scadenze", "importo": "Importo",
           "requisiti": "Requisiti", "affinita": "Affinità", "url": "URL"}

PROMPT = """Sei un analista esperto di finanza agevolata italiana ed europea. Oggi è {oggi}.

PROFILO IMPRESA: {profilo}

Sotto trovi il dataset attuale dei bandi monitorati (JSON). Il tuo compito:
1. Per OGNI elemento di "bandi" verifica con Google Search, privilegiando le fonti ufficiali (enti, ministeri,
   Invitalia, Regione Veneto, Camere di Commercio venete, portale Funding & Tenders UE), se è ancora aperto e se
   scadenza, importo, requisiti o URL sono cambiati. Aggiorna i campi. Se ci sono più scadenze o cut-off,
   "scadenza" è la PROSSIMA data futura (>= oggi).
2. Se un bando è chiuso, sospeso, esaurito o scaduto, toglilo da "bandi" e mettilo in "chiusi" (riportando il suo "id").
3. Cerca NUOVI bandi, premi, voucher o incentivi aperti oggi e pertinenti al profilo (Regione Veneto, Camere di
   Commercio venete, Invitalia, MIMIT, programmi UE, fondazioni) e aggiungili a "bandi" con un nuovo id in kebab-case.
4. Non inventare nulla: includi solo misure confermate da una fonte che hai effettivamente consultato, con l'URL
   ufficiale. Se non riesci a verificare un bando esistente, lascialo invariato in "bandi".

Formato di ogni elemento di "bandi":
  id (mantieni quello esistente), titolo, ente,
  categoria: una tra "UE", "Nazionale", "Veneto",
  scadenza: "AAAA-MM-GG" oppure null se a sportello / senza scadenza fissa,
  scadenza_testo: descrizione leggibile della o delle scadenze,
  importo, forma, requisiti: testo sintetico,
  affinita: intero 1-5 rispetto al profilo, motivazione: 1-2 frasi,
  url: pagina ufficiale.
Formato di ogni elemento di "chiusi": id (se era in "bandi"), titolo, ente, stato, data ("AAAA-MM-GG" o null), nota.

Rispondi SOLO con un oggetto JSON {{"bandi": [...], "chiusi": [...], "note": "sintesi in 1-3 frasi delle novità di oggi"}},
senza testo prima o dopo.

DATASET ATTUALE:
{dataset}
"""


def today() -> dt.date:
    return dt.datetime.now(TZ).date()


def ask_gemini(data: dict) -> str:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    dataset = json.dumps({"bandi": data["bandi"], "chiusi": data.get("chiusi", [])}, ensure_ascii=False, indent=1)
    prompt = PROMPT.format(oggi=today().isoformat(), profilo=data["profilo"], dataset=dataset)
    resp = client.models.generate_content(
        model=os.environ.get("GEMINI_MODEL") or "gemini-flash-latest",
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        ),
    )
    if not resp.text:
        raise RuntimeError(f"Risposta vuota da Gemini: {resp}")
    return resp.text


def extract_json(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(raw)


def parse_date(value):
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def clean_bando(b: dict) -> dict:
    missing = [k for k in REQUIRED if k not in b]
    if missing:
        raise ValueError(f"campi mancanti {missing}")
    if b["categoria"] not in CATEGORIE:
        raise ValueError(f"categoria non valida {b['categoria']!r}")
    if not str(b["url"]).startswith(("http://", "https://")):
        raise ValueError(f"url non valido {b['url']!r}")
    out = {k: (str(b[k]).strip() if b[k] is not None else None) for k in REQUIRED}
    out["id"] = re.sub(r"[^a-z0-9-]+", "-", out["id"].lower()).strip("-")
    out["scadenza"] = parse_date(b["scadenza"])
    out["affinita"] = max(1, min(5, int(b["affinita"])))
    return out


def merge(old: dict, answer: dict) -> tuple[dict, list[str]]:
    """Costruisce il nuovo dataset. Restituisce (dati, avvisi)."""
    warnings, bandi, seen = [], [], set()
    for raw in answer.get("bandi", []):
        try:
            b = clean_bando(raw)
        except (ValueError, TypeError) as e:
            warnings.append(f"Scartato '{raw.get('titolo', '?')}': {e}")
            continue
        if b["id"] in seen:
            continue
        seen.add(b["id"])
        bandi.append(b)

    chiusi_nuovi, closed_ids = [], set()
    for c in answer.get("chiusi", []):
        if not isinstance(c, dict) or not c.get("titolo"):
            continue
        if c.get("id"):
            closed_ids.add(c["id"])
        chiusi_nuovi.append({"titolo": str(c["titolo"]), "ente": str(c.get("ente", "")),
                             "stato": str(c.get("stato", "Chiuso")), "data": parse_date(c.get("data")),
                             "nota": str(c.get("nota", "") or "")})

    # Bandi spariti senza spiegazione: li manteniamo, segnalati come da verificare.
    for old_b in old["bandi"]:
        if old_b["id"] not in seen and old_b["id"] not in closed_ids:
            bandi.append({**old_b, "da_verificare": True})
            warnings.append(f"'{old_b['titolo']}' non restituito da Gemini: mantenuto come da verificare")

    # Scadenze passate non aggiornate: spostate tra i chiusi.
    oggi = today().isoformat()
    attivi = []
    for b in bandi:
        if b.get("scadenza") and b["scadenza"] < oggi:
            chiusi_nuovi.append({"titolo": b["titolo"], "ente": b["ente"], "stato": "Scaduto",
                                 "data": b["scadenza"], "nota": "Scadenza superata (rilevata automaticamente)"})
        else:
            attivi.append(b)

    # Unione dei chiusi senza duplicati (per titolo), i più recenti prima.
    chiusi, titoli = [], set()
    for c in chiusi_nuovi + old.get("chiusi", []):
        key = c["titolo"].strip().lower()
        if key not in titoli:
            titoli.add(key)
            chiusi.append(c)

    new = {**old, "aggiornato_il": oggi, "note": str(answer.get("note", "") or ""),
           "bandi": attivi, "chiusi": chiusi}
    return new, warnings


def diff(old: dict, new: dict) -> dict:
    o = {b["id"]: b for b in old["bandi"]}
    n = {b["id"]: b for b in new["bandi"]}
    modificati = []
    for i, b in n.items():
        if i in o:
            changes = {label: (o[i].get(k), b.get(k)) for k, label in TRACKED.items() if o[i].get(k) != b.get(k)}
            if changes:
                modificati.append((b, changes))
    return {
        "nuovi": [b for i, b in n.items() if i not in o],
        "chiusi": [b for i, b in o.items() if i not in n],
        "modificati": modificati,
    }


def site_url() -> str:
    if os.environ.get("SITE_URL"):
        return os.environ["SITE_URL"]
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return ""


def build_email(new: dict, d: dict, warnings: list[str]) -> tuple[str, str]:
    e = html.escape
    oggi = dt.date.fromisoformat(new["aggiornato_il"])

    def li_bando(b):
        scad = b.get("scadenza_testo") or "a sportello"
        return (f'<li><a href="{e(b["url"])}"><b>{e(b["titolo"])}</b></a> – {e(b["ente"])}<br>'
                f'<small>Affinità {b["affinita"]}/5 · {e(scad)} · {e(b["importo"])}</small></li>')

    parts = [f"<h2>Hunter bandi – {oggi.strftime('%d/%m/%Y')}</h2>"]
    if new.get("note"):
        parts.append(f"<p><i>{e(new['note'])}</i></p>")
    if d["nuovi"]:
        parts.append("<h3>🆕 Nuovi bandi</h3><ul>" + "".join(li_bando(b) for b in d["nuovi"]) + "</ul>")
    if d["modificati"]:
        items = []
        for b, ch in d["modificati"]:
            det = "; ".join(f"{e(k)}: {e(str(a))} → {e(str(z))}" for k, (a, z) in ch.items())
            items.append(f"<li><b>{e(b['titolo'])}</b><br><small>{det}</small></li>")
        parts.append("<h3>✏️ Modifiche</h3><ul>" + "".join(items) + "</ul>")
    if d["chiusi"]:
        parts.append("<h3>⛔ Chiusi o rimossi</h3><ul>"
                     + "".join(f"<li>{e(b['titolo'])} – {e(b['ente'])}</li>" for b in d["chiusi"]) + "</ul>")
    if not (d["nuovi"] or d["modificati"] or d["chiusi"]):
        parts.append("<p>Nessuna novità rispetto a ieri.</p>")

    prossimi = sorted((b for b in new["bandi"] if b.get("scadenza")
                       and 0 <= (dt.date.fromisoformat(b["scadenza"]) - oggi).days <= 30),
                      key=lambda b: b["scadenza"])
    if prossimi:
        rows = "".join(
            f'<li><b>{dt.date.fromisoformat(b["scadenza"]).strftime("%d/%m")}</b> '
            f'({(dt.date.fromisoformat(b["scadenza"]) - oggi).days} gg) – '
            f'<a href="{e(b["url"])}">{e(b["titolo"])}</a> · affinità {b["affinita"]}/5</li>' for b in prossimi)
        parts.append(f"<h3>⏰ Scadenze entro 30 giorni</h3><ul>{rows}</ul>")
    if warnings:
        parts.append("<h3>⚠️ Avvisi</h3><ul>" + "".join(f"<li><small>{e(w)}</small></li>" for w in warnings) + "</ul>")
    url = site_url()
    if url:
        parts.append(f'<p><a href="{e(url)}">Apri il report completo →</a></p>')

    n_news = len(d["nuovi"]) + len(d["modificati"]) + len(d["chiusi"])
    subject = f"Hunter bandi {oggi.strftime('%d/%m')}: " + (f"{n_news} novità" if n_news else "nessuna novità") \
              + (f", {len(prossimi)} in scadenza" if prossimi else "")
    body = '<div style="font-family:system-ui,sans-serif;max-width:680px">' + "".join(parts) + "</div>"
    return subject, body


def send_email(subject: str, body_html: str) -> None:
    host = os.environ.get("SMTP_HOST")
    to = [a.strip() for a in os.environ.get("EMAIL_TO", "").split(",") if a.strip()]
    if not host or not to:
        print("SMTP_HOST o EMAIL_TO non impostati: email non inviata.")
        return
    port = int(os.environ.get("SMTP_PORT") or 465)
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("EMAIL_FROM") or user
    msg["To"] = ", ".join(to)
    msg.set_content("Apri questa email in un client che supporta l'HTML.")
    msg.add_alternative(body_html, subtype="html")
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=60) as s:
            if user:
                s.login(user, password)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=60) as s:
            s.starttls()
            if user:
                s.login(user, password)
            s.send_message(msg)
    print(f"Email inviata a {len(to)} destinatari.")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--skip-if-done-today", action="store_true", help="esce se i dati sono già aggiornati oggi")
    p.add_argument("--mock-response", type=Path, help="usa questo file come risposta di Gemini (test)")
    p.add_argument("--dry-run", action="store_true", help="non scrive file e non invia email; stampa l'email")
    p.add_argument("--no-email", action="store_true", help="aggiorna i dati ma non invia l'email")
    args = p.parse_args()

    old = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if args.skip_if_done_today and old.get("aggiornato_il") == today().isoformat():
        print("Dati già aggiornati oggi: niente da fare.")
        return 0

    text = args.mock_response.read_text(encoding="utf-8") if args.mock_response else ask_gemini(old)
    try:
        answer = extract_json(text)
    except json.JSONDecodeError as e:
        print(f"Risposta di Gemini non è JSON valido: {e}\n---\n{text[:2000]}", file=sys.stderr)
        return 1

    new, warnings = merge(old, answer)
    if len(new["bandi"]) < max(1, len(old["bandi"]) // 2):
        print(f"Sospetto: bandi attivi scesi da {len(old['bandi'])} a {len(new['bandi'])}. Dati NON aggiornati.",
              file=sys.stderr)
        return 1
    for w in warnings:
        print("AVVISO:", w)

    d = diff(old, new)
    subject, body = build_email(new, d, warnings)
    print(f"{len(new['bandi'])} attivi · {len(d['nuovi'])} nuovi · {len(d['modificati'])} modificati · {len(d['chiusi'])} chiusi")

    if args.dry_run:
        print(f"\nOggetto: {subject}\n{body}")
        return 0
    DATA_FILE.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_report(new)
    if not args.no_email:
        send_email(subject, body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
