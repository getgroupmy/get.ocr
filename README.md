# GET OCR

Self-hosted text recognition for **get-ride** and any other app, over a REST API.
Send an image or a PDF, get the text back. Runs on a Mac mini (Apple Silicon or Intel) or an
Intel/AMD Synology NAS, in Docker or as a macOS service. Files never leave your hardware,
and there are no per-page fees.

It follows the same pattern as [get.ekyc](https://github.com/getgroupmy/get.ekyc): an admin
console where you create one API key per app, an `X-API-Key` header on every call, signed
webhooks, and data encrypted at rest.

## What it does

| | |
|---|---|
| **Input** | JPEG, PNG, HEIC (iPhone photos), WEBP, TIFF (multi-page), BMP, GIF, PDF (with `pdf_password` when it is locked), Word (.docx) and Excel (.xlsx), up to `OCR_MAX_UPLOAD_MB` |
| **Read now** | `POST /v1/ocr` answers in the same request. Images and PDFs up to `OCR_SYNC_MAX_PAGES` pages. The text is not stored; the file is kept encrypted for the owner, 7 days at most (see Copies of files for audit) |
| **Queue** | `POST /v1/jobs` for long PDFs. Answers at once with a job id; the result comes by signed webhook or by polling |
| **Output** | Plain text in reading order, and every line with its position and the model's confidence |
| **PDF text layer** | A PDF page that already carries text is read from that text (exact and fast). Scanned pages are read as pictures. `force_ocr` reads everything as pictures |
| **Fields** | `POST /v1/extract` turns a document into fields and lines (invoices and other sales documents, bank statements, payslips, utility bills, order lists, or your own list of fields), checks the arithmetic, and flags values that are not in the text. Needs a language model installed on the same machine (see below) |
| **Engine** | PP-OCR (PaddleOCR models through RapidOCR), on the CPU. Latin script (English, Malay) and Chinese. Printed Jawi, Arabic, Tamil and Thai with `engine=jawi`, `arabic`, `tamil` or `thai` |

## Quick start (Docker)

```bash
cp .env.example .env
```

Put two secrets in `.env`:

```bash
openssl rand -hex 32      # OCR_ADMIN_TOKEN
```

```bash
openssl rand -base64 32   # OCR_STORAGE_KEY
```

```bash
docker compose up -d --build
```

Open `http://localhost:8090/admin`, sign in with the admin token, create a client under
**API clients** and copy its key. **Try it** reads a file from the browser. The API reference is
at `/docs`. The port is published on localhost only, and is 8090 so the service can sit beside
get.ekyc (8080) on the same machine.

On a Synology, make the data folder writable for the container's user first (uid 10001):

```bash
mkdir -p data && sudo chown 10001 data && chmod 700 data
```

## Mac mini (M-series) without Docker

Every dependency ships an Apple Silicon build, so nothing is compiled, and the Python that comes with
macOS (3.9) is enough. This is the same way
get.ekyc runs on the Mac mini.

```bash
cd ~/get.ocr && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Fill in the two secrets as above, and add `OCR_DATA_DIR=./data` to `.env`. Then install it as a
startup service (asks for your Mac password):

```bash
./scripts/install_service.sh
```

It starts at boot before anyone logs in, runs as you, and restarts by itself if it stops. It
listens on `127.0.0.1:8090`. Other services on the same Mac each need a port of their own: where
another one already answers on this port, the installer says so and changes nothing (move the other
one, or give get.ocr another port with `OCR_PORT=8091 ./scripts/install_service.sh`; the scripts run
later find that port by themselves). It, `update.sh` and `check_public.sh` take only get.ocr's own
answer for "running", which they know by the `"service": "get.ocr"` its `/health` begins with.

- Restart by hand: `sudo launchctl kickstart -k system/my.getride.ocr`
- Log: `~/get.ocr/server.log`
- Remove: `./scripts/install_service.sh --uninstall`
- To try it without installing: `.venv/bin/uvicorn app.main:app --port 8090`

### The model for field extraction

`/v1/extract` needs a language model running on the same Mac. Nothing is sent off the machine: the
server refuses to start if `OCR_LLM_URL` points anywhere but this machine or the local network.
Install [Ollama](https://ollama.com/download) (it uses the Mac's GPU and starts at login), then fetch
the model once (a download of several GB):

```bash
ollama pull qwen2.5:7b
```

Then `curl -s localhost:8090/health` should show `"extraction": true`. To use another model, set
`OCR_LLM_MODEL`. Ollama starts when you log in, not at boot: after a restart, extraction is off until
someone logs in to the Mac, unless you set the Mac to log in automatically.

With Docker the container reaches Ollama on the host at `host.docker.internal:11434`; that works with
Docker Desktop on a Mac. On Linux, Ollama must listen on an address the container can reach.

**A second reader for handwriting and hard pictures.** The standard reader is fast and gives the
position of every line, but it cannot read handwriting and struggles with complex tables. A small
vision model, [GLM-OCR](https://huggingface.co/zai-org/GLM-OCR) (MIT licence, about 2.7 GB), can be
installed beside it on the same model server:

```bash
ollama pull glm-ocr
```

`/health` then shows `"vision_reader": true`. Ask for it per request with `engine=glm` on
`/v1/ocr`, `/v1/extract` or `/v1/jobs`; `task` chooses what the model is asked for (`text`, the
default, `table` or `formula`). Each page is sent to it as a picture, on this machine only, and
comes back with `"source": "glm"`.

**GET.ocr Vision, a second vision reader.** It can be installed beside GLM-OCR:

```bash
./scripts/get_vision_model.sh
```

It needs Ollama 0.40.12 or later, downloads three files (about 2 GB), checks each against a known
fingerprint and registers the model as `get-ocr-vision`. `/health` then shows `"vision": true`.
Ask for it with `engine=vision`, or choose "GET.ocr Vision" as the Reader in the console; pages
come back with `"source": "vision"`. `task` is `text`, `table` or `formula` as for GLM-OCR, and
also `seal` (the words of a stamp) and `chart` (a chart as a table). A table comes back as HTML,
with merged cells. Like GLM-OCR it gives the text of the whole page: no line positions, no
confidence, and an order slip's pen strokes and tick boxes are not reported.

**Lines a reader left out are added.** A vision model can skip a heading in a coloured button or
the small print under a crest, and the stored text of a PDF has no words that are part of a
picture on the page (a letterhead, a logo). In both cases the standard reader looks at the same
page, and what it read clearly (90% sure or more) and the other left out is put into the text
near where it sits on the page. Those lines are also listed per page as `added_lines`, so an app
can tell which came this way. This applies to `task=text`; for a PDF with stored text the
pictures on up to `OCR_PICTURE_TEXT_PAGES` pages per request are read (default 10, 0 turns it
off), which adds about a second for a page that is one large picture. With `task=table` the
table is left as the model wrote it, and what else stands on the page is listed as `other_lines`.

A PDF read from its stored text gives `lines` with the place of each piece in points, like a
picture's lines in pixels; a line added from a picture on the page carries `"added": true`, a
stamp's line `"across": true`, and a line read under a stamp's ink `"under_stamp": true`. Two
pieces far apart across the page that are not on the same baseline (an address at the left, a
signatory's title at the right) are separate lines of the text.

GET.ocr Vision is the name of the reader in this service. The model behind it is
[MiniCPM-OCR 1.0](https://github.com/OpenBMB/MiniCPM-OCR) by OpenBMB, licensed under Apache-2.0 and
run here unchanged; that credit stays with the model wherever the reader is described.
How it measured is under "Limits you should know".

**Jawi (Malay in Arabic script).** Ask with `engine=jawi` on `/v1/ocr`, `/v1/extract` or
`/v1/jobs`, or choose "Standard, with Jawi" as the Reader in the console. The standard reader finds
where the lines are; each line it cannot read is read again by a model made for Jawi
([budaya-lab/Jawi-OCR-Kraken-v1](https://huggingface.co/budaya-lab/Jawi-OCR-Kraken-v1),
Apache-2.0). Those lines come back with `"script": "jawi"`, their text in reading order (right to
left, numbers left to right), a confidence and a position like any other line. Lines in Latin
letters on the same page are read as usual. Nothing is installed for it: the model (16 MB) is in
`models/jawi`, converted to run on the runtime the service already uses, and it runs on this
machine only. A page takes two to three times as long as with the standard reader alone.

```bash
curl -s -X POST $BASE/v1/ocr -H "X-API-Key: $KEY" -F file=@surat.jpg -F engine=jawi
```

**Arabic, Tamil and Thai.** `engine=arabic`, `engine=tamil` and `engine=thai` work the same way:
the standard reader finds the lines, and each line it cannot read is read by the PP-OCRv5 model for
that script (PaddleOCR, Apache-2.0, 8 MB each) and marked `"script": "arabic"` and so on. Ask for
one script per request. Each model is fetched once from the model's public host, on first use or
with `scripts/get_models.sh`, and checked against a known fingerprint; documents are never sent
anywhere. If the mini cannot reach that host the request answers 503 `reader_unavailable`.

**Not knowing the script.** `engine=detect` finds out by itself: a few of the longest lines the
standard reader could not read are tried with every script's model, and the page is read with the
one that reads them best. A page in Latin letters only is read exactly as by the standard reader.
One script per page.

What these do not do, and how well they read, is under "Limits you should know".

What you give up with `engine=glm`: it answers with the text of the whole page, so there are no `lines`, no positions
and no confidence, and `sources` cannot point at a box. Bank statements read this way go through
the extraction model instead of the exact table reader, so use the standard reader for anything
with a text layer or clean print. It is also much slower than the standard reader.

**This was built from the model's published instructions and has not been run with the real
model.** Its prompts and the request format are as documented; how well it reads, in which form it
gives tables, how long a page takes on the Mac mini and the largest picture it handles well are
unknown until it is tried there. Two models loaded together need the memory for both.

**Public address (`ocr.getcdn.link`).** Other apps reach the service the way they reach get.ekyc
and get.route: through the Cloudflare tunnel that already runs on the Mac. No second tunnel, no
router port, and Cloudflare provides HTTPS.

This is set up: `ocr.getcdn.link` is a public hostname of the `getride-ekyc` tunnel (the one that
also carries `ekyc.getcdn.link` from the same Mac), service `http://localhost:8090`, with a proxied
DNS record `ocr` pointing at that tunnel. To do the same for another address, add the hostname
under **Zero Trust > Networks > Tunnels > the tunnel > Public Hostname**.

1. On the Mac: `./scripts/check_public.sh ocr.getcdn.link` says whether the address answers from
   outside and that the API and the console ask for a key and a token.
2. In the console (`https://ocr.getcdn.link/admin`), **API clients > New** for each app, and give
   the app `https://ocr.getcdn.link` and its key. The key stays on the app's server.

What to know:

- **Signing in to the console.** With a username and password, as at get.ekyc and get.route, or
  with a token. Create the first username on the Mac:

  ```bash
  cd ~/get.ocr && ./scripts/add_console_user.sh yourname
  ```

  It asks for a password (10 characters or more, not shown as you type) and makes an admin; add
  `viewer` after the name for someone who may only look and try documents. Run it again with the
  same name to set a new password. After that, more people are added in the console's People tab
  by whoever holds the owner's token (`OCR_ADMIN_TOKEN` in `.env`, shown by
  `grep OCR_ADMIN_TOKEN ~/get.ocr/.env`). A sign-in lasts 12 hours, or 30 days with "Keep me
  signed in"; five wrong passwords for a name from one address lock that pair for 15 minutes;
  passwords are stored hashed (scrypt); rotating the owner's token signs everyone out. An admin
  can do everything except manage console users, which stays with the owner's token.
- **Two-step sign-in.** Anyone who signs in with a username and password can add a second step
  under **People > Your sign-in**: scan the QR code with an authenticator app (Google
  Authenticator, Microsoft Authenticator, Authy, 1Password) and confirm with the code it shows.
  From then on the sign-in asks for the app's six-digit code after the password; a code works
  once. Someone who loses their phone: the owner turns it off for them in the People list, or
  `./scripts/add_console_user.sh <name>` on the Mac sets a new password and turns it off. It
  covers password sign-ins only: the owner's token and a user's own token sign in without it, so
  keep those out of everyday use.
- **The console is on the internet**, at `https://ocr.getcdn.link/admin`, as get.ekyc's and
  get.route's are. What stands between it and anyone is the admin token and the console users'
  tokens, which are long random values; an address that sends `OCR_ADMIN_TRIES` (default 10) wrong
  ones within five minutes must wait five minutes. Give other people their own console user
  (People tab), not the owner's token, and rotate the owner's token with
  `scripts/rotate_admin_token.sh` if it was ever shown or sent. To take the console off the
  internet, set `OCR_ADMIN_PUBLIC=false` in `.env` and restart: a request for `/admin` that comes
  through the tunnel is then answered 404 and the console works on the Mac only
  (`http://localhost:8090/admin`). A Cloudflare Access policy on `/admin*` is the stronger
  middle way: a login at Cloudflare before the console is reached at all.
- **What Cloudflare does in front** (rules on the `getcdn.link` zone, not in this repository):
  the API documentation pages (`/docs`, `/redoc`, `/openapi.json`) are blocked at the public
  address, as get.ekyc's are, and stay available on the Mac itself; and more than 5 sign-in
  attempts in 10 seconds from one address are blocked for 10 seconds. That limit shares the
  zone's one rate-limit rule (the free plan allows one) with get.ekyc's sign-in. There is no
  general rate limit at Cloudflare for the API: the service limits each key itself, and a call
  without a valid key is refused before anything is read.
- **Cloudflare ends a request after 100 seconds.** A reading answers in a few seconds; field
  extraction with the model can take longer on a long document. For those, an app posts to
  `/v1/jobs` and takes the result by webhook or by polling.
- **Upload size.** Cloudflare's free plan takes uploads up to 100 MB; this service's own limit is
  `OCR_MAX_UPLOAD_MB`.
- Each key is limited to `OCR_RATE_PER_MINUTE` requests a minute, and the audit log records the
  caller's address as Cloudflare reports it.

With Docker instead, `docker compose --profile tunnel up -d` starts a tunnel of its own
(`TUNNEL_TOKEN` in `.env`, service **HTTP** `ocr:8080`).

`scripts/install_service.sh` is adapted from get.ekyc's script and runs the service on the office
Mac mini. The code itself is built and tested on Linux; the Mac's own Python 3.9 has caught what
that missed twice (type syntax, and a hashing function that Python lacks there), so the tests on
GitHub run on 3.9 as well.

## Running it

On the Mac mini, from `~/get.ocr`:

| Task | Command |
|---|---|
| Update to the latest `main` and restart | The console's **Changelog** tab (Check for updates, then Update and restart), or `./scripts/update.sh` |
| Back up the database (to `./backups`, or a folder you name) | `./scripts/backup.sh /Volumes/NAS/ocr` |
| Replace the admin token | `./scripts/rotate_admin_token.sh` |
| Fetch optional models (signature detection); `update.sh` runs this too | `./scripts/get_models.sh` |
| See which service answers on get.ocr's port: get.ocr, another one, or nothing (or name a port or an address after it) | `./scripts/who_answers.sh` |
| Measure accuracy on your own documents | `.venv/bin/python scripts/evaluate.py eval` (see `eval/README.md`) |

- **Backups** hold the encrypted database and queued files. They are useless without
  `OCR_STORAGE_KEY`: keep that key in a password manager, never beside the backups. To run the
  backup every night on the Mac: `./scripts/install_backup.sh /Volumes/NAS/ocr` (or no folder,
  for `./backups`). It makes a first backup at once, then one at 02:15 every night whether or not
  anyone is logged in, and writes `backup.log`; `--uninstall` stops it. `/health` then shows
  `last_backup_at`, and a night that is missed is reported like any other problem (`OCR_ALERT_WEBHOOK`).
  A folder on another disk or the NAS survives the Mac's disk failing; `./backups` does not.
  **The installer has not been run on a Mac yet**; the backup script itself has. On Linux:
  `crontab -e`, then `15 2 * * * cd ~/get.ocr && ./scripts/backup.sh /path >> backup.log 2>&1`.
- **Accuracy.** `scripts/evaluate.py` runs every document in a folder against its expected answer and
  prints, per kind, how many fields were right, how often the checks passed and the time per
  document. `--models a,b` compares installed models; `--engine glm` reads with the vision model.
  Real documents in `eval/` are kept out of git.
- **Updating from the console.** The Changelog tab shows the running version and every version
  this server has run. "Check for updates" lists the changes waiting on `main`; "Update and
  restart" brings them in, installs requirements if they changed, checks that the new version
  loads, goes back to the previous version if it does not, and restarts the server in place (no
  Mac password needed). The owner and admins may do this; a viewer only sees the list. It needs
  the checkout to be able to fetch from GitHub without asking for a password, as `update.sh` does,
  and it refuses when files of the checkout were edited by hand.
- **Ollama after a restart.** `./scripts/ollama_at_boot.sh` makes Ollama start with the Mac instead
  of at login, so extraction comes back by itself after a power cut. **It has not been run on a Mac.**
- **Alerts.** Set `OCR_ALERT_WEBHOOK` to a URL (a Slack or Telegram bot hook, or your own): it is
  sent `{"service", "problem", "state", "detail", "text"}` when the reader, the model, the disk or
  the queue starts failing and again when it recovers. It cannot report the service itself being
  down; for that, have something outside check `/health`.
- **More than one job at a time.** `OCR_WORKERS` sets how many queued documents are handled together.
- **Console users.** The owner's token (`OCR_ADMIN_TOKEN`) can give other people a sign-in of their
  own: `POST /admin/api/users` with `{"name": "Aina", "role": "viewer"}` answers with their token
  once. A `viewer` may look and try documents; an `admin` may also create and revoke clients. Only
  the owner manages users. The activity log names who did what. The console's People tab does this for the
  owner.
- **Routing by kind.** `PUT /admin/api/clients/{id}/routes` with `{"routes": {"invoice": "https://…"}}`
  sends that client's finished jobs of that kind to their own address, signed with the client's
  webhook secret.
- **Where webhooks may go.** A webhook or route URL that resolves to this machine, the local network
  or another internal address is refused, and checked again when it is sent, so that someone with
  the console cannot make the server call internal services. If the apps that receive webhooks run
  on the same Mac or network, set `OCR_WEBHOOK_ALLOW_INTERNAL=true`.
- **Size of a request.** The upload limit is enforced on the bytes actually received, whatever
  length the request claims. A TIFF with more pages than `OCR_MAX_PAGES` is refused before any page
  is decoded.
- **Limits per app.** One API key may make `OCR_RATE_PER_MINUTE` requests a minute (429
  `rate_limited` beyond that).
- **Activity log.** Creating, revoking and changing clients is recorded with the time and the
  address it came from, shown under "Activity in this console" and at `GET /admin/api/audit`.
- **Watching it.** `GET /health` needs no key and reports `service`, `status`, `ocr`, `extraction`,
  `vision_reader`, `jawi`, `queue` and `disk_free_gb`; point any uptime checker at it. Nothing in the
  service sends alerts by itself. `service` is always `"get.ocr"`: where several services run on one
  machine, a script that waits for one of them can tell by it which one answered on a port.
- **Tests on GitHub.** `.github/workflows/tests.yml` runs the tests on Python 3.9 and 3.12 for every
  pull request and push to `main`.

## Integrating (get-ride or any app)

`sdk/get_ocr.ts` is a single-file TypeScript client with no dependencies, for a server that runs
Deno (Supabase Edge Functions), Node 18+ or Bun: `read`, `extract`, `analyse`, `queue`, `job`, `wait`,
`types`, `health`, typed results and errors, and `webhookIsGenuine` for the signed webhook. Copy the
file in.
The reading happens on this service, not in the app: a phone sends its photo to the app's own
server, and that server calls this with the key.

`examples/client.py` is a small Python client (read, extract, analyse, queue, wait, list the kinds,
check a webhook's signature) to copy into a backend.

### Flutter: photograph a paper in the app

`sdk/flutter/get_ocr` is a Flutter package (iOS and Android) for an app that collects papers:
a camera screen with a frame shaped for the paper, live checks for sharpness, light, glare and a
steady hand, and the photo taken by itself once they pass; then a client that posts it to the
app's **own** server, which adds the key, calls `/v1/analyse` and returns the answer unchanged,
and `verdict()` to say what to do with it. The app never holds a key. Its README has the
Supabase Edge Function that does the forwarding.

Call the API **from your backend**, never from a mobile or web app: the key must stay server-side.

```bash
BASE=https://ocr.example.com
KEY=ok_...
```

### Read a file now

```bash
curl -s -X POST $BASE/v1/ocr -H "X-API-Key: $KEY" -F file=@receipt.jpg
```

```json
{
  "engine": "pp-ocr", "kind": "image", "page_count": 1,
  "text": "Invoice No: INV-2026-00417\nJumlah perlu dibayar RM 1,250.80",
  "pages": [{
    "page": 1, "width": 1100, "height": 280, "source": "ocr", "confidence": 0.9978,
    "text": "Invoice No: INV-2026-00417\nJumlah perlu dibayar RM 1,250.80",
    "lines": [{"text": "Invoice No: INV-2026-00417", "confidence": 0.9817,
               "box": [[48, 51], [556, 51], [556, 90], [48, 90]]}]
  }],
  "duration_ms": 1413
}
```

`box` is the line's four corners in pixels of the page as read (`width` × `height`), clockwise
from the top left. `source` is `ocr`, or `text_layer` for a PDF page read from its own text.
A `text_layer` page's `confidence` is null, and so is the `confidence` of each of its `lines` that
is the PDF's own text. A line added from a picture on the page carries `"added": true` and the
`confidence` the reading gave it. On such a page `width` × `height` and every `box` are in PDF points.

Form fields besides `file`:

| Field | Meaning |
|---|---|
| `pages` | PDF pages to read, like `1-3,7`. Default: all |
| `detail` | `lines` (default) or `text` to leave the lines out |
| `force_ocr` | `true` reads PDF pages as pictures even when they carry text |
| `document_type`, `document_name`, `side` | A hint of what the document is, see below. Optional; an unknown value is ignored, never refused |

**A hint of what the document is.** The eKYC server (get.ekyc) sends what it knows with every
picture: `document_type` (its own id: `passport`, `visa`, `national_id`, `residence_permit`,
`refugee_card`, `foreign_worker_card`, `driving_licence`, `international_driving_permit`,
`medical_report`, `vehicle_inspection`, `vehicle_registration`, `road_tax`, `vehicle_insurance`,
`ehailing_vehicle_permit`, `taxi_permit`), `document_name` ("Driving licence") and `side` (`front`
or `back`). This is not the `type` option: no fields are read, and the answer is the same plain
reading with its `text`.

- **What it changes.** A picture longer than 1280 dots whose `document_type` is `national_id`,
  `driving_licence`, `residence_permit`, `refugee_card` or `foreign_worker_card` is read as a card:
  its lines are looked for on a copy 1280 dots long and each is then read from the picture as sent.
  Finding the lines is about 85% of a reading of a 2000-dot photo, and a card's print is large
  enough to be found on the copy. Such a page says `"read_as": "card"`.
- **How much faster.** Measured on made-up identity cards in a 2000 × 1500 JPEG (the size get.ekyc
  sends), 4 CPU cores, the median of 5 readings, with the same text as without the hint:

  | Picture | No hint | Hint | |
  |---|---|---|---|
  | Card filling the photo | 1.22 s | 0.59 s | 2.1× |
  | Card 80% of the width | 2.35 s | 0.62 s | 3.8× |
  | Card leaning 4°, soft | 3.59 s | 1.85 s | 1.9× |
  | Card on its side | 4.66 s | 1.78 s | 2.6× |
  | Card on its head | 3.70 s | 1.16 s | 3.2× |
  | Card only 30% of the width | 2.21 s | 2.87 s | 0.8× |

  The last row is the price of a hint that does not fit: where the first look shows small print or
  next to nothing (a card far from the camera, a page of text sent as a card), the picture is read
  whole as without a hint, after that first look. Not measured on real cards: none are kept here.
- **What it does not change.** The other kinds are read exactly as without a hint: a passport, a
  visa and a road tax disc carry small print, and the rest are pages of paper. `side` and
  `document_name` are taken and not used. The answer's `document_type` is still worked out from what
  was read, never from the hint: that takes about 2 ms of a reading, so there was nothing to save.
  Field extraction (`type`, `/v1/extract`), a PDF's stored text and the script and vision readers
  take no hint.

The same call with JSON instead of a form, for callers that hold the file as base64:

```bash
curl -s -X POST $BASE/v1/ocr -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d "{\"file\": \"$(base64 < receipt.jpg | tr -d '\n')\", \"detail\": \"text\"}"
```

From Node / Deno (for example a Supabase edge function):

```js
const form = new FormData();
form.append("file", new Blob([bytes]), "receipt.jpg");
const r = await fetch(`${BASE}/v1/ocr`, { method: "POST", headers: { "X-API-Key": KEY }, body: form });
const { text } = await r.json();
```

From Python:

```python
import httpx
r = httpx.post(f"{BASE}/v1/ocr", headers={"X-API-Key": KEY}, files={"file": open("receipt.jpg", "rb")}, timeout=60)
text = r.json()["text"]
```

### Fields from an invoice, receipt or bank statement

```bash
curl -s -X POST $BASE/v1/extract -H "X-API-Key: $KEY" -F file=@invoice.pdf
```

The shape of the answer (shortened):

```json
{
  "document_type": "invoice",
  "fields": {
    "supplier_name": "ACME SUPPLIES SDN BHD", "supplier_tax_id": null, "customer_name": null,
    "document_number": "INV-2026-00417", "date": "2026-04-03", "due_date": null, "currency": "MYR",
    "line_items": [{"description": "Widget", "quantity": 2, "unit_price": 50.0, "amount": 100.0},
                   {"description": "Gasket", "quantity": 1, "unit_price": 25.5, "amount": 25.5}],
    "subtotal": 125.5, "discount": null, "service_charge": null, "tax": 10.04, "rounding": null,
    "total": 135.54, "payment_method": null
  },
  "checks": [
    {"name": "line_amounts", "passed": true, "detail": "quantity × unit price equals the amount on 2 line(s)"},
    {"name": "line_items_sum", "passed": true, "detail": "lines add up to 125.50, the subtotal"},
    {"name": "total", "passed": true, "detail": "subtotal, charges and tax come to 135.54; total is 135.54"}
  ],
  "checks_passed": true,
  "not_found_in_text": [],
  "sources": {"total": {"page": 1, "box": [[50, 610], [330, 610], [330, 650], [50, 650]]}},
  "model": "qwen2.5:7b", "model_calls": 1, "page_count": 1
}
```

Send `type` (default `auto`; the kinds are listed below) to say what the document
is, and `include_text=true` to also get the full text. `pages` and `force_ocr` work as for `/v1/ocr`.
For long documents queue it instead: `POST /v1/jobs` with a `type` field gives the same answer as the
job's `result`.

A bank statement gives `bank_name`, `account_holder`, `account_number`, `currency`, `period_start`,
`period_end`, `opening_balance`, `closing_balance` and `transactions` (each with `date`,
`description`, `reference`, `debit`, `credit`, `balance`).

| `type` | Document | Checks |
|---|---|---|
| `invoice`, `receipt`, `credit_note`, `debit_note`, `quotation`, `purchase_order`, `delivery_order` | Sales documents; all give the invoice fields | `line_amounts`, `line_items_sum`, `total` |
| `bank_statement`, `card_statement`, `ewallet_statement` | Bank, credit card and e-wallet statements, read as a table. On a card statement the balance is what is owed, so spending raises it | `running_balances`, `balance_reconciles`, `printed_totals` |
| `payslip` | Salary slip | `earnings_sum`, `deductions_sum`, `net_pay` |
| `utility_bill` | Electricity, water, internet, phone bill | `total_due` |
| `order` | Kitchen or counter order list, table order check | `item_quantities` |
| `table` | Any table with a row of column headings, read by position without the model | `column_totals` |
| `custom` | Anything else: you name the fields | none |

`auto` recognises bank statements, order lists, payslips, utility bills and most of the catalogue
below by their wording, and treats everything else as a sales document. It never picks `custom`,
`card_statement` or `ewallet_statement`: name those yourself.

`GET /v1/types` lists every kind with its fields, the name of its list of lines and its checks.

**The catalogue.** These kinds are each read by the model in one pass. The fields are named in
`GET /v1/types`; the checks compare what the document itself prints (lines against a total, parts
against an amount due, one date against another, an amount in words against the figure, the shape
of a number).

| `type` | Document | Checks |
|---|---|---|
| `vehicle_registration` | Vehicle registration card (VOC, geran) | `chassis_number` |
| `road_tax` | Road tax (motor vehicle licence) | `period` |
| `motor_insurance` | Motor insurance cover note or schedule | `period`, `total_payable` |
| `vehicle_inspection` | Vehicle inspection report | none |
| `driver_permit` | E-hailing vehicle permit (EVP) | `validity` |
| `traffic_summons` | Traffic summons or compound | `dates` |
| `vehicle_agreement` | Vehicle rental or hire-purchase agreement | `term` |
| `vehicle_handover` | Vehicle handover or condition checklist | none |
| `supplier_statement` | Supplier statement of account | `total_due` |
| `payment_voucher` | Payment voucher | `amount_in_words` |
| `official_receipt` | Official receipt | `amount_in_words` |
| `remittance_advice` | Bank transfer slip or remittance advice | none |
| `cheque` | Cheque | `amount_in_words` |
| `loan_statement` | Loan or financing statement | `closing_balance` |
| `expense_claim` | Expense or petty cash claim | `lines_sum` |
| `ea_form` | EA form (annual pay statement) | none |
| `contribution_statement` | EPF, SOCSO or EIS contribution statement | `employer_sum`, `employee_sum`, `total_amount` |
| `pcb_statement` | PCB / CP39 statement | `pcb_sum`, `total_amount` |
| `sst_return` | SST return or payment receipt | `period`, `total_payable` |
| `tax_notice` | Tax assessment notice | `dates` |
| `company_profile` | Company profile (SSM) | `registration_number` |
| `business_licence` | Business licence | `validity` |
| `contract` | Contract or agreement | `term` |
| `tenancy_agreement` | Tenancy agreement | `term` |
| `employment_letter` | Letter of offer or employment letter | none |
| `goods_received_note` | Goods received note | none |
| `consignment_note` | Consignment note or airway bill | none |
| `bill_of_lading` | Bill of lading | none |
| `packing_list` | Packing list | `cartons_sum`, `gross_weight_sum` |
| `customs_declaration` | Customs declaration (K1, K2) | `value_sum`, `duty_sum`, `total_payable` |
| `medical_bill` | Medical bill | `lines_sum` |
| `medical_certificate` | Medical certificate (MC) | `leave`, `days` |
| `insurance_claim` | Insurance claim form | `dates` |
| `business_card` | Business card | `email` |
| `property_tax_bill` | Assessment or quit rent bill | `total_due` |
| `timesheet` | Timesheet or attendance sheet | `hours_sum`, `overtime_sum` |
| `driving_licence` | Driving licence | `validity` |
| `accident_report` | Accident or police report | `dates` |
| `repair_estimate` | Repair estimate or workshop quotation | `lines_sum`, `total` |
| `adjuster_report` | Insurance adjuster's report | `net_payable` |
| `ownership_transfer` | Vehicle ownership transfer form | `chassis_number` |
| `loan_release_letter` | Loan settlement or release letter | none |
| `insurance_endorsement` | Insurance endorsement | `total_payable` |
| `insurance_policy` | Insurance policy schedule (non-motor) | `period`, `total_payable` |
| `vehicle_sales_order` | Vehicle sales order or booking form | `on_the_road_price` |
| `instalment_schedule` | Instalment or repayment schedule | `term`, `instalments_sum` |
| `fleet_card_statement` | Fuel or toll card statement | `amount_sum`, `litres_sum` |
| `bank_letter` | Bank confirmation letter | none |
| `bank_guarantee` | Bank guarantee | `validity`, `amount_in_words` |
| `fixed_deposit_advice` | Fixed deposit advice | `tenure`, `maturity_amount` |
| `bank_advice` | Bank debit or credit advice | none |
| `deposit_slip` | Cash or cheque deposit slip | `total_amount` |
| `aging_report` | Aging report | `totals_sum`, `grand_total` |
| `trial_balance` | Trial balance | `debit_sum`, `credit_sum`, `balanced` |
| `ledger` | Ledger or account printout | `closing_balance` |
| `settlement_report` | Payment gateway settlement report | `gross_sum`, `net_sum`, `net_amount` |
| `earnings_statement` | Driver or commission earnings statement | `net_payout` |
| `hr_letter` | Staff letter (resignation, termination, warning, confirmation) | `dates` |
| `leave_form` | Leave application form | `leave` |
| `borang_e` | Borang E (employer's return) | none |
| `employee_tax_form` | CP22 / CP22A (joiner or leaver tax notice) | none |
| `payment_receipt_statutory` | Statutory payment receipt | none |
| `work_permit` | Foreign worker permit or levy receipt | `validity` |
| `ssm_certificate` | SSM certificate or form | `registration_number` |
| `resolution` | Board or members' resolution | none |
| `power_of_attorney` | Power of attorney | none |
| `statutory_declaration` | Statutory declaration | none |
| `stamp_certificate` | Stamp duty certificate | `total_paid` |
| `court_document` | Court document | none |
| `letter_of_demand` | Letter of demand | `dates` |
| `reference_letter` | Reference or clearance letter | none |
| `booking_confirmation` | Booking or reservation confirmation | `period`, `balance_due` |
| `refund_form` | Deposit refund or refund form | `refund_amount` |
| `civil_certificate` | Birth, marriage or death certificate | none |
| `id_card_other` | Student, staff or OKU card | none |
| `sale_purchase_agreement` | Sale and purchase agreement | `balance`, `dates` |
| `land_title` | Land title | none |
| `premises_certificate` | Premises certificate (fire, occupancy, signboard) | `validity` |
| `maintenance_bill` | Maintenance fee or sinking fund bill | `total_due` |
| `commercial_invoice` | Commercial invoice (export or import) | `items_sum`, `total` |
| `certificate_of_origin` | Certificate of origin | none |
| `letter_of_credit` | Letter of credit | `validity`, `shipment` |
| `proof_of_delivery` | Proof of delivery | none |
| `weighbridge_ticket` | Weighbridge ticket | `net_weight` |
| `gate_pass` | Gate pass | none |
| `stock_count_sheet` | Stock count sheet | `quantity_sum` |
| `driver_card` | E-hailing or taxi driver card (Kad Pemandu) | `validity` |
| `authorisation_letter` | Authorisation letter (vehicle owner to driver) | `validity` |
| `certificate` | Certificate (course, medical fitness, good conduct) | `validity` |

**The road tax disc (Lesen Kenderaan Motor) and the front of a MyKad are read the same way,**
by where each value stands and what it looks like, with no model asked. Both are recognised on
`type=auto`.

- `road_tax`: the plate, the period from the two runs of eight digits (`period_start`,
  `expiry_date`), the fee, `engine_capacity_cc`, `region`, `usage_class` and `serial_number`. The
  check `expiry_matches` compares the expiry in large print with the end of the period, and
  `expired` says whether that date has passed.
- `mykad`: `id_number` (written 000000-00-0000), `name`, `address` with `postcode`, `city` and
  `state`, `citizenship`, `gender`, `religion` when printed, and `date_of_birth` and
  `place_of_birth` worked out from the number. The checks are `number_holds_a_date`,
  `gender_matches_number` (the last digit is odd for a man, even for a woman) and
  `postcode_matches_state` (a postcode that is not used in the state the card prints is a digit
  misread). A heading with a letter lost to the card's hologram is still known. The date of
  birth takes the century in which the holder is twelve at least, and the place of birth is given
  only where the number's code names one. An app's watermark or a stamp laid across the card is
  left out: the readers by position and the naming take a page's own print only (see "A stamp or
  a watermark across a page" below). Where there is one, the check `clear_of_stamp` says whether
  it stands clear of the number, the name and the address, or lies across them: what was read
  under it may then be wrong, and what could not be read is left out. What stands under the card
  in the picture (a phone's "Shot on ...", the card's back copied under its front) is not read
  into it: the address ends with its state. A house number alone on its line ("12", "8A") is the
  address's first line. A page that only lists what a card says (a registration slip with "Nama"
  and "Jantina" beside their values, an app's profile page) is not named or read as the card, nor
  is the child's card, MyKid. A stroke lost in
  "A/L" or "A/P" is put back, and `name_as_read` then gives the name as it was read. A name that
  runs on to a second line ("RAVI A/L" over "MUTHUSAMY") is kept whole and out of the address,
  and the card may fill any part of the picture (on a table, or inside a phone's screen). Both
  designs are read: the card issued until 2026, and the new-generation card issued from
  September 2026, which has the photo at the left and the citizenship, religion and gender under
  it. Only the front is read.

- `driving_licence` (Lesen Memandu) and `vocational_licence` (Lesen Vokasional: PSV, GDL): the
  holder's name, `id_number`, `nationality`, `classes`, the validity as `issue_date` and
  `expiry_date`, the address on a driving licence, and `expired`. The date of birth is the printed
  one when the card has it (then checked against the number, `birth_date_matches_number`), or
  worked out from the number. A vocational licence also gives `licence_types` and `e_hailing`:
  whether its class covers e-hailing. A driving licence also gives `licence_type`: `LDL` or `PDL`
  where the card or the MyJPJ app around it says learner or probationary, else `CDL` (the card
  of a competent licence does not print its kind). The back of a driving licence (its heading
  "Kelas Lesen Memandu" over the table of classes) gives `serial_number`, the digits at its top
  left, and `serial_code`, the code of letters and digits under them. Sent alone, the back's
  answer has `side`: `back` and only those two; sent with the front, they are added to the front's.

- `motor_insurance`: schedules, cover notes and takaful confirmations of the insurers seen so far.
  Each value is looked for beside or under its label and taken only when it has the right shape;
  the premium column is confirmed by its arithmetic (gross premium, service tax on it, stamp
  duty, total), and amounts that cannot be confirmed are left out. Gives `e_hailing` (the cover
  extends to e-hailing) and `expired`. Other layouts go to the model.
- `driver_permit`: the e-hailing vehicle permit (Permit Kenderaan E-Hailing): `permit_type` EVP,
  the owner, plate, `permit_number` and `sub_permit_number`, `vehicle_type`, `seating_capacity`,
  the operator and its registration number, both dates and `expired`.
- `vehicle_inspection`: the Puspakom report (Laporan Pemeriksaan Kenderaan) with the vehicle's
  details, date, kind and result of the inspection; and the windscreen slip, with its serial,
  plate, engine and chassis numbers, `fee`, what it is valid until (`expiry_date`, and
  `meter_expiry_date` for a taxi meter) and `expired`.

This gives what a card prints, for filling in a form. It does not show that a card is genuine or
belongs to the person presenting it; verifying a person is what get.ekyc is for.

**Every document is named by its kind.** Each answer of `/v1/ocr` and of a job read plainly carries
`document_type` (for example `driving_licence`) and `document_label` ("Driving licence"), worked
out from the reading itself with no model asked. A name is given only on what a page itself shows:

- the form it is: one of the forms read by position below, by its heading standing as a heading
  (a line of its own, not a label such as "Driving Licence No." nor a phrase in a sentence) over
  what that form prints. A rental agreement or a police report that mentions a driving licence, an
  SSM certificate headed "Perakuan Pendaftaran", a summons for an expired road tax, a season pass
  that is "valid until" a date, a houseowner's schedule and a claim form are not named as forms;
- else the heading it carries: `invoice`, `receipt`, `quotation`, `purchase_order`,
  `delivery_order`, `credit_note`, `debit_note`, `payslip`, `order`, and `bank_statement` for a
  bank's statement of an account. An invoice that quotes its delivery order is an invoice; a
  sales paper with no heading is known by its own number ("Invoice No: INV-17");
- else nothing: both keys are `null` ("Not recognised"). Words found somewhere on a page give no
  name. The first of the first three pages that says what it is names a file, and the name does
  not depend on `detail`. A page read by a vision reader (`engine=glm` or `vision`) is named
  from the standard reader's lines of the same picture; its `table`, `formula`, `seal` and
  `chart` readings are not named.

**Which version of a document it is.** Some kinds come in more than one layout, and an app may
need to know which it was given (the older registration card prints the seats and a financier's
claim; today's certificate does not). Beside its name, every answer carries `document_layout` and
`document_layout_label` (`identify.layout` and `identify.layout_label` in `/v1/analyse`), and
`GET /v1/types` lists a kind's layouts under `layouts`:

| Kind | `document_layout` | The page |
|---|---|---|
| `vehicle_registration` | `vehicle_ownership_certificate` | Today's certificate (Sijil Pemilikan Kenderaan, VOC), on paper or as the MyJPJ app shows it (headed "Vehicle Ownership Certificate") |
| | `old_vehicle_registration_card` | The registration card issued before it (Perakuan Pendaftaran Kenderaan) |
| `road_tax` | `road_tax_disc` | The disc (Lesen Kenderaan Motor), on paper or as a picture of it |
| | `road_tax_digital` | The digital road tax as the MyJPJ app shows it (e-LKM) |
| `vehicle_inspection` | `inspection_report` | Puspakom's report (Laporan Pemeriksaan Kenderaan) |
| | `inspection_windscreen_slip` | Puspakom's certificate for the windscreen (Perakuan Pemeriksaan) |

A layout is given only where the page itself shows which it is, and is `null` otherwise: for
every other kind, for a page that does not say, and for a paper read as a kind on the caller's
word. A new code may be added to a kind later: treat one you do not know as `null`.

In an extraction `document_type` is, as before, the kind the fields were read as. Where the
document's name is something else, `identified_type` gives it and `document_label` says it: when
the type is a way of reading and no kind of document (`custom`, `table`, `table_grid`), when the
model placed the paper under none of the sales kinds (`other`), or when a form was read as
something it is not. A file read with `split` names each of its documents and not the file. With
`type=auto` a form is taken for what it is only on the same strict test.

The kind is also kept in a record of its own, one line per document read (a file that held
several gets a line for each): when, for which client, how (in the call or as a job), how many
pages, your `external_ref` and the kind. No file name and no text. `GET /v1/documents` lists a
client's own lines, newest first (filter with `document_type=`, `document_type=none` for those not
recognised, or `external_ref=`); `DELETE /v1/documents/{id}` removes one, and deleting a job
removes its lines. The console's Documents tab shows the lines of every client with a count per
kind. A line stays until it is removed, or for `OCR_RECORD_DAYS` days when that is set (default
0: kept). A reading tried in the console is not recorded. A job read plainly is announced at the
client's usual webhook, as before: routes (Routing by kind) go by the kind an extraction's fields
were read as.

**The Malaysian vehicle ownership certificate (Sijil Pemilikan Kenderaan, JPJ) is read by its
labels.** It is a form with a label at the left and the value at the right, so each value of
`vehicle_registration` is taken from the line of its label and no model is asked: the answer has
`"read_by": "labels"` and `"model_calls": 0`. Both printings are read: the one with a label for
each value, and the later one that puts two on a line (`No. Chasis/No. Enjin`, `Buatan/Nama
Model`, `Jenis Badan/Tahun Dibuat`). A photo lying on its side is turned upright first. Besides
the fields above it gives `origin_status`, `usage_class`, `body_type`, `weights`,
`registration_conditions`, `certificate_serial` and `print_date`. `owner_id_type` says whose the owner's number is:
`"person"` where the older card tags it `[MAL]` or it is a 12-digit MyKad number, `"company"` where
the card tags it `[SKT]` or it is a company's registration number (`123456-X`, `AS0012345-H`, or
SSM's 12 digits such as `201901000005` beside a company's name), and `null` when that is not known. The letter O and the digit 0
look alike in the certificate's dot print: check an engine or chassis number that could hold
either. Any other registration document goes to the model as before.

**A ride operator's papers.** The kinds a driver or a vehicle's owner is asked for, under the names
this service gives them. Two names are easy to cross: **`driver_permit` here is the vehicle's
e-hailing permit (EVP), not the driver's card.** The driver's card (Kad Pemandu) is `driver_card`.

| The paper | `expect` / `type` | Found by | Read by |
|---|---|---|---|
| Vehicle grant (VOC, e-VOC, the older registration card) | `vehicle_registration` | its form | position |
| Driving licence (Lesen Memandu) | `driving_licence` | its form | position |
| PSV or GDL licence (Lesen Vokasional) | `vocational_licence` | its form | position |
| Road tax (the disc, or MyJPJ's e-LKM) | `road_tax` | its form | position |
| Motor insurance schedule, cover note or e-cover | `motor_insurance` | its form | position, else the model |
| E-hailing vehicle permit (EVP) | `driver_permit` | its form | position |
| Driver's card (Kad Pemandu, APAD or LPKP) | `driver_card` | its name on a line, with its words | the model |
| Puspakom report or windscreen slip | `vehicle_inspection` | its form | position |
| SSM certificate, or a company profile | `ssm_certificate`, `company_profile` | their words | the model |
| Letter from the vehicle's owner allowing the driver to use it | `authorisation_letter` | its words | the model |
| Bank statement, or a bank's letter confirming an account | `bank_statement`, `bank_letter` | its heading; its words | a table and the model; the model |
| Course certificate, medical report, good-conduct certificate | `certificate` | its name on a line, with its words | the model |

A slot that takes either of two papers names both: `expect=ssm_certificate,company_profile`. A kind
found by its form is confirmed or refused on the page's own layout; one found by its words can be
confirmed and is never refused on them (it is refused only where the first page is another paper
by its form or heading). Identity papers
(MyKad, MyPR, MyKAS, a passport) go to get.ekyc, which verifies the person; `mykad` here only reads
what the card prints.

A new kind is one entry in `app/doctypes.py`: its fields, its table of lines, its checks and the
words `auto` knows it by.

A payslip gives `employer_name`, `employee_name`, `employee_id`, `id_number`, `position`, `pay_period`,
`pay_date`, `currency`, `gross_pay`, `total_deductions`, `net_pay` and `lines` (each with `kind`:
`earning`, `deduction` or `employer`, a `description` and an `amount`). Employer contributions are
listed but not taken off the pay in the checks.

A utility bill gives `provider_name`, `customer_name`, `account_number`, `bill_number`, `bill_date`,
`due_date`, `period_start`, `period_end`, `currency`, `usage`, `usage_unit`, `previous_balance`,
`payments_received`, `current_charges`, `tax`, `rounding` and `total_due`.

**Any table.** `type=table` reads a table from where the words sit: the row of column headings gives
the columns, each value goes to the heading it is under, a second line of text joins the row above,
and a totals row is checked against the sum of each column. It needs no model, so it works with
extraction turned off and takes no longer than the reading. The answer has `columns`, `rows` (one
object per row, keyed by column) and `totals`. Only the first table in the document is read.

**Several documents in one file.** Send `split=true` when a PDF holds a stack of documents scanned
together. The answer then has `documents`, one entry per document with its `pages` and the usual
fields and checks. A page starts a new document when it says it is page 1, when it is a different
kind of document from the page before, or when the page before printed a total. These are rules of
thumb: check the page ranges.

**A searchable PDF from a scan.** `POST /v1/searchable` answers with a PDF of the same pages with
the text that was read laid invisibly over each line, so it can be searched and copied in any
viewer. A PDF that already carries text comes back unchanged. Text in Latin letters uses a standard
PDF font; with `engine` set to `jawi`, `arabic`, `tamil`, `thai` or `detect`, the lines in those
scripts are carried too, by a small font put into the file. Pages are limited to
`OCR_SYNC_MAX_PAGES`.

```bash
curl -s -X POST $BASE/v1/searchable -H "X-API-Key: $KEY" -F file=@scan.pdf -o searchable.pdf
```

**QR codes and barcodes.** Codes are read by ZXing: QR, Data Matrix, PDF417, Aztec, Code 128, Code
39, ITF, EAN and UPC. Extraction looks for codes on every picture, and on the first two and the
last page of a PDF with a text layer; `codes` lists what it found with the page and position. When
one is an LHDN MyInvois link, `einvoice` gives its `uuid` and `url`. The link is only decoded, not
checked with LHDN. For plain reading, send `codes=true` to `POST /v1/ocr`.

**The same document twice.** Every answer says whether this client has sent the same file before
(`duplicate_file_first_seen`), and a sales document says whether the same issuer, number and total
came in before in another file (`duplicate.same_document_first_seen`). Only hashes are kept, for
`OCR_DUPLICATE_DAYS`. This catches a resubmitted invoice; it does not detect an edited picture.

**How sure, and where.** `sources` gives for each top-level value the page, the box of the line it
was read from and the reader's `confidence` in that line (`null` for a PDF's own text, which is
exact). Under the name of the list (`line_items`, `transactions`, …) it gives the same for each row.
This is the reader's confidence in the printed line, not the model's confidence in the field: use it
together with the checks and `not_found_in_text`.

**Rows for a spreadsheet.** Send `Accept: text/csv` to `POST /v1/extract` to get the list of lines
as CSV.

**Several accounts in one statement.** When a statement prints an opening balance for each
account, `accounts` lists them (opening and closing balance, the first transaction and how many)
and the balance checks are made account by account. A consolidated statement that separates its
accounts only by headings is not split: on two such public samples the transactions were read as
one list and the balance check fails.

**Transactions for an accounting system.** For a statement, add a profile to the same header:
`Accept: text/csv; profile=quickbooks-3` (Date, Description, Amount, money out negative),
`profile=quickbooks-4` (Date, Description, Credit, Debit), `profile=xero` (*Date, *Amount, Payee,
Description, Reference, Check Number; money out negative, Payee empty) or `profile=generic` (Date,
Description, Reference, Money out, Money in, Balance). The Xero layout is written from memory of
Xero's bank statement template and was not checked against a Xero account: if its import screen
shows other headings, map the columns there or use `generic`. The two QuickBooks layouts follow QuickBooks Online's
published format: dates as dd/mm/yyyy, empty cells in place of zeros, no thousands separators.
Xero, AutoCount and Bukku publish their column headers only inside a signed-in account, and SQL
Account maps columns by hand, so for those use `generic` and map the columns at import.

**A locked PDF.** Banks often send statements as password-protected PDFs. Send the password in the
form field `pdf_password`. It is used once, when the request arrives, to open the file; the file is
then handled without it, and the password is not stored with a queued job, logged or returned.
Without it, or with the wrong one, the answer is 422 `pdf_protected`.

**Word and Excel files.** A `.docx` or `.xlsx` is read from its own text, which is exact: nothing
is recognised from a picture. A Word document is one page (`"kind": "docx"`), with each table row
on a line of its own; each sheet of a workbook is a page (`"kind": "xlsx"`), its columns kept under
each other, dates as YYYY-MM-DD. Pages come back with `"source": "document"` and no line positions,
so `sources` cannot point at a box, and the statement reader, which works by position, does not
apply: a statement kept in Excel goes to the model. The old `.doc` and `.xls` formats, pictures
placed inside a document, headers, footers and footnotes are not read; a formula gives the value
saved with the file.

**Turned and tilted pages.** A page that is sideways or upside down is turned upright before
reading, and a page that leans (a scan fed in crooked, a photo taken at a slant of 1.5 to 40
degrees) is made level first. The page then carries `rotated`, how far it was turned clockwise: 90,
180 or 270, or a number in between for a tilted page (356.5 for a page that leaned 3.5 degrees),
and its positions are on the page as it was read. A picture on its side can be turned either way to
make its lines level, and each line is then read the right way round whichever way that was; the
turn taken is the one whose lines stand upright, so the page is not left on its head with its lines
in the wrong places (of 77 real photos lying on their side, 9 took the other turn after this
rule, none was named differently, and no reader had to turn a page over afterwards, where two had
to before). The words of a tilted page were read either way;
what straightening saves is the rows. Measured on 13 pages (12 scanned forms and a Jawi page)
tilted by 2 to 15 degrees either way: without it 4% to 41% of a page's rows of text came out as
the same rows as on the level page, with it 57% to 66%, and every page tilted by 4 degrees or more
was made level to within a degree. A level page is left alone (0 of 13 touched). It does not undo
perspective: a page photographed from the side, wider at one end than the other, stays so.

**Print under a hologram.** Where the text stands on a coloured ground and a line was read unsurely,
the picture is read once more in that colour alone, and each line keeps its surer reading. A card's
hologram lies over its print in colours; in the colour of the card itself (blue for an identity
card) it is as light as the card and the dark print stands clear. A real card's name read "...
KUNAR AR" in full colour and "... KUMAR AL" in blue. The second reading may add to a line, never
take from it: it must hold at least as many characters, be like the first, and be clearly surer;
where the two differ only in their spaces, the one with more is taken. A comma of the first
reading stays a comma where the second reads a full stop in its place (in one colour a small comma
loses its tail: "338,214.28" read "338.214.28", and more surely), and no space is put inside an
amount or a long code. On 154 real photos read a
second time, 64 changed in some line (most often a space regained: a name read "... BINAGAP"
became "... BIN AGAP"); none was named differently, no value read by position was lost, two were
gained, and no check that passed failed. A white page is read once. A page on a coloured ground
with an unsure line takes about twice as long. It is a second opinion, not a proof: on pages drawn
in small print (letters 14 to 20 dots high) on tinted paper it put right three or four characters
for each one it made wrong, and now and then set a space inside a word where a hologram dims a
letter.

**A stamp or a watermark across a page.** An app stamps its name across the photo of a card it
keeps, a clerk stamps a certificate, "for this use only" is written across a copy. Read as lines,
they are taken for values where they happen to stand (an app's "Registration" for a card's name).
A stamp's line is told by two things together: it stands off the direction the page's own lines
have at its place (by three degrees or more), and it is written in another ink than the page's
print, on the page's own ground. Either alone is the page's own: a serial number in red runs
level, a second paper under the first lies at an angle in black. Such a line carries
`"across": true`: it stays in the text, and the readers of the forms by position and the naming
leave it out (a table and a statement keep every line: an entry written by hand in a coloured pen
slopes as a stamp does).
Where the stamp runs into the print, the reader gives print and stamp as one line; the picture is
then read once more in the one mix of its colours in which the stamp's ink is as light as the
ground, and that reading is taken where the stamp's ink touches print: at the stamp only, and for
a line of the page only where it is clearly the better reading (surer by a margin, or the first
reading's letters without what the stamp added to them). Those lines carry `"under_stamp": true`.
A stamp that stands clear of all print is marked and nothing is read again. Print under a faint
stamp reads well; under solid ink it is gone where the ink was, so such a value may be wrong or
missing, which is what the card's `clear_of_stamp` check tells. Without a colour to go by (a
black stamp, a grey copy), a few lines that stand ten degrees or more off a page of level ones
are left out, as before. Writing by hand in a red or bright pen that slopes three degrees or more
is told as a stamp is: a signature is left out by the readers of the forms, and so would a value
written so be.

Each line is held against the direction of the page's own lines where it stands, not against one
slope: a page photographed from one side has lines that run towards one another, fourteen degrees
between the first line of a card and its last, and all of them are its own.

On 82 drawn cards under a faint watermark laid in many places, every value was right on 14 before
and on 39 now, and a wrong value came with every check passed on 32 before and on 2 now; under a
solid watermark (80 cards) on 26 and 37, and 43 and 12. Seven real cards read as before, the one
that carries a real watermark with its two lines marked and its check passed. Of 587 real pages
one has lines marked (print on a pack lying beside the paper). A first version of this step took
the second reading for every line it thought the ink touched; a second review showed it change a
9 into a 6 in an invoice's table under a "paid" stamp that touched nothing, which is why it now
works at the stamp only. Not covered: a stamp none of whose lines is read on its
own, each running into print along its whole length, is not seen as one; and the other readers by
position leave a stamp's lines out but do not yet say where one lay. An app that stamps its own
pictures does best to send the picture here before it is stamped, or to put the stamp clear of
the print.

**How well each value is backed.** `evidence` gives each top-level value a level: `high` (printed
in the text, on a line the reader was sure of, and the checks pass), `medium` (printed, but the
reader was unsure of the line, or it is a number and the sums do not work out), `low` (not printed:
the model made it up or changed it) or `unverified` (a date or code that is rewritten on purpose
and so not looked up). It is built from the lookups and checks, not from the model's opinion of
itself.

A small whole number proves little by being on the page: a seat count of 5 the model gave is not
backed by the 5 in an address, nor a year by every date of that year. So a whole number under 100
that the model gave is given a place (`sources`) only where it is printed as an amount ("10.00")
or stands alone on a line that names its field ("Seating Capacity : 5", "Tempat Duduk 5"), and a
year only where it stands alone, outside a date. Elsewhere it is reported as `unverified`, with
no place. A value a form's reader took from its place on the page is not affected. Two things a
model is known to borrow are left out altogether: a financier that is the schedule's own insurer
or policyholder, and seats on today's ownership certificate, which prints none.

**Where the file came from.** `file` gives the producer, creator and dates the file itself carries,
and `edited_with` when they name an editing program (Photoshop, an online PDF editor, …). This is a
hint to look closer, not proof either way: a clean file can be forged and an honest one can pass
through an editor.

**Signatures.** With `marks=true`, each page also lists `signatures`: where a handwritten signature
is and how sure the detector is. It does not say whose it is or whether it is genuine. It needs a
26 MB model (YOLOS-tiny, Apache-2.0), fetched once with `./scripts/get_models.sh`; `/health` shows
`"signatures": true` when it is in place. Measured on a public test set of 74 pages: 84% of the
signatures found, 73% of what it reported was a signature. A hit that is nearly square is
dropped, since a signature is wider than it is tall: that brought the pages wrongly flagged among
statements with a large diagonal watermark from 7 of 9 down to 2 of 9, for 83% of signatures found
and 79% of hits real. On 46 other pages without signatures (statements, receipts) it reported none.

**Tables with merged cells.** `type=table_grid` reads a table's structure from its picture with a
small model (SLANet-plus, Apache-2.0, fetched on first use): `cells` with `row`, `column`,
`rowspan`, `colspan` and `text`, the same as `html`, and a `grid` in which a spanning cell is
repeated wherever it reaches. On 100 tables of the PubTabNet benchmark the structure scored 0.94
(TEDS, structure only) and merged cells were found in 41 of the 46 tables that have them, at about
2 s a table. Those are clean, printed tables from scientific papers; scans and photos will do
worse, and the text in the cells is only as good as the reading. For a plain table with a totals
row, `type=table` is exact and checks itself.

**Tick boxes and stamps (experimental).** With `marks=true`, each page read from a picture lists
`checkboxes` (the text beside each box and whether it is `checked`) and `stamps` (patches of red,
blue or purple ink). They are found by shape and colour, were tried only on made-up forms, and a
coloured logo is reported as a stamp. Signatures are not detected.

**Corrections that stick.** When a text value was misread, tell the service once:

```bash
curl -s -X POST $BASE/v1/corrections -H "X-API-Key: $KEY" -H 'Content-Type: application/json' \
  -d '{"document_type": "invoice", "field": "supplier_name", "original": "ACME SUPPLlES", "corrected": "ACME SUPPLIES"}'
```

From then on the same misreading of that field in that kind of document is replaced for your key,
and the answer lists what was changed under `corrected_from_memory`. Text fields only: a wrong number
is never replaced from memory. `GET /v1/corrections` lists them, `DELETE /v1/corrections/{id}` forgets one.

**One document against another.** `POST /v1/match` takes fields you already extracted; nothing is
read or stored and no model is used.

- `{"compare": {"a": fields, "b": fields}}` sets an invoice against its purchase or delivery order:
  each line is `same`, `differs` (with which of quantity, unit price, amount) or only on one side,
  and the totals and parties are compared.
- `{"reconcile": {"statement": fields, "documents": [{"ref": "your id", "fields": fields}], "days": 7}}`
  finds the statement line that pays each document: the same amount, preferring a line that names
  the document's number or the other party. It lists the statement lines nothing claimed.

**Picture quality.** Every page that was read from a picture carries `quality`: `sharpness`,
`brightness` and `issues` (`blurry`, `dark`, `low_resolution`). Use it to ask for a better photo
before trusting the answer. The thresholds are first guesses.

**Your own fields.** For any other document, send `type=custom` and `fields`: the values to find.

```bash
curl -s -X POST $BASE/v1/extract -H "X-API-Key: $KEY" -F file=@cover-note.pdf -F type=custom \
  -F 'fields={"policy_number": "string", "expiry": "date", "sum_insured": {"type": "number", "description": "amount covered"}}'
```

`fields` is JSON as above (types `string`, `number`, `date`; a `description` helps the model), or
just names separated by commas (`policy_number,expiry_date`; a name containing `date` is a date).
Names are lower case letters, digits and `_`, at most 40 fields. There is nothing to add up, so
`checks` is empty and `checks_passed` is `null`; `not_found_in_text` still lists values the model
gave that are not printed.

An order list (the slip a restaurant prints for the kitchen, or lays on the table as an "Order
Check": items and quantities, no prices) gives `title`, `order_number`, `table`, `guests`, `date`,
`time`, `staff`, `service_type`, `store` and `items` (each with `quantity`, `name`, `short_name`,
`notes`). Its check `item_quantities` says whether every item has a quantity; `tick_boxes` fails
where some rows have a box and the box of another could not be read, and `item_names` where an item
was read from under a pen line drawn through its whole row, or where a row of the list holds print
that was not read, or was read only in part. There are no amounts to add up. A row the reader lost, or
a quantity it cannot know, always gives a failing check (or the slip goes to the model): never an
answer with every check passed.

It is read by where its lines stand, with no model asked (`read_by` is `labels`): the title, the
labelled values after it ("Table # 13C", "No. Meja: 5", "Guest # 2", "Date :29/11/2026", "Order Time
:19:57:32", "By : ...", "Store : ..."), and then the list, a quantity and an item on each row. A line under
an item is what was asked of it ("<NO PRAWN FLOSS>", "NO SUGAR"), given as `notes`, or the item
again under the kitchen's shorter name, given as `short_name`. Two labels read as one line ("Table:
12   Pax: 4") are two; a label with nothing after it ("Table #" on a take-away) stays empty and takes
no other label for its value. What stands above the title is mostly the seller's (a company's name,
its numbers) and is not the order's; only a table, the guests and a labelled order number printed
there in large type are kept. A number under the title is the order's.

**Not an item:** a line that is a date, a time or both, the month in words or in figures ("29 Nov
2026 19:57" gives `date` and `time`); the guests after their number ("4 PAX"); a count of the items
("No. of items: 2", "2 Items", "Total Qty: 6"); the till's last words ("END", "Total", "Thank
you", "Printed ..."); a line of figures alone (a time the reader misread as "72756"); a line whose
words are all words of the item above it (its short name, also when its dot was not read: "51
STEAMED RICE"); a row of decoration; a pen stroke the reader read as a sign ("ー") where a quantity
stands. A word of how the order is served ("TAKE AWAY", "BUNGKUS", "TAPAU") inside the list belongs
to the dish or to its remark; above the list, or set off on both sides as a line of its own ("**
Take Away **"), it is the order's `service_type`.

**When the slip goes to the model instead.** The reader answers only for a slip it follows line by
line; anything else is given up whole and read by the model, as a slip with no title or no list is.
That is: a file of more than one page (a bill with its slip, a slip that runs on: the file is not
named an order either); a paper with prices, or with a word only a bill prints (an amount with two
decimals, "RM 85", subtotal, deposit, balance, cash, SST, service charge, rounding); a list headed
with numbered rows, a column of prices or the quantity further along ("No  Item  Qty", "Item
Qty"), or whose rows end in a number; rows numbered 1, 2, 3 with a number after each name; a heading
inside the list ("--- DRINKS ---"); a line under an item that is no remark (a row of several pieces,
a row with its own square, a line standing where no remark stands, a line with a digit or a colon
and no mark of a remark: an item whose quantity was not read); above the first item, a line standing
where the names begin or a lone quantity standing where the quantities do (an item whose quantity was
not read, or a quantity whose name was not); remarks printed both marked and plain on one slip; an
item after the list has ended, or a sentence; a count of the items that
agrees with neither the number of items nor their quantities. `auto` takes a paper for an order list
when its title says so, or when it names a table or how it is served and prints no prices; a
paper titled "Order List", "Order Check", "Order Slip" or "Kitchen Order" that prints prices is not
named an order (it is the bill).

Four things on such a slip come from the picture itself. The quantity standing alone and the pen
stroke through a quantity are looked for inside the reader, on every picture of every paper,
wherever a column of quantities shows (two digits under each other, or under the quantity another
line was read with): they are in the lines and the plain text of `/v1/ocr` too, and change the text
of any paper with such a column (a quotation's "1 Air cond service" with a stroke through its 1 is
given without the 1). A row crossed off whole is read again only on a page that `/v1/extract` or
`/v1/analyse` (with `type=order` or `auto`) has recognised as an order slip it reads by position;
never in `/v1/ocr`, and never on an invoice, a receipt, a delivery order, a menu or any other paper,
whose text and fields stay as the reader gave them. The squares and `[ ]` are looked for only when the
page may be an order slip (`type=order`, or `auto` and the words say so) and a line starts with a digit
or is struck:

- **A quantity standing alone** in front of an item ("1   Siu Mai King") is often missed by the
  line finder. The place in front of each line is read on its own and the quantity put back.
- **A pen stroke through a quantity** (the kitchen crossing an item off): the line gets
  `"struck": true` and the item `"struck": true`. The digit under the stroke, whether the reader
  gave one through it or not, is told only by the digits printed clean on the same slip, compared
  with the stroke left out: at least two different digits must stand clean, the digit the reader
  gave (if any) must be one of them, one must fit clearly best, and then either the reader's own
  digit through the stroke (the one it gave, or the place read again with the pen painted out) must
  be that digit, or the fit must be so close that no other digit reaches it. A crossed 1 reads as a 2
  as readily as itself, and a crossed digit fits the nearest clean one well: a crossed 2 on a slip
  whose clean digits are 1 and 3 fits the 1 at 0.95 of a perfect fit. Where the slip does not tell
  it, the line also gets `"quantity_unsure": true` (its text keeps what the reader gave, if
  anything), the item keeps its place, struck, with `quantity` null, and `item_quantities` fails. So
  a crossed digit on a slip whose clean quantities are all 1 (or all 2) has no quantity, and neither
  has a crossed digit printed clean nowhere else on the slip (a crossed 2 among clean 1s and 3s, a
  crossed 4 among clean 1s and 2s). On a page recognised as an order slip only, a quantity the
  reader read run into the name ("2Stir-Fried Vege Sawi") is split off where it stands at the
  quantity column and is one digit; anywhere else the slip goes to the model. On any other paper
  ("3M Scotch Tape", "3Ply Tissue", "2x Teh Tarik") the text stays as the reader gave it. Where the
  reader gives a row in two pieces ("Stir-Fried Vege", "Sawi"), the quantity of the column goes to
  the first piece only.
- **A pen line through a whole row**, quantity and name: the reader reads nothing of such a row, or
  only a scrap of it ("awi" of "Stir-Fried Vege Sawi"). On a page recognised as an order slip,
  where the rows of the quantity column leave room with nothing read in it, and a long line of a pen
  of another colour than the print runs there over print, the pen is painted out and the row right
  of the quantity column read again (its lines get `"under_pen": true`); the quantity under the pen
  is told as any crossed one is. The item is given, struck, and a second check, `item_names`, fails:
  what lay under the pen is guessed, and whole words of the name may be lost or put in another
  order (NASI LEMAK AYAM came out as "NL AYAM"). Whatever the pen's colour (a navy ballpoint, or the
  print's own colour, which cannot be painted out), the first and the last row too: where the pitch
  of the quantity column shows a row's room holding print and nothing was read there, or a row holds
  a word or more of print beyond what was read, or a long straight line runs across the letters of a
  row that was read (a pen of the print's own colour through its middle, or a pen of any other colour
  anywhere on its letters: the reader reads such a row whole and may misread it, "Teh C" as "Tehre"),
  `item_names` fails ("row(s) of the list hold print that was not read, or a long line drawn through
  their letters"), whether or not the item could be read again; or the slip goes to the model where a
  name stands with no quantity. Above the first quantity and below the last this is looked for as far
  as the nearest line read there that holds a word (a scrap such as "J" the reader made of the pen is
  none), a few rows' room at most, and a scrap covers only its own box: two rows crossed off together
  at the top are not lost. A lost or crossed row never comes with every check passed.
- **The `[ ]` or the small square printed at the end of a row (or at its start):** each item gets
  `"ticked"` true or false (null when the slip prints no such box). A square is found by its outline,
  or by its inside where a pen ran over the outline; a stroke that cuts the inside counts however
  thin, and a tick that runs out over the edge or only touches the outline counts on a sharp
  picture. On a soft photo a tick that only touches the outline counts in a pen of another colour
  than the print, but not in a black one: a black touching tick on a photo as soft as a blur of 1.2
  or 1.5 pixels is not seen (`ticked` is false). The dark side of
  a shadow's edge and a fold through a square are no ink of a pen. Once squares show where the
  column stands, the same place at the end of every other row is looked at too, so a slip with
  every square ticked is read; one square on a slip with one item is read. A square or a tick the
  reader read as a sign ("□", "[√]", an X) is left out of the item's name. With `marks=true` the
  typed ones are also listed under `checkboxes` with `"kind": "brackets"`.

**How marks are joined to items.** By place, never by words: each square and each stroke is
joined to the line it stands beside, and each item to the lines of its own row, so the same dish on
two rows, or a name that begins with a number ("100 PLUS", "7 UP"), gets its own. The lines are put
in rows along the page's own slope, as the reader's boxes show it, so a photo read as it lies, a few
degrees off level, keeps the heading, the first item and its square on their rows. A square is
joined to the line by where that line meets the column of squares, not by the middle of its box
(on every picture; on a levelled one the two are the same). A tick in a pen of another colour that
touches the outline from outside and runs on from it counts on a soft photo too, where it and the
outline no longer make one piece of ink; the colour is what tells it, so a black one there does not
count. Where the model read the slip it names no places: each
item's line is then looked up by its name, top to bottom, each line used once, and an item whose
line has `"quantity_unsure"` is given no quantity there too.

**Statements are read as a table, not by the model.** The transactions are taken from where the words
sit on the page: a row starts with a date, its amounts are placed in the deposit, withdrawal or
balance column by their position, and following lines without a date are added to the description.
Which column is money out is taken from the headings (English or Malay) and proved against the
printed balances. This is exact and takes well under a second for a 20-page statement with a text
layer; a scanned statement takes as long as its OCR. The model is called once, for the account
details at the top of the first page. `read_by` is `"table"` for this, and `"model"` when the pages
do not look like a table of dated amounts and the model read everything (slow, and much less
reliable: look at the checks). `reference` is `null` in a table reading; references stay in the
description.

**How to use the answer.** A local model misreads more often than a cloud one, so the answer tells
you how far to trust it:

| Field | Meaning |
|---|---|
| `checks` | Arithmetic on what was extracted. Invoices and receipts: quantity × unit price against each amount, the lines against the subtotal, and subtotal + charges + tax against the total. Statements: every running balance, opening + credits − debits against closing, and the sum and number of debits and credits against the totals the statement prints. `passed` is `null` when the document does not print what the check needs |
| `checks_passed` | `true` only when every check that could run passed. Treat `false` or `null` as "a person should look" |
| `not_found_in_text` | Values the model gave that are not printed in the text, so it invented or altered them. Dates are not looked up, because they are rewritten to `YYYY-MM-DD` |
| `sources` | For each top-level value, the page and the box of the line it was found on |
| `model_calls` | 1 per invoice, plus 1 re-reading when a check fails (kept only if fewer checks fail; a re-reading that fails or has no time left leaves the first answer, with its failed check, as the answer). 1 for a statement read as a table; one per page plus re-readings when the model read it |
| `read_by` | `table` (a statement or a table, by position), `labels` (a form read by where its values stand: no model was asked) or `model` |
| `balance_columns_swapped` | Statement lines where debit and credit were exchanged because only that fits the printed balance |
| `truncated` | `true` when the text was longer than the model can take and the end was left out |

`GET /health` shows `"extraction": true` when the model server answers and the model is installed.
Without it `/v1/extract` answers 503 `extraction_unavailable` for what the model reads; plain
reading keeps working, and so do a table and the forms read by position (an identity card, a
licence, a road tax disc, a vehicle certificate, a permit, an inspection report, a motor insurance
schedule), which ask no model.

**Which forms the model reads.** The model is a fallback only. A form kind (`mykad`, a licence, a
road tax disc, a vehicle certificate, a permit, an inspection report, an insurance schedule, an
order slip) is read by position: the answer then says `"read_by": "labels"` and `"model_calls": 0`,
and no model was asked. Only where the position reader could not follow the page (glare, a shifted
column, text without places) does the model read it: `"read_by": "model"` with `model_calls` of 1
or more. `timings.model_ms` (below) is then the time it took.

**`model=never`.** Send `model=never` (a form field, or `"model": "never"` in JSON; the default is
`auto`) to keep the model out of the call altogether. A form is still read by position. A document
that only the model could read is refused with 422 `needs_model` ("this document could not be read
by position; send it again without model=never to let the model read it"), at once for a `type` the
model always reads (`invoice`, `driver_card` ...) and before any wait for the model's turn otherwise.
`/v1/analyse` takes it too and then gives `extract: {"status": "failed", "error": "needs_model",
"retryable": false}`, with `identify` whole. `/v1/jobs` takes it as `/v1/extract` does (the job then
fails with `needs_model`); with `split=true` each document that needed the model carries the error
on its own, as any document of the file that could not be read does. A bank or card statement
whose transactions are read by position (from its table) still needs the model for its header (the
account, the period, the balances), so it too is refused with `needs_model`. Any other value is refused
with 422 `bad_request`, and so is `model=never` with `engine=glm` or `vision`, which read the page
with a vision model.

**`timings`.** Every answer of `/v1/extract` and `/v1/analyse` says how long each step took, in
whole milliseconds:

```json
"timings": {"picture_ms": 2310, "fields_ms": 41, "model_ms": 0, "total_ms": 2366}
```

| Key | What it measures |
|---|---|
| `picture_ms` | Reading the picture or PDF: finding and reading the lines, the codes, and the guards on them |
| `fields_ms` | Turning the lines into fields (the reader by position, and the model where it was asked), whole |
| `model_ms` | The part of `fields_ms` spent with the language model, the wait for its turn (another request using it) included. 0 when `read_by` is `labels` |
| `total_ms` | The whole call on the server, the same as `duration_ms` |

`picture_ms + fields_ms` is at most `total_ms`; the rest is naming the document and putting the
answer together. A file of several documents (`split=true`) has one `timings` for the whole call.
With `type=table_grid` the whole reading of the table, its grid and cells included, is counted in
`picture_ms`, and `fields_ms` is 0.
In `/v1/analyse` it stands at the top level, next to `duration_ms`.

**A slow reading leaves one line in the log.** A sync `/v1/extract` or `/v1/analyse` that takes
longer than `OCR_SLOW_READ_SECONDS` (default 8; 0 turns it off) logs one warning:

```
slow read: route=/v1/extract type=mykad read_as=mykad read_by=model model_calls=1 pages=1 timings={'picture_ms': 2310, 'fields_ms': 6120, 'model_ms': 6090, 'total_ms': 8480}
```

It names the call, the type asked for (`expect` for `/v1/analyse`; `auto` when none was given),
what the document was read as and how, its model calls, its pages and its timings: never any text,
field value, file name or `external_ref`. A reading that ends in an error (the model too slow or
down, `needs_model` ...) leaves its line too, with the error code and the time it took, as far as
it got:

```
slow read: route=/v1/extract type=mykad error=extraction_timeout status=504 timings={'picture_ms': 2310, 'model_ms': 6000, 'total_ms': 8420}
```

In `/v1/analyse`, where a part that failed does not fail the call, the line ends with that part's
`error=` (for example `error=needs_model`).

### One call: what a document is, whether it is the one asked for, and what it says

For a slot in an app that takes one kind of paper ("your vehicle's grant"), `POST /v1/analyse`
reads the file once and answers three questions: what the document is, whether it is what you
asked your user for, and what it says. It replaces a reading, a look at its `document_type` and a
second call for the fields.

```bash
curl -s -X POST $BASE/v1/analyse -H "X-API-Key: $KEY" -F file=@grant.jpg -F expect=vehicle_registration
```

```json
{
  "want": ["identify", "extract"],
  "identify": {
    "type": "vehicle_registration", "label": "Vehicle registration card (VOC, geran)",
    "layout": "vehicle_ownership_certificate",
    "layout_label": "Vehicle ownership certificate (Sijil Pemilikan Kenderaan, VOC), on paper or as the MyJPJ app shows it",
    "named_by": "form", "page": 1, "reason": null,
    "expected": ["vehicle_registration"], "matches_expected": true, "also": []
  },
  "extract": {
    "status": "done", "read_as": "vehicle_registration", "read_by": "labels", "model_calls": 0,
    "fields": {"plate_number": "WXY1234", "chassis_number": "PM2B301S009912345", "owner_name": "AHMAD BIN ALI"},
    "checks": [{"name": "chassis_number", "passed": true, "detail": "'PM2B301S009912345' looks like 8 to 17 letters and digits"}],
    "checks_passed": true, "not_found_in_text": [], "evidence": {"plate_number": "high"}, "sources": {}
  },
  "engine": "pp-ocr", "kind": "image", "page_count": 1, "pages_read": 1,
  "pages": [{"page": 1, "width": 1100, "height": 1400, "source": "ocr", "confidence": 0.9902}],
  "codes": [], "einvoice": null, "duration_ms": 3736,
  "timings": {"picture_ms": 3650, "fields_ms": 38, "model_ms": 0, "total_ms": 3736},
  "duplicate_file_first_seen": null
}
```

(The paper is made up, and `fields`, `evidence` and `sources` are shortened.) `POST /v1/analyze` is
the same call. It takes a form or JSON with the file in base64, as the other calls do. In JSON a
number is taken as the text it would be in a form (`"pages": 2`); an option sent as an object, or
a list where one value is meant, is refused (422 `bad_request`). A hint (`document_name`, `side`)
is the exception: one this service cannot use is ignored, never refused.

| Field | Meaning |
|---|---|
| `expect` | The kinds the document should be, as `GET /v1/types` names them, at most 10: `expect=driving_licence,vocational_licence`, the field once for each kind, or a JSON list. Left out: nothing is expected |
| `want` | What to answer with: `identify` (always given), `extract` (the fields) and `read` (the text and lines, as `/v1/ocr` gives them). Sent as `expect` is. Left out: `identify,extract` |
| `pages`, `force_ocr`, `engine`, `marks`, `pdf_password`, `external_ref` | As on `/v1/ocr` |
| `detail`, `codes` | Shape the `read` part: `detail=text` leaves its lines out, `codes=true` lists each page's codes with the page |

`type`, `document_type`, `fields`, `split` and `include_text` belong to the other calls and are
refused here (422 `bad_request`) with what to send instead.

**What an app does with the answer.** Look at `identify.matches_expected` first:

| `matches_expected` | It means | What to do |
|---|---|---|
| `true` | One of the first three pages is one of the kinds expected, by its form or its heading; or the text uses that kind's words | Take `extract.fields` |
| `false` | The first page says, by its form or its heading, that it is another paper, and that leaves none of the expected kinds open: `identify.type` and `identify.label` name it | Tell the user which paper this is and ask for the right one. Its fields were not read (`extract.status` is `skipped`, reason `not_expected`) and no model was asked, so the answer is quick |
| `null` | The document does not say what it is, what it says does not settle it, or nothing was expected | Not confirmed, which is not the same as wrong. With `identify.reason` `no_text` nothing could be read: ask for a better picture. Otherwise the fields were still read as the kind you expected (`extract.read_as`): have a person look, or ask again |

`false` is kept for what a page says of itself in so many words. A form's own layout always
settles it. A heading settles it unless the expected kind can carry that heading: a shop's till
receipt is headed "TAX INVOICE" as often as not, the receipt for a road tax is the paper JPJ gives
for one, a card's statement is headed as a bank's is, and a page that uses two of the expected
kind's own words under another heading is left open. All of those answer `null`. Only the first
page that has text can say a document is something else: a copy of an identity card behind a
certificate does not make the file a wrong upload.

**How a document is named.** `identify` is worked out from the pages alone, before any field is
read and without the model: it is the same whatever else you ask for, and the same with the model
running or not. `named_by` says how the name is known, strongest first:

- `form`: the page is that form by the kind's own test, its heading standing as a heading over
  what the form prints (the forms read by position: a MyKad, the licences, the road tax, the
  vehicle certificate, the permit, the inspection papers, a motor insurance schedule). This says
  that the page shows that form's layout. It does not say that the paper is genuine;
- `heading`: the title the page carries as a title (an invoice, a receipt, a payslip, a bank
  statement ...);
- `words`: no page says what it is in a title, and the text uses that kind's words (three of them
  at least), or the page is known by what it prints: a sales paper by its own number ("Invoice
  No: INV-17"), a bank's statement by its marks (a statement period, an opening and a closing
  balance). Nothing else was checked. A name by words can show that a document is what you
  expect, and is never taken as proof that it is not: a paper that uses another kind's words
  answers `null`.

Words never name a kind that is found by its form. That holds for a file that carries its text
without places too (a Word file, a typed PDF): a licence typed out is not confirmed as the card
(`null`), and is read all the same on your word. A few kinds whose other words are those of
their subject are named only where their own name stands as a line of the page: `driver_card`
("Kad Pemandu") and `certificate` ("Sijil Kehadiran", "Certificate of Attendance", "Laporan
Pemeriksaan Kesihatan", "Sijil Kelakuan Baik" and the like). A notice to e-hailing drivers, a
sick note and a letter about a course use their words and are neither.

The first of the first three pages that names an expected kind names the file, so the paper may
come behind a cover page (`page` says which page it was, and `also` lists what the other pages
are), and the fields are read from that page. `layout` and `layout_label` say which version of
the kind it is, where the page shows one. What a reader makes of a page it was told to read is
never evidence of what the page is.

`GET /v1/types` gives for every kind `identified_by`: the ways it can be found. It is `["form"]`
for the nine kinds read by position, `["heading", "words"]` for the sales papers and
`bank_statement`, `["heading"]` for `payslip`, `["form", "heading"]` for `order` (an order slip by
its form, an order list by its heading), `["words"]` for the rest of the
catalogue, and empty for five. **A kind whose `identified_by` is empty can never be confirmed:**
`matches_expected` is `null` or `false` for it, never `true`. That is `card_statement`,
`ewallet_statement`, `supplier_statement`, `contract` and `business_card` today.

**The fields.** `extract` is always an object when the fields were asked for, and its `status` says
what became of them:

| `status` | Holds | When |
|---|---|---|
| `done` | `read_as`, `read_by`, `fields`, `checks`, `checks_passed`, `not_found_in_text`, `evidence`, `sources`, `model_calls` and the rest, as `/v1/extract` gives them | The fields were read. `read_as` is the kind they were read as; only `identify` says what the document is |
| `skipped` | `reason`: `not_expected` or `cannot_tell_which` | The document says it is another kind than expected; or several kinds were expected and nothing shows which this is |
| `failed` | `error`, `message`, `retryable` | Nothing to read (`no_text`), the model was down, busy or too slow, or the document needed the model and `model=never` was sent (`needs_model`). `retryable` true: the same request may work later |

With nothing expected the file is read as `/v1/extract` reads one with `type=auto`. With one kind
expected it is read as that kind. With several it is read as the one it was found to be; else as
the only one of them whose reader can read it; else as the one whose words it uses most (three at
least, and more than any other's); else it is `skipped` with `cannot_tell_which`. The choice never
hangs on the order the kinds were sent in. A part that cannot
be had never fails the call: the answer comes within about 80 seconds (`OCR_ANALYSE_SECONDS`) with
`identify` whole and the part marked `failed`. A form read by position needs no model and is
answered in the time of its reading.

**`expect`, `type` and `document_type` are three different things.**

| Option | Call | What it does |
|---|---|---|
| `expect` | `/v1/analyse` | Says what the document should be. The service checks it and refuses to read another paper as that kind |
| `type` | `/v1/extract`, `/v1/jobs` | Says how to read the file, whatever it is. Nothing is checked: a paper sent with `type=road_tax` is read as a road tax. Use it to read a paper on your own word |
| `document_type` | `/v1/ocr` | A hint from get.ekyc that makes a card's reading faster. It asks for no fields and changes no answer |

A file longer than this server reads at once (`OCR_SYNC_MAX_PAGES`) is read on its first pages:
`pages_read` of `page_count`. Send `pages` to choose others. Nothing that is read is stored: one
line goes in the record of documents read, under what the document was found to be (never what was
expected or what it was read as), and the file is kept encrypted for the owner, 7 days at most (see
Copies of files for audit). A call whose fields were asked for and could not be had counts as a failed
request in the usage figures.

From Deno or Node with `sdk/get_ocr.ts`:

```ts
const a = await ocr.analyse(photo, { expect: ["vehicle_registration"], externalRef: "driver-17/grant" });
if (a.identify.matches_expected === false) {
  // "This looks like a " + a.identify.label + ". Please upload your vehicle's grant."
} else if (a.extract?.status === "done") {
  // a.extract.fields; with matches_expected null it is not confirmed: have a person look
} else if (a.extract?.status === "failed" && a.extract.retryable) {
  // the model was busy: keep the picture and call again later
}
```

### Authenticity check: signs that a document picture was altered

`POST /v1/authenticity/check` looks for signs that a driver's document picture, vehicle photo or PDF
was altered, with classical image forensics that run on this server only (no outside service, no
model fetched at request time). It is meant to run in shadow mode first: `clear` says that nothing
was found, never that the document is genuine.

```bash
curl -H "X-API-Key: $KEY" -F file=@licence.jpg -F document_type=driving_licence -F side=front \
     https://ocr.example.com/v1/authenticity/check
```

- `file`: the bytes exactly as the driver uploaded them (JPEG, PNG, HEIC, WebP or PDF), up to the
  service's upload limit, and never less than 15 MB for this call. `input_sha256` in the answer is the
  SHA-256 of exactly these bytes. `pdf_password` is refused here: a protected PDF is `unsupported_file`.
- `document_type` (optional): `mykad`, `passport`, `driving_licence`, `vocational_licence`,
  `vehicle_registration`, `road_tax`, `motor_insurance`, `driver_permit`, `driver_card`,
  `vehicle_inspection`, `ssm_certificate`, `bank_letter`, `authorisation_letter`, `certificate`,
  `vehicle_photo`, `other`. Any other value: 422 `bad_request`.
- `side` (optional): `front`, `back`, `page-N`, `photo-front`, `photo-back`, `photo-left`,
  `photo-right`. Any other value: 422 `bad_request`.
- An empty `document_type` or `side` (a form field sent with no value, as many HTTP clients do for
  an unset one) is taken as not sent, not refused. Values are exact: `MyKad` is a 422.

```json
{
  "schema_version": "1",
  "check_id": "auth_7b1e9d0c3a5f4b2e8d6c4a2b0e9f8d71",
  "input_sha256": "<hex>",
  "status": "suspicious",
  "recommended_action": "resubmit",
  "reasons": [{"code": "copy_move", "severity": "high", "page": 1}],
  "checks": [{"name": "copy_move", "result": "flag", "score": 1.0, "page": 1}, "... one per check and page"],
  "model_versions": {"copy_move": "orb-noise-1", "...": "..."},
  "policy_version": "2026-12-06.3"
}
```

Examples of each status (made-up values) are in `sdk/fixtures/authenticity_*.json`; the TypeScript
client has `authenticityCheck(file, {documentType, side})`, which throws on an unknown `schema_version`.

**The status.** Any high-severity reason: `suspicious`, action `resubmit`. Otherwise `inconclusive`:
`unsupported_file` (action `review`), `low_quality` (action `resubmit`: the driver retakes it), a
check that failed with an error (`review`), or a temporary problem such as running out of time or
memory (`retry`). Otherwise `clear`, action `continue`. `suspicious` comes only from signs of
alteration (`copy_move`, `recompressed_regions`, `splice`). `screen_capture` (a screenshot, MyJPJ
or not, or a photo of a screen) and `metadata_inconsistent` are informational, severity `low`, and
never change the status on their own: when they are the only reasons the answer is `clear` /
`continue` (the owner's decision). What a photo of a screen does is one constant,
`PHOTO_OF_SCREEN_STATUS` in `app/authenticity.py` (`clear` now; `inconclusive` would make it
`review` with severity `medium`, `suspicious` would send the driver to resubmit).

| Code | Severity | What it means |
|---|---|---|
| `copy_move` | high | A region of the picture copied elsewhere in it: keypoints (ORB) that match other keypoints under one move, over a region of some size, **confirmed by the copy carrying the same camera noise as its source**. A word, crest or table row printed twice matches in shape but each print has its own noise, so it is not flagged; a picture with no noise at all (a screenshot, a drawn page) is never flagged. |
| `recompressed_regions` | high | JPEG only, and only a file as a camera saved it (its EXIF names the camera or the exposure); once a messaging app, the phone's editor or a scanner app has re-saved it, an honest re-save looks like a pasted region, and the check is `skip`. On the owner's real papers, nearly all forwarded through a messaging app, judging those gave about one false "suspicious" in 24. When judged: one compact region carries the 8x8 block grid of another JPEG compression, at another offset than the file's own, that the rest of the picture does not have (a patch pasted in from another JPEG). A crop and a re-save of the whole picture leaves the earlier grid everywhere and is not flagged; neither are text edges (each tile is judged by its median run). A grid one pixel off the file's own (offset 1 or 7) counts only when the same place shows a foreign grid both across and down: one way only, it is the file's own compression on lines of print (a card photo cropped by a pixel and re-saved, or re-saved at quality 70, showed it over its text). |
| `splice` | high | Only where clear: a region already flagged by one of the two above whose noise level differs from the ring around it by 2 times or more. Never given alone. |
| `screen_capture` | low | Informational: a photo of a screen (a sharp colour moire wave over the whole picture), or a phone screenshot (a phone screen's width and shape, a flat status bar, no camera EXIF) that is not the MyJPJ app's. A screenshot of the MyJPJ app (e-VOC, licence) passes; it is told by reading the screenshot once with this service's own reader, only for a picture shaped like a screenshot. |
| `metadata_inconsistent` | low | Informational: an image editor named in EXIF Software, XMP or a PDF's producer, a picture taken after it was last changed or dated in the future, a PDF modified before it was made, or an EXIF thumbnail that shows another picture. Phone camera apps and screenshots are normal. |
| `low_quality` | medium | Shortest side under 400 pixels (320 for `vehicle_photo`), or too blurred (variance of the Laplacian under 20 on a copy 1000 pixels long). Set on the owner's real papers: no paper the readers read in full scored under these, and most they could not read did. The pixel checks are not run on such a picture. |
| `unsupported_file` | medium | Not an image or PDF this service can open, or a protected PDF. |
| `ai_generated`, `ai_edited`, `text_altered` | - | **Not judged yet.** The checks are listed with result `skip` and score 0, and never give a reason; they will be turned on when shadow data shows they are accurate. |

**Scores.** Each check's `score` is between 0 and 1 and is 0.5 at its threshold (higher is stronger
evidence, or for `low_quality` a worse picture); a flag needs the check's own rules, not only the
score. Every threshold is a named constant at the top of `app/authenticity.py`.

**Large pictures.** Pictures are checked at up to 25 M pixels (`MAX_PIXELS`: a 24 MP photo whole). A
larger JPEG is decoded straight at a half, a quarter or an eighth of its size (quick, and small in
memory); its pixels are then no longer its own 8x8 blocks, so `recompressed_regions` is `skip` for it.
Any other picture over 25 M pixels, and a JPEG over 160 M pixels, is `unsupported_file`. An EXIF
thumbnail is compared with the picture only when it is at most 640 pixels a side (cameras write about
160): a larger one is not decoded at all.

**PDFs** are rendered page by page as `/v1/ocr` renders them (200 dpi) and up to the pages a sync call
reads (`OCR_SYNC_MAX_PAGES`, 5 by default); each check is listed for each page, and each reason
carries its page. A page with a real text layer (born digital) is no camera picture: its pixel checks
are `skip`, and only the file's metadata is checked. `recompressed_regions` is `skip` on PDF pages (the
render has no JPEG grid of its own).

**Calibration.** On made-up pictures generated by the tests (`tests/authenticity_synth.py`): a page with
text, a fine guilloche background, the same crest twice and a table of repeated words; phone-photo-like
noise, tilt, uneven light and blur; the benign edits (crop, 90 and 3 degree rotation, resizing,
brightness, contrast, phone-style HDR, one re-save at 85, a q70 photo cropped and re-saved, PNG, a
vehicle photo with a tiled wall) and each forgery, at 1200x1600 (12 seeds) and 3000x4000: no benign
picture was flagged. Also clear: a phone-pipeline photo (Bayer demosaic, denoising, sharpening) of a
small card on a plain table, cropped by 1 to 7 pixels and re-saved at 85, cropped to the card and
re-saved at 90, or re-saved at the same size at 70 or 80 (WhatsApp-style), at 1600x1200 and
4000x3000. Caught: a copied region of textured content such as a block of the page with its print
and guilloche (all seeds), a pasted patch from a JPEG saved at quality 50, 60 or 70 (not 80: too
close to the final 90 to tell), a colour-moire screen photo, tiny and blurred pictures, editor EXIF
and a stale thumbnail.

**On real papers.** Over 689 real papers of drivers (counted privately, nothing kept): 675 clear, 14 inconclusive (`low_quality`), none suspicious; median 0.2 s a picture.

**Known misses** (it gives up rather than guess): a single line of text copied onto another field
(the matched keypoints span only the line's height, and a text line holds almost no flat paper on
which the copy's noise could be confirmed); a low-texture block (a smooth portrait) copied within the
picture (too few keypoints); a pasted patch whose grid is one pixel off the picture's own one way and
aligned the other (shifted by 0 and 1 pixels), and sometimes one off both ways; any forgery that was
then resized (a WhatsApp-style resize to 1600 pixels hides a pasted patch: the grids are gone), or
re-saved close to its last quality. These are synthetic pictures: shadow mode is how the thresholds
meet real ones.

**Time per page** (this server's test machine, 4 CPUs, 2 threads for the maths): a 3000x4000 JPEG
photo about 0.7 s (about 0.3 GB at its peak), a 1200x1600 JPEG about 0.24 s, a 6000x4000 (24 MP) JPEG
about 1.3 s (0.6 GB), an 8000x6000 (48 MP) JPEG about 0.35 s (decoded at half size), a scanned PDF page
about 0.22 s, a born-digital PDF page about 1 ms. A screenshot read for the MyJPJ test about 1.3 s (one OCR reading).

**What is kept.** Nothing read from the picture. One line in the usage counts (kind
`authcheck`) and one in the table `authenticity_checks`: the check id, the client, the time, the
file's SHA-256, the `document_type` and `side` sent, the status, the reason codes, the policy version
and the time taken. Its lines are removed with the record of documents read (`OCR_RECORD_DAYS`).
A copy of the file itself is kept encrypted for the owner, 7 days at most (see Copies of files for
audit below); the console's Authenticity checks tab lists the lines with a View link.

### Copies of files for audit (7 days at most)

So that the owner can see the picture behind each line of the console's record (a line that says
"Not recognised" says nothing of what was sent), the file behind every line of the record of
documents read (`POST /v1/ocr`, `/v1/extract`, `/v1/analyse`, and a job when its line is written) and
behind every `POST /v1/authenticity/check` is kept, exactly as it was received (for a check, its
SHA-256 is the `input_sha256` in the answer), for a few days, then destroyed. One exception: a PDF
sent with `pdf_password` is kept as it was opened, without its password (the password is never
kept, so a locked copy could not be looked at), and its SHA-256 is then that of the opened file.
`/v1/searchable`, `/v1/match` and a reading tried in the console keep nothing.

| Setting | Default | |
|---|---|---|
| `OCR_AUDIT_COPY_DAYS` | `7` | how long a copy is kept. **7 at most**: a larger value is taken as 7. `0` keeps none, and destroys any left at the next housekeeping |
| `OCR_AUDIT_COPY_MAX_GB` | `5` | beyond this the oldest copies are destroyed first |

- **Where.** Encrypted with `OCR_STORAGE_KEY` (AES-256-GCM, as a queued file is) at
  `<data folder>/audit/<sha256>.bin`: one file per distinct content, shared by every line that refers
  to it (the same picture sent twice is one file, two lines). The table `audit_copies` says which
  line refers to which file, its size, its kind (by its first bytes: JPEG, PNG, HEIC, WebP, PDF, or
  other) and when it is destroyed. Everything stays on this machine.
- **Destroyed.** Housekeeping (at start and every 10 minutes) destroys a copy when its time is up, any
  copy older than 7 days whatever the setting says, any copy or file dated more than 10 minutes ahead
  of the clock (written while the Mac's clock was fast, so setting it right never keeps one longer),
  files no line refers to, and the copy of a line that is removed (`DELETE /v1/documents/{id}`,
  deleting a job, `OCR_RECORD_DAYS`): a removed line's copy goes at once, the rest within 10 minutes.
- **Never in a backup.** `scripts/backup.sh` copies the database and queued files only, never
  `audit/`. A restored database may hold rows of copies whose files are gone: the console shows
  "copy gone".
- **Who sees them.** The console only, never an API client: the owner's token and console users with
  the role `admin`, not `viewer`s (they are people's documents). The Documents and Authenticity
  checks tabs show "View" (opens in a new tab) and "until <date>" on lines with a copy, and "Destroy"
  to destroy one early. `GET /admin/documents/{id}/copy` and `GET /admin/authenticity/{check_id}/copy`
  answer the file with `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` and a
  Content-Security-Policy that runs no script; a JPEG, PNG, WebP or PDF is shown inline, a HEIC photo
  as a JPEG made from it (the copy stays as it was), anything else (an SVG, an HTML page) only as a
  download of `application/octet-stream`. `DELETE` on the same address destroys it early. Every view
  and every early destruction is written to the console's activity log (who, when, which line), never
  the content.
- **How many.** The console shows the number of files kept and their total size (`GET /admin/api/stats`,
  `audit_copies`), no names.
- Keeping a copy never fails or holds up a call: anything that goes wrong is logged as a warning
  (without content) and the call goes on.

### Queue a long PDF

```bash
curl -s -X POST $BASE/v1/jobs -H "X-API-Key: $KEY" -F file=@contract.pdf -F external_ref=doc-1042
```

The answer (HTTP 202) has the job `id` and `status: "queued"`. `external_ref` is your own id.
Then wait for the webhook, or poll:

```bash
curl -s $BASE/v1/jobs/$ID -H "X-API-Key: $KEY"
```

`status` goes `queued`, `processing`, then `completed` (with `result`, shaped like the answer of
`/v1/ocr`) or `failed` (with `error` and `error_message`). Other calls:
`GET /v1/jobs?status=…&external_ref=…` and `DELETE /v1/jobs/{id}`.

### Webhook

If the client has a webhook URL, this is POSTed to it when a job ends (3 attempts):

```json
{"event":"ocr.completed","id":"job_…","external_ref":"doc-1042","status":"completed",
 "pages":12,"error":null,"completed_at":"2026-11-24T09:18:30Z"}
```

It never carries the text: fetch that with `GET /v1/jobs/{id}`. Verify the call before trusting it:
`X-OCR-Signature` must equal `"sha256=" + HMAC_SHA256(webhook_secret, X-OCR-Timestamp + "." + raw_body)`,
and the timestamp should be recent.

```python
import hashlib, hmac, time

def is_valid(secret: str, timestamp: str, raw_body: bytes, signature: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature) and abs(time.time() - int(timestamp)) < 300
```

### Errors

Every error is `{"error": "<code>", "message": "<text>"}`.

| HTTP | `error` | When |
|---|---|---|
| 401 | `unauthorized` | Missing, wrong or revoked key |
| 413 | `too_large` | File over `OCR_MAX_UPLOAD_MB`, or an image with too many pixels |
| 415 | `unsupported_format` | Not an image or PDF this service reads |
| 422 | `bad_file`, `pdf_protected` | Damaged or password-protected PDF |
| 422 | `too_many_pages` | More pages than the limit; use `pages` or `/v1/jobs` |
| 422 | `bad_pages`, `bad_detail`, `bad_request` | A field is wrong |
| 422 | `bad_expect`, `bad_want` | `/v1/analyse`: `expect` names something that is no kind in `GET /v1/types` (or more than 10 kinds), or `want` holds something other than `identify`, `read`, `extract` |
| 429 | `queue_full` | Too many jobs waiting |
| 422 | `bad_type`, `no_text` | Unknown `type`, or a document with no readable text to extract from |
| 422 | `needs_model` | `model=never` was sent and the document could not be read by position |
| 502, 504 | `extraction_failed`, `extraction_timeout` | The model gave no usable answer, or took too long |
| 503 | `engine_unavailable` | The OCR engine did not load on the server |
| 503 | `extraction_unavailable` | The model server is not running, or the model is not installed |

`GET /health` needs no key. Send `X-API-Key` with it to check that a key works (401 if not). Its
`"service": "get.ocr"` says which service answered.

Keep the app working when this service is off, as get-ride's `docs/NAS.md` asks of anything on
the NAS: treat a failed call as "no text yet", not as a blocker.

## Security and privacy

- `POST /v1/ocr`, `POST /v1/extract` and `POST /v1/analyse` keep no text: it exists only in memory during the
  request. The file is kept as an encrypted copy for the owner, 7 days at most (`OCR_AUDIT_COPY_DAYS`, 0 keeps
  none), then destroyed, and never put in a backup: see Copies of files for audit. A PDF's password is used once
  to open the file and is passed on to nothing.
- The record of documents read holds, per document, the time, the client, how it was read, the pages, the kind and
  your `external_ref` if you sent one. No file name, no text. It is not encrypted. A line stays until it is removed
  (`DELETE /v1/documents/{id}`, or with its job), or for `OCR_RECORD_DAYS` days when that is set.
- A queued file is encrypted on disk (AES-256-GCM) and deleted as soon as it has been read. Job
  results are encrypted in the database and deleted after `OCR_RETENTION_DAYS` (default 7), or
  at once with `DELETE /v1/jobs/{id}`.
- Field extraction uses a model on the same machine. `OCR_LLM_ALLOW_REMOTE=false` (the default) stops the
  server from starting if the model address is not local.
- **Back up `OCR_STORAGE_KEY` separately from the data folder.** Without it stored results are unreadable.
- API keys are stored hashed and shown once. A client sees only its own jobs.
- The console and `/admin/api` show usage counts and job status, never the text of a client's job.
- Usage records hold counts only: pages, bytes, time. No file names, no text.
- The Docker container runs as a non-root user with a read-only filesystem and no capabilities.

## Limits you should know

- **Printed text.** Handwriting is read poorly. Accuracy depends on the scan or photo: keep it sharp
  and evenly lit.
- **Scripts.** The standard reader reads Latin script and Chinese. Printed Jawi, Arabic, Tamil and
  Thai are read with `engine=jawi`, `arabic`, `tamil` or `thai` (see the next two points).
- **Arabic, Tamil and Thai, measured** (share of characters wrong):

  | | 160 rendered lines, 4 typefaces | 8 pages mixed with Latin lines | A set made by others |
  |---|---|---|---|
  | Arabic | 3.6% | 4.2%, 96 of 96 lines found | 3.8% on 60 long printed lines (PATS) |
  | Tamil | 0.8% | 0.6%, 96 of 96 | 1.1% on 50 benchmark lines read directly, 7.2% through the line finder |
  | Thai | 0.4% | 0.8%, 95 of 96 | 17% to 35% on 104 small real-world snippets |

  The Latin lines on those pages came out unchanged, and on 25 scanned English forms (1,289
  lines) no line was taken for any of the three scripts. **Thai on real pictures is poor**: only
  rendered Thai read well; small low-resolution snippets and Thai numerals did not. Printed text
  typefaces only: calligraphic Arabic and handwriting in these scripts were not tried. A single
  Western digit inside an Arabic line can be lost. Turned pages were tried on one made page per
  script only. The searchable PDF carries the text of all four scripts (a font of 20 to 55 KB
  is put into the file for each script used). Speed was not measured on the mini.
- **Finding the script, measured.** With `engine=detect`: 12 of 12 made Jawi pages, 4 of 4 real
  Jawi newspaper pages, 8 of 8 Arabic, 8 of 8 Tamil and 8 of 8 Thai pages were read as their own
  script, and 30 of 30 scanned English forms were left exactly as the standard reader gives them.
  Jawi and Arabic are told apart by the six letters only Jawi has, so a short Jawi text without
  any of them is taken for Arabic. A page in two of these scripts is read as one of them. It costs
  time: 3 to 8 seconds a made page here against 1 to 2 for the standard reader.
- **Handwriting and hard photos, measured.** Two public English sets, 30 lines each, read as
  single cropped lines (share of characters wrong):

  | | Neat scanned handwriting (IAM) | Photos of everyday handwriting (GNHK), the 16 valid lines |
  |---|---|---|
  | Present reader | 14.6% | 19% |
  | TrOCR small / base (MIT) | 7.0% / 5.5%, on the set it was trained on | not re-measured |
  | GET.ocr Vision (`engine=vision`; the model is MiniCPM-OCR 1.0) | 2.8% | 6% |

  An earlier version of this list gave 51% for the present reader on GNHK, and worse for the
  others. That test set was faulty: of its 30 crops, 14 were strips cut across pages lying on
  their side, or solid black, or held two lines where the label has one. The 16 lines above are
  the upright single lines, picked after the results were seen, so they show a direction and
  not a measurement to rely on. On the one real photo tried (an order slip, the whole photo, no
  cropping) GET.ocr Vision gave every line right, the two quantities under a pen stroke included.
  **Not measured:** its speed on the Mac mini (on a 4-core CPU with no graphics acceleration it
  took 17 to 23 seconds a line and about a minute for the slip, which says little about the
  Mac); Malay, which its makers do not claim (Chinese and English only); the model through
  Ollama, which is how the Mac will run it (here it ran through llama.cpp, the engine inside
  Ollama); `seal` and `chart`; field extraction from its text. GLM-OCR (`engine=glm`) is still
  untested.
- **Jawi, measured.** The model was trained by its authors on newspaper print of the 1930s to
  1960s; they report 3.7% of characters wrong on their own held-out lines. No transcribed real
  Jawi page could be found to check that here. What was measured, on lines and pages made from
  240 modern news sentences in eight typefaces:
  - *Single lines:* 10% of characters wrong over all eight typefaces, the same as the original
    model run through its own software. It depends on the typeface: 2% to 9% in the six text
    typefaces (5% together), 13% in a Kufi face and 36% in a rounded poster face. 85% of the six
    letters only Jawi has (چ ڠ ڤ ݢ ڽ ۏ) came out right; ڠ read as ڤ is the commonest mistake.
  - *Whole pages* (12 pages, 16 Jawi lines among 6 lines in Latin letters, text typefaces): 190 of
    192 Jawi lines found and read with 1.5% of characters wrong; the lines in Latin letters came
    out exactly as without the option. (Lower than the single lines because these sentences have
    no Latin words in them.)
  - *Ordinary documents read with the option on* (50 scanned English forms, 2,582 lines; the
    rules were set on the first 25): 4 lines wrongly taken for Jawi, 1 in the first 25 and 3 in
    the second. It was 2 before lines that mix Jawi with Latin names were recognised.
  - *Turned pages:* all 48 of the made pages (upright, upside down, both sides) and all 8 real
    newspaper pages turned on their head came out upright.
  - *Real newspaper pages* (8 from the public jawi-layout-v1 set): read as Jawi with an average
    confidence of 0.83 to 0.97 a page. There is no transcription to count mistakes against.
  - *Latin words inside a Jawi line.* The Jawi model knows only some capital letters, so each
    word it read in Latin letters, or was unsure of, is read again by the standard reader and
    taken when that reader is sure. On the 36 test lines in text typefaces that hold Latin words
    (names, "RM2", web addresses), 34 of 59 such words now come out exactly, from none before, and
    the characters wrong on those lines fell from 18.6% to 11.1%. Lines without Latin words read
    as before (1.6%). So about four Latin words in ten inside a Jawi line are still wrong.
  - *Searchable PDF.* With `engine=jawi` the Jawi lines are carried in the PDF (a 55 KB font is
    put into the file for them) and are found by a search for the word as typed; checked with two
    PDF text extractors.
  - **Not read:** handwritten Jawi. No model for it could be built in: the only one found is a
    9 GB vision model with no licence stated, and no transcribed handwriting was found to test
    with. Arabic vowel marks. Decorative and poster typefaces read badly. Whether "kg 250" on the
    paper was typed "250 kg" cannot be told from the paper and is left as printed. Field
    extraction from Jawi text by the language model has not been tried.
- **Rotated pages.** See "Turned and tilted pages". A page leaning by more than 40 degrees and
  less than a quarter turn is not handled, nor is perspective. After straightening, about a third
  of the rows still differ from the level page's: the picture is resampled once more.
- **How good the model is.** On the Mac mini `qwen2.5:7b` answers in 30 to 40 seconds per call. It
  could not copy a dense statement table (wrong balances, invented values), which is why statements
  are now read as a table by code. Invoices and receipts are still read by the model and have not
  been tried on real documents: compare with the originals before relying on it. The checks catch
  wrong amounts; they cannot catch a wrong supplier name or date that is printed somewhere on the page.
- **Photos.** A photo with a shadow or uneven light is evened out before reading (`OCR_EVEN_LIGHTING`,
  on by default; evenly lit pictures and scans are left as they are). This and the detection
  setting for small lone characters were tuned on a single photo of an order list, where they
  recovered a quantity that was missed in the shadow. Other photos are untested.
- **Order lists** are read by position on the two builds seen so far (a kitchen's "Order List" and a table's
  "Order Check", one real photo of each); a slip of another build goes to the model, which has only been run
  against a stand-in, not the real model. Everything after the first version (what is no item, when a slip
  is given up, labels above the title, squares found by their inside, the join by place, rows along the
  slope, how a crossed digit is told, a row crossed off whole read again, a tick touching its square on a
  soft photo) was tried on made-up pictures only: drawn slips of both builds through the service, and
  lines built by hand, upright, turned by 2, 4, 6 and 8 degrees either way, at half size, blurred, as
  JPEG, with a shadow and a fold. The real photo of each build was not looked at again. The one real order
  check has every square empty, so a real tick has not been read. The quantities, pen strokes and `[ ]`
  were built on one real photo of a slip (4 missing quantities put back, 2 strokes and 5 empty brackets
  found) and a made-up one. On 52 other documents (50 scanned forms, a card statement, a receipt; 2,794
  lines) no line changed with the first version; the later steps were not run on them. Limits: a tick
  drawn wholly beside its square, not touching it, is not seen (`ticked` is false): a mark beside a square
  may be the row's or a neighbour's, or no tick at all, and is left to your app or a person; the reader
  may read such a mark as a letter and add it to the item's name ("NASI LEMAK AYAM KARI L"). A pen of the
  print's own colour is seen as a stroke only where it is a long straight slanted one; a level line of
  it across a row's letters is not taken for a stroke (the item is not struck) but fails `item_names`
  (tried on made-up slips only). A
  crossed digit is told only among the digits printed clean on the same slip, only where two
  different ones stand clean, and only where the reader's own digit through the stroke agrees or the
  fit is one no other digit reaches; otherwise the item has no quantity and fails `item_quantities` (a
  crossed 2 among clean 1s, a crossed 1 among clean 2s, a crossed digit on a slip of 1s, a crossed 2
  among clean 1s and 3s). On a real photo a crossed digit fits its own clean print less closely than
  on a drawn slip, so more crossed quantities will come back null than here; where the reader's digit
  through the stroke agrees with the nearest clean one and both are wrong, the wrong digit is still
  given. A quantity column needs two digits under each
  other to be believed: without one, no quantity is put back and no stroke is seen, and a name whose
  quantity was not read gives the slip to the model (most rows crossed, a crossed quantity the reader
  made nothing of). A row crossed off whole is read again only on an order slip read by position, and
  only under a pen of another colour than the print; its name may lose or reorder whole words
  (`item_names` fails). Under a pen of the print's own colour, or a dark navy one, it is not read
  again: the row is told as print that was not read and `item_names` fails, or the slip goes to the
  model. That a row holds unread print is told by the upright strokes of its letters between the rows
  of the quantity column, above the first and below the last as far as the nearest worded line: a row
  whose print is faint, or a row of figures or signs the reader did not read (a row of stars), can fail
  the check too, and so can a row read right with a pen line across its letters (a navy line through
  a row the reader read whole, struck). Two crossed rows next but one to each other may leave the slip to the model. A heading in the list and a remark that holds a figure give the slip to
  the model, which is slower; what a stroke or a tick means is for your app to say. A missing space inside
  a name ("VegeHong") is the reader's and is not corrected.
- **The review view is a viewer.** In Try it, the first three pages are shown as they were read, with
  every found value outlined. Corrections are made through the API, not in this view.
- **What was measured on public documents** (not on yours, and none of it involves the model):
  - *Text reading:* on the 50 test forms of the FUNSD set (real, noisy scanned forms, some
    handwriting) 91.8% of the ground-truth words of three letters or more were found, at about
    1.4 s a page on a Linux CPU.
  - *Turned pages:* each of those 50 forms in all four orientations: 199 of 200 put upright, no
    upright page turned by mistake. An earlier version turned one upright form upside down.
  - *Barcodes:* on ZXing's own test images, 6/6 Code 128, 4/4 Code 39, 5/5 ITF, 6/6 EAN-13, 5/5 QR;
    UPC-A codes are reported as the equivalent EAN-13 with a leading 0. OpenCV's readers, used
    before, read none of the Code 128, Code 39 or ITF and 2 of the 5 QR codes.
  - *Statements from other banks:* 14 public sample statements (Singapore, Hong Kong, India, the
    US, the Netherlands, Canada, three made-up banks and a UOB Malaysia card statement image). At
    first 4 passed their checks, 1 crashed the reader and 5 gave no transactions. After the fixes:
    4 pass (single-account statements with a running balance); 2 are read (161 and 162
    transactions) and fail the balance check because the documents' own printed balances do not
    follow, which is what the check is for; 2 card statements are read (19 and 30 transactions):
    nobody verified those rows against the pages. The 30-row one failed its opening-to-closing
    check because its minus-marked payment was taken as a charge, its dates were month/day, and
    15 note lines with "0.00" beside them were counted as transactions; it now gives 15
    transactions whose charges (7,699.43) and payments (13.84) are the ones its own summary
    prints, and passes the check; the Hong Kong statement with two accounts is split into
    them by the title over each table (15 and 10 transactions) and each passes its running-balance
    check; the Dutch one (European numbers, one signed amount column, no running balance: 22
    transactions) passes its opening-to-closing and printed-totals checks; the French-Canadian one
    (thousands set apart by a space, French month names: 25 transactions) passes all three; 1
    scanned copy first found 147 of 162 rows, and in fact differed from the digital copy of the
    same statement in 78 rows, because "Rs." printed against an amount was read as part of it; it
    now gives the same 162 transactions as the digital copy; 1 is a bank's illustrated guide to its consolidated
    statement, not a statement, and reads as 13 rows that fail the checks; 1 is a one-row example
    and gives nothing. Those three European and multi-account samples are synthetic benchmark
    documents, one of each kind: other Dutch, French or German banks' layouts are untested. No
    Malaysian bank account statement other than Hong Leong was found to test.
  - *Not measured:* tick boxes (14 were reported on the 50 forms; nobody checked them) and bundle
    splitting.
- **Tried and not shipped, with the measurements:**
  - *Jawi with the model that comes with the reader.* It lists the six Jawi letters in its
    alphabet, but on clean rendered Jawi sentences it got 19% of the characters wrong and gave only
    5 of the 11 Jawi-only letters (ڠ always came out as غ). The dedicated model above replaced it.
  - *Comparing two signatures (is it the same person's).* Tried on two public sets, CEDAR and
    BHSig260-Bengali, 8 genuine and 8 forged signatures from each of 120 writers; half the writers
    set the threshold and the other half are reported. The best method (stroke-direction
    histograms) told one person's signature from another's with 8% to 10% errors only when tuned
    for each set; with one setting it rejected 22% of genuine signatures on one set and accepted
    14% of other people's on the other, and it accepted 31% to 75% of practised forgeries. A
    general vision model (DINOv2-small) did worse (14% to 20%), a published Apache-2.0 verifier
    far worse. The published models that do better (SigNet) are licensed for research only.
    Whether a signature is genuine cannot be told without a reference at all.
  - *Tampering from the picture.* Tried twice. On 318 receipts of the public "Find it again!"
    set (155 forged, 163 genuine) the best signal, error-level analysis at JPEG quality 75, told
    forged from genuine with an AUC of 0.72, where 0.50 is a coin toss; double-compression,
    block-grid, copy-move and noise measures were between 0.4 and 0.6. With a strict threshold
    set on other receipts it found 12 of 35 forged ones with no false alarm on 35 genuine. On a
    second set of 58 documents the same signal fell to 0.60: it does not carry from one kind of
    document to another, and it would do worse on a re-scan or a screenshot. That is too weak to
    put a verdict on a document. `file.edited_with` (the file's own metadata) stays the only
    hint. The stronger published models carry no licence, or were trained on research-only
    data; one with an MIT licence (PSCC-Net) could not be run here and is untested.
- **Not built.** Detecting an edited picture from its pixels (only the file's own metadata is
  reported); whether a signature is genuine or whose it is;
  the model's own confidence in a field.
- **Also not built.** Handwriting; whether a tick box is ticked; whether a signature or
  a stamp is present; identity documents (get.ekyc does those). 
- **Statement layouts.** The table reader was checked against one real 20-page Hong Leong Bank
  statement (192 transactions, equal to the totals the bank prints) and made-up ones. It expects a
  date at the start of each transaction and right-aligned amount columns. Amounts may be written
  1,250.00, 1.250,00, 1 250,00 or 1'250.00; month names may be English, Malay, Dutch, French or
  German; one column of signed amounts is read as money in and out. A statement of several
  accounts is split where each account has its own opening balance or its own titled table. Other banks' layouts are
  untested; the three checks say when a reading does not add up.
- **Which kinds were tried for real.** Only bank statements have run on real documents with the real
  model. Every other kind, including the whole catalogue, was built from general knowledge of what
  such a document prints, without a sample, and run only against a stand-in model. Expect field
  names that do not fit a real layout and values the 7B model gets wrong; try each kind you need on
  your own documents first. Long free-text documents (contracts, agreements) have nothing to add up,
  so a wrong value there cannot be caught. For identity documents use get.ekyc, which validates what it reads.
- **Extraction reads the OCR text, not the picture.** What the OCR cannot read (handwriting) cannot be extracted either. A statement transaction whose description continues on
  the next page loses those lines.
- **One page at a time.** Each reading already uses every core; requests queue behind each other.
- **One admin token.** There are no console users or roles, and no audit trail, unlike get.ekyc.
- **No per-client rate limit.** A client can fill the queue up to `OCR_MAX_QUEUE`.
- **Tested with made-up documents only**, on a 4-core Linux x86 machine: about 1.4 s for a
  two-line image and 1.3 s a page for a scanned PDF. The Mac mini and the Synology have not been
  measured. On a CPU without AVX (Celeron NAS) set `OCR_ENGINE=openvino` and add `openvino` to
  `requirements.txt`; that path has not been tried here.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest -q
```

```
app/main.py              FastAPI app, health, console page
app/routers/ocr.py       /v1/ocr and /v1/jobs
app/routers/admin.py     /admin/api: clients, usage, try it
app/service.py           reading a document, the job queue, retention
app/documents.py         images and PDFs into pages
app/doctypes.py          the catalogue of other documents: fields, checks, words to recognise them
app/searchable.py        a searchable PDF from a scan
app/match.py             one document against another: compare, reconcile
app/marks.py             tick boxes and stamps (experimental)
app/tables.py            any table, read by position
app/codes.py             QR codes and barcodes
app/statement.py         the transaction table of a bank statement, read by position
app/engine.py            PP-OCR through RapidOCR
app/jawi.py              Jawi lines, read by their own model (models/jawi)
app/scripts.py           Arabic, Tamil and Thai lines, each read by the model for its script
app/extract.py           fields, arithmetic checks, lookup of values in the text
app/llm.py               the local model server (Ollama or OpenAI-compatible)
app/webhooks.py          signed webhook delivery
app/static/admin.html    console
```

## Components and licences

| Component | Use | Licence |
|---|---|---|
| [RapidOCR](https://github.com/RapidAI/RapidOCR) with PP-OCR models | Text detection and recognition | Apache-2.0 |
| [Jawi-OCR-Kraken-v1](https://huggingface.co/budaya-lab/Jawi-OCR-Kraken-v1) by budaya-lab, converted to ONNX (`models/jawi`, see its NOTICE) | Reading Jawi lines | Apache-2.0 |
| PP-OCRv5 recognition models for Arabic, Tamil and Thai (fetched on first use) | Reading those scripts | Apache-2.0 |
| [python-bidi](https://github.com/MeirKriheli/python-bidi) | Reading order of Arabic lines | LGPL-3.0 |
| Amiri, a subset (`models/fonts`, see its NOTICE) | Carries hidden Jawi and Arabic text in a searchable PDF | OFL-1.1 |
| [MiniCPM-OCR 1.0](https://github.com/OpenBMB/MiniCPM-OCR) by OpenBMB (fetched by `scripts/get_vision_model.sh`) | The model behind GET.ocr Vision, the second vision reader | Apache-2.0 |
| ONNX Runtime | Runs the models on the CPU | MIT |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) (PDFium) | PDF rendering and text layer | Apache-2.0 / BSD-3-Clause |
| Pillow | Image decoding | MIT-CMU |

PyMuPDF was not used because it is AGPL.
