# Hunter bandi

Ogni mattina alle 8:00 (ora italiana) uno script:

1. verifica con **Gemini + Google Search** i bandi monitorati per una startup innovativa Srl a guida femminile in Veneto (AI e Blockchain) e ne cerca di nuovi;
2. aggiorna `docs/bandi.json` e rigenera il report `docs/index.html`, pubblicato su **GitHub Pages**;
3. invia un'**email** con novità, modifiche, chiusure e scadenze entro 30 giorni.

## Struttura

| File | A cosa serve |
|---|---|
| `docs/bandi.json` | Dati: profilo, bandi attivi, misure chiuse |
| `docs/index.html` | Report generato (non modificarlo a mano) |
| `templates/report.html` | Modello grafico del report |
| `scripts/hunter.py` | Ricerca con Gemini, aggiornamento dati, email |
| `scripts/render.py` | Rigenera solo il report dai dati |
| `.github/workflows/hunter.yml` | Esecuzione automatica giornaliera |

Per cambiare il profilo dell'impresa modifica il campo `profilo` in `docs/bandi.json`.

## Messa online (una volta sola)

### 1. Crea il repository su GitHub

Crea un repository **pubblico** (GitHub Pages gratuito richiede un repo pubblico; il report sarà visibile a chi ha il link), poi da questa cartella:

```bash
git init -b main
```

```bash
git add . && git commit -m "Hunter bandi: primo commit"
```

```bash
git remote add origin https://github.com/TUO-UTENTE/hunter-bandi.git && git push -u origin main
```

### 2. Attiva GitHub Pages

Repository → **Settings → Pages** → *Source: Deploy from a branch* → Branch `main`, cartella `/docs` → **Save**.
Dopo un minuto il report è su `https://TUO-UTENTE.github.io/hunter-bandi/`.

### 3. Aggiungi i secrets

Repository → **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Esempio |
|---|---|
| `GEMINI_API_KEY` | chiave da https://aistudio.google.com/apikey |
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `465` (SSL) oppure `587` (STARTTLS) |
| `SMTP_USER` | il tuo indirizzo Gmail |
| `SMTP_PASSWORD` | per Gmail una **password per le app** (Account Google → Sicurezza → Verifica in due passaggi → Password per le app), non la password normale |
| `EMAIL_TO` | destinatari, separati da virgola |
| `EMAIL_FROM` | facoltativo, default = `SMTP_USER` |

Facoltativi, nella scheda **Variables**: `GEMINI_MODEL` (default `gemini-flash-latest`; ad es. un modello Pro per ricerche più accurate) e `SITE_URL` se usi un dominio personalizzato.

### 4. Prova subito

Repository → **Actions → Hunter bandi giornaliero → Run workflow**. Al termine trovi il commit con i dati aggiornati e l'email nella casella.

Da quel momento parte da solo ogni giorno alle 8:00 (con qualche minuto di ritardo possibile: GitHub accoda le esecuzioni programmate). Se un'esecuzione fallisce, GitHub ti avvisa via email.

## Uso in locale

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
GEMINI_API_KEY=... .venv/bin/python scripts/hunter.py --dry-run
```

Opzioni: `--dry-run` (non scrive nulla, stampa l'email), `--no-email`, `--mock-response file.json` (test senza Gemini), `--skip-if-done-today`.
Per rigenerare solo il report dopo aver modificato i dati a mano: `python3 scripts/render.py`.

## Salvaguardie

- Se la risposta di Gemini non è JSON valido, o i bandi attivi calano di oltre la metà, i dati **non** vengono toccati e l'esecuzione fallisce.
- Un bando che Gemini non restituisce (senza dichiararlo chiuso) resta in elenco con l'avviso "da verificare".
- I bandi con scadenza superata passano automaticamente tra le misure chiuse.
- Ogni aggiornamento è un commit: lo storico completo è nella cronologia Git.

I dati sono generati da un modello AI: verifica sempre requisiti e scadenze sul sito ufficiale prima di presentare domanda.
