# OpsAI Hub

A small internal tool for an Operations AI team. It does two jobs:

1. **AI use-case portfolio.** Teams submit AI ideas. Each idea gets a value score, an effort score and a priority score from a simple weighted formula. Ideas move through stages (idea → proof of concept → pilot → rollout), and a steering-committee page shows what to decide next.
2. **First proof of concept: inspection report → repair order.** An inspector's free-text report on insulated pipes or vessels goes to Azure OpenAI. The model pulls out a structured damage list. The app checks that list and drafts a repair order. A supervisor edits it and approves or rejects it. Nothing is sent anywhere by the AI.

Built with Python, Flask, Azure OpenAI, PostgreSQL and Docker.

All data in `samples/` and `scripts/seed.py` is made up for the demo.

---

## Run it

### Option A: Docker (PostgreSQL included)
```bash
cp .env.example .env              # LLM_PROVIDER=offline works without Azure keys
docker compose up --build
docker compose exec web python -m scripts.seed   # sample use cases + 5 sample reports
open http://localhost:8000
```

### Option B: local Python (SQLite)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.seed
flask --app wsgi run --port 8000
```

### Use Azure OpenAI locally
In `.env`, set:
```
LLM_PROVIDER=azure
AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_DEPLOYMENT=<your deployment name, e.g. gpt-5-mini>
```
The app calls Azure through the **v1 API** (`<endpoint>/openai/v1/`), so no dated api-version is needed. Newer models such as the gpt-5 family reject `temperature=0`; the client notices that error, retries once without temperature, and then skips it for later calls. `/healthz` shows which provider is active.

To check the Azure connection without the web app, run `python -m scripts.check_azure`. It sends the 5 sample reports to your deployment and prints each draft: findings, priority, retries, and any evidence not found in the report. Nothing is saved.

### Deploy to Azure (public, password-protected)
```bash
brew install azure-cli
az login
bash deploy/azure-deploy.sh
```
The script creates, in the resource group `opsai-hub-rg`:
- **Azure Database for PostgreSQL** flexible server (Burstable B1ms, PostgreSQL 16, SSL required)
- **Azure OpenAI** resource with one small chat model, picked from what the region offers (gpt-5-mini first, then gpt-4.1-mini and others), as GlobalStandard at 10K tokens/min
- **App Service** (Linux, Python 3.12, F1 free tier by default) running gunicorn, HTTPS only

All secrets (database password, API key, demo password, session key) go into App Service settings, never into the code. They are generated once and kept in `deploy/.azure-deploy.env`, which is git-ignored. On first start, the app loads the sample data. The script prints the site URL and the demo password at the end. Running it again reuses everything and redeploys the code.

Options: `LOCATION=swedencentral`, `PG_LOCATION=centralus`, `APP_SKU=B1` (always on, ~$13/month), `DAILY_LIMIT=50`, or `MODEL_NAME=... MODEL_VERSION=...`. To remove everything: `az group delete --name opsai-hub-rg --yes`.

**Azure free-trial subscriptions have no Azure OpenAI quota.** Upgrade the subscription to pay-as-you-go before running the script. The free 12-month amounts for PostgreSQL B1ms still apply after the upgrade.

### Public-deployment safety
- **Demo password** (`DEMO_PASSWORD`): every page and API call needs it, except `/healthz`. Pages redirect to a login form; API calls get 401. Wrong passwords are slowed down, the password is compared in constant time, and the login only redirects to local paths. The app refuses to start with a password but no real `SECRET_KEY`.
- **Daily model-call cap** (`LLM_DAILY_CALL_LIMIT`, default 100 per UTC day): every model call, including the one retry, takes a slot. The count lives in the database, and a single conditional `UPDATE` hands out slots, so the limit holds across workers. This was checked with 25 simultaneous requests against a limit of 7: exactly 7 went through. Once the limit is used up, new reports get a clear error and nothing is saved. The offline stand-in isn't counted.

### Tests
```bash
python -m pytest -q     # 38 tests, no network or Azure account needed
```

---

## How it works

### Pages
| Page | What it's for |
|---|---|
| `/use-cases` | All ideas, ranked by priority; filter by stage or business unit |
| `/use-cases/new` | Submit an idea: problem, business unit, process, data available, six 1–5 ratings |
| `/use-cases/<id>` | Score breakdown ("why it ranks here"), move to the next stage, rescore, full history |
| `/steering` | For the AI steering committee: pipeline counts, top 5, quadrants, decisions to make |
| `/inspections` | Proof-of-concept reports, plus how often supervisors changed the AI draft |
| `/inspections/new` | Paste a report (or load a sample) and draft a repair order |
| `/inspections/<id>` | Supervisor review: edit, remove or add findings, then approve or reject |

JSON API: `GET/POST /api/use-cases`, `POST /api/inspections`.

### Scoring (`app/scoring.py`, weights in `config/weights.json`)
Each rating (1–5) maps to 0–100.

- **Value** = 0.45 × time/cost saved + 0.35 × safety impact + 0.20 × sites affected
- **Effort** = 0.40 × data-readiness gap + 0.35 × integration difficulty + 0.25 × risk
- **Priority** = 0.6 × value + 0.4 × (100 − effort)
- **Quadrant**: value and effort each split at 50, giving Quick win, Strategic bet, Fill-in or Deprioritize

The weights file is validated on start-up: every criterion must be present, and each group must add up to 1.

### Stages (`app/models.py`)
Allowed moves: idea → proof of concept → pilot → rollout. Any stage can go on hold or be rejected, and on-hold items can come back. Other moves are refused. Putting something on hold or rejecting it needs a note. Every creation, rescore and stage change is stored as an event, with who made it and why.

### Inspection proof of concept (`app/poc/`)
1. **Extract.** The model gets the report and a fixed JSON schema. Damage type and severity are enums. JSON mode is on and temperature is 0.
2. **Validate.** pydantic checks the output. If it's malformed, the app retries once and tells the model what was wrong. A second failure shows an error and saves nothing, rather than guessing.
3. **Grounding check.** Every finding must quote words that really appear in the report. A finding that doesn't is kept, but marked "not found in the report", with a warning for the supervisor.
4. **Draft the repair order from a catalog.** The repair actions come from a fixed catalog keyed by damage type (`REPAIR_CATALOG` in `schema.py`), not from model free text. Priority follows the worst severity: high is P1, medium is P2, low is P3. The catalog wording is sample text; a real deployment would load the company's own work instructions.
5. **Human approval.** The supervisor can edit any field, remove findings, and add a finding the model missed. The repair order is rebuilt from what they approve, and approving needs their name. The AI's original draft is never overwritten.
6. **Measure.** Each approved row remembers which AI finding it came from. So `/inspections` can show exactly how many AI findings were kept as is, edited or removed, and how many the supervisor added. That is the number you'd bring to a steering meeting to decide whether the proof of concept should become a pilot.

`LLM_PROVIDER=offline` swaps in a keyword-rule stand-in (`OfflineLLM`). It lets the demo and tests run without Azure credentials. **It is not a model and is not accurate.** It exists so the validation, grounding, review and approval steps can be exercised end to end.

---

## Design choices (and why)
- **A plain weighted formula instead of an ML ranking.** A steering committee has to trust and adjust the ranking. Every point in the score can be traced to one rating × one weight, and the weights live in a config file.
- **The model extracts; rules decide the actions.** Free-text repair instructions from a model are hard to audit. Fixed actions per damage type keep the wording consistent and reviewable.
- **A human approves every AI output.** This fits AI governance in Operations: the AI drafts, and a named person decides.
- **Keep the AI draft and the approved version side by side.** This is the evidence for scaling a use case or stopping it.
- **Azure OpenAI.** The target environment runs on Azure AI services. The LLM sits behind a one-method interface (`complete(system, user)`), so the provider can be swapped and tests use a scripted fake.
- **PostgreSQL in Docker, SQLite locally.** The same SQLAlchemy models run on both. This was checked against PostgreSQL 16.

## Not built (on purpose)
- No real company data, no real users, and no usage or accuracy numbers.
- No user accounts or roles: just one shared demo password. A real deployment would sit behind company SSO (Entra ID).
- No n8n, Power Platform or Teams integration. Those would be the next step for rollout.
- No multi-country rollout tooling.

## Project layout
```
app/
  __init__.py        app factory, /healthz
  auth.py            demo-password gate
  config.py          settings from environment variables
  models.py          use cases, events, inspection reports
  scoring.py         weighted scoring + validation
  portfolio.py       use-case pages and API
  poc/
    schema.py        output schema, repair catalog
    llm.py           AzureLLM (v1 API), OfflineLLM
    usage.py         daily model-call cap
    extract.py       extract → validate → ground → draft
    routes.py        review / approve / reject, AI-vs-approved comparison
  templates/, static/
config/weights.json
samples/inspection_reports/   5 made-up reports
scripts/seed.py, scripts/check_azure.py
deploy/azure-deploy.sh        one-command Azure deployment
tests/                        38 pytest tests
ci/github-actions-ci.yml      copy to .github/workflows/ when pushing
Dockerfile, docker-compose.yml
```
