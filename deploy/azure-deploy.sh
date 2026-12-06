#!/usr/bin/env bash
# Deploy OpsAI Hub to Azure:
#   - Azure Database for PostgreSQL flexible server (Burstable B1ms)
#   - Azure OpenAI resource + one small chat-model deployment (GlobalStandard)
#   - Azure App Service (Linux, Python 3.12) running the Flask app with gunicorn
#
# Run from anywhere:   bash deploy/azure-deploy.sh
# Needs: Azure CLI (`brew install azure-cli`), `az login` done, python3, zip, curl.
#
# Safe to run again: existing resources are reused, and the code is redeployed.
# Names and generated secrets are kept in deploy/.azure-deploy.env (git-ignored).
#
# Optional settings (environment variables):
#   LOCATION=eastus2          region for everything
#   PG_LOCATION=...           different region for PostgreSQL, if LOCATION is restricted for it
#                             (remembered after the first successful run)
#   HOSTING=appservice        appservice, or containerapps (image built with Docker Desktop on this Mac)
#   APP_SKU=F1                App Service plan: F1 (free) or B1 (~$13/month, faster, always on)
#   MIN_REPLICAS=0            Container Apps: 0 scales to zero when idle, 1 keeps it warm
#   MODEL_NAME= MODEL_VERSION= MODEL_SKU=   force a model instead of auto-picking one
#   DAILY_LIMIT=100           most model calls per UTC day
#   RG=opsai-hub-rg           resource group name
#
# Remove everything later:  az group delete --name opsai-hub-rg --yes
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
STATE="$ROOT/deploy/.azure-deploy.env"

LOCATION="${LOCATION:-eastus2}"
PG_LOCATION_ARG="${PG_LOCATION:-}"
APP_SKU="${APP_SKU:-F1}"
HOSTING="${HOSTING:-appservice}"     # appservice or containerapps
MIN_REPLICAS="${MIN_REPLICAS:-0}"   # containerapps: 0 = scale to zero when idle, 1 = always warm
DAILY_LIMIT="${DAILY_LIMIT:-100}"
RG="${RG:-opsai-hub-rg}"
MODEL_NAME="${MODEL_NAME:-}"
MODEL_VERSION="${MODEL_VERSION:-}"
MODEL_SKU="${MODEL_SKU:-}"
CAPACITY="${CAPACITY:-10}"   # thousands of tokens per minute
# Small chat models in order of preference, as model:deployment-type pairs.
CANDIDATES="gpt-5.4-mini:GlobalStandard gpt-5.4-mini:DataZoneStandard gpt-5-mini:GlobalStandard gpt-5-mini:DataZoneStandard gpt-4.1-mini:GlobalStandard gpt-4.1-mini:DataZoneStandard gpt-4.1-mini:Standard gpt-4o-mini:Standard"

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- checks
command -v az >/dev/null || fail "Azure CLI not found. Install it with: brew install azure-cli"
command -v python3 >/dev/null || fail "python3 not found."
command -v zip >/dev/null || fail "zip not found."
echo "Azure CLI: $(command -v az)"
if ! SUB_NAME="$(az account show --query name -o tsv 2>/tmp/opsai-az-check.log)"; then
  echo "--- what Azure CLI said ---" >&2
  cat /tmp/opsai-az-check.log >&2
  fail "Azure CLI couldn't read your signed-in account (details above)."
fi
step "Using subscription: $SUB_NAME"

# ---------------------------------------------------------------- names + secrets (kept between runs)
if [[ -f "$STATE" ]]; then
  # shellcheck disable=SC1090
  source "$STATE"
else
  SUFFIX="$(python3 -c 'import secrets,string;print("".join(secrets.choice(string.ascii_lowercase+string.digits) for _ in range(6)))')"
  DB_PASSWORD="Op$(python3 -c 'import secrets;print(secrets.token_hex(16))')9"
  SECRET_KEY="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
  DEMO_PASSWORD="$(python3 -c 'import secrets;print(secrets.token_urlsafe(9))')"
  cat > "$STATE" <<EOF
SUFFIX=$SUFFIX
DB_PASSWORD=$DB_PASSWORD
SECRET_KEY=$SECRET_KEY
DEMO_PASSWORD=$DEMO_PASSWORD
EOF
  chmod 600 "$STATE"
fi
# The database region is remembered once a server is created there. The region is part of
# the server name, because a failed attempt can leave a name reserved in another region.
PG_LOCATION="${PG_LOCATION_ARG:-${SAVED_PG_LOCATION:-$LOCATION}}"
DB_SERVER="opsai-db-$SUFFIX-$PG_LOCATION"
DB_USER="opsaiadmin"
DB_NAME="opsai"
AI_ACCOUNT="opsai-ai-$SUFFIX"
PLAN="opsai-plan-$SUFFIX"
WEBAPP="opsai-hub-$SUFFIX"
ACR="opsaiacr$SUFFIX"
CA_ENV="opsai-env-$SUFFIX"
CA_APP="opsai-hub-$SUFFIX"

# ---------------------------------------------------------------- resource group + providers
step "Resource group $RG in $LOCATION"
az group create --name "$RG" --location "$LOCATION" --output none

step "Registering Azure services this needs (first time can take a few minutes)"
for ns in Microsoft.Web Microsoft.DBforPostgreSQL Microsoft.CognitiveServices \
          Microsoft.App Microsoft.OperationalInsights Microsoft.ContainerRegistry; do
  az provider register --namespace "$ns" --wait --output none
done

# ---------------------------------------------------------------- PostgreSQL
step "PostgreSQL flexible server $DB_SERVER (Burstable B1ms) in $PG_LOCATION"
if ! az postgres flexible-server show --resource-group "$RG" --name "$DB_SERVER" --output none 2>/dev/null; then
  az postgres flexible-server create \
    --resource-group "$RG" --name "$DB_SERVER" --location "$PG_LOCATION" \
    --tier Burstable --sku-name Standard_B1ms --storage-size 32 --version 16 \
    --admin-user "$DB_USER" --admin-password "$DB_PASSWORD" \
    --public-access 0.0.0.0 --yes --output none \
    || fail "PostgreSQL create failed. If it says the SKU or location isn't available, run again with PG_LOCATION=centralus (or westus2, westus3, canadacentral)."
else
  echo "already exists"
fi
if [[ "${SAVED_PG_LOCATION:-}" != "$PG_LOCATION" ]]; then
  echo "SAVED_PG_LOCATION=$PG_LOCATION" >> "$STATE"
fi
if ! az postgres flexible-server db show --resource-group "$RG" --server-name "$DB_SERVER" --database-name "$DB_NAME" --output none 2>/dev/null; then
  az postgres flexible-server db create --resource-group "$RG" --server-name "$DB_SERVER" --database-name "$DB_NAME" --output none
fi
DATABASE_URL="postgresql+psycopg://$DB_USER:$DB_PASSWORD@$DB_SERVER.postgres.database.azure.com:5432/$DB_NAME?sslmode=require"

# ---------------------------------------------------------------- Azure OpenAI
step "Azure OpenAI resource $AI_ACCOUNT"
if ! az cognitiveservices account show --resource-group "$RG" --name "$AI_ACCOUNT" --output none 2>/dev/null; then
  az cognitiveservices account create \
    --resource-group "$RG" --name "$AI_ACCOUNT" --location "$LOCATION" \
    --kind OpenAI --sku S0 --custom-domain "$AI_ACCOUNT" --yes --output none
else
  echo "already exists"
fi

if [[ -z "$MODEL_NAME" ]]; then
  step "Picking a small chat model that $LOCATION offers and your subscription has quota for"
  MODELS_JSON="$(az cognitiveservices account list-models --resource-group "$RG" --name "$AI_ACCOUNT" -o json)"
  USAGE_JSON="$(az cognitiveservices usage list --location "$LOCATION" -o json)"
  read -r MODEL_NAME MODEL_VERSION MODEL_SKU < <(CANDIDATES="$CANDIDATES" CAPACITY="$CAPACITY" \
    MODELS_JSON="$MODELS_JSON" USAGE_JSON="$USAGE_JSON" python3 -c '
import json, os
models = json.loads(os.environ["MODELS_JSON"])
usage = json.loads(os.environ["USAGE_JSON"])
need = float(os.environ["CAPACITY"])
# Quota names look like "OpenAI.GlobalStandard.gpt4.1-mini" (hyphens are not always kept), so compare loosely.
def key(text):
    return text.lower().replace("-", "").replace(".", "")
free = {}
for u in usage:
    name = (u.get("name") or {}).get("value") or ""
    if name.startswith("OpenAI."):
        free[key(name)] = float(u.get("limit") or 0) - float(u.get("currentValue") or 0)
for pair in os.environ["CANDIDATES"].split():
    model, sku = pair.split(":")
    versions = sorted({m["version"] for m in models
                       if m.get("name") == model and m.get("format") == "OpenAI"
                       and any((s.get("name") or "") == sku for s in (m.get("skus") or []))})
    if versions and free.get(key(f"OpenAI.{sku}.{model}"), 0) >= need:
        print(model, versions[-1], sku)
        break
else:
    print("", "", "")
')
  [[ -n "$MODEL_NAME" ]] || fail "No small chat model here has free quota right now (checked: $CANDIDATES). New pay-as-you-go quota can take a few hours to appear; run again later, or request quota at ai.azure.com > Quota."
fi
MODEL_SKU="${MODEL_SKU:-GlobalStandard}"
echo "model: $MODEL_NAME (version $MODEL_VERSION), deployment type $MODEL_SKU"

step "Model deployment $MODEL_NAME ($MODEL_SKU, ${CAPACITY}K tokens/min)"
if ! az cognitiveservices account deployment show --resource-group "$RG" --name "$AI_ACCOUNT" --deployment-name "$MODEL_NAME" --output none 2>/dev/null; then
  az cognitiveservices account deployment create \
    --resource-group "$RG" --name "$AI_ACCOUNT" --deployment-name "$MODEL_NAME" \
    --model-name "$MODEL_NAME" --model-version "$MODEL_VERSION" --model-format OpenAI \
    --sku-name "$MODEL_SKU" --sku-capacity "$CAPACITY" --output none \
    || fail "Model deployment failed (details above). For a quota error, check what you have with: az cognitiveservices usage list --location $LOCATION -o table"
else
  echo "already exists"
fi
AI_ENDPOINT="$(az cognitiveservices account show --resource-group "$RG" --name "$AI_ACCOUNT" --query properties.endpoint -o tsv)"
AI_KEY="$(az cognitiveservices account keys list --resource-group "$RG" --name "$AI_ACCOUNT" --query key1 -o tsv)"

if [[ "$HOSTING" == "appservice" ]]; then
# ---------------------------------------------------------------- App Service
step "App Service plan $PLAN ($APP_SKU, Linux)"
if ! az appservice plan show --resource-group "$RG" --name "$PLAN" --output none 2>/dev/null; then
  az appservice plan create --resource-group "$RG" --name "$PLAN" --location "$LOCATION" \
    --sku "$APP_SKU" --is-linux --output none \
    || fail "App Service plan failed. For a quota error, try APP_SKU=B1, or HOSTING=containerapps (uses Docker Desktop on this Mac)."
else
  echo "already exists"
fi

step "Web app $WEBAPP"
if ! az webapp show --resource-group "$RG" --name "$WEBAPP" --output none 2>/dev/null; then
  az webapp create --resource-group "$RG" --plan "$PLAN" --name "$WEBAPP" --runtime "PYTHON:3.12" --output none
fi
az webapp update --resource-group "$RG" --name "$WEBAPP" --https-only true --output none

step "App settings (secrets stay in Azure, not in the code)"
az webapp config appsettings set --resource-group "$RG" --name "$WEBAPP" --output none --settings \
  SCM_DO_BUILD_DURING_DEPLOYMENT=true \
  DATABASE_URL="$DATABASE_URL" \
  LLM_PROVIDER=azure \
  AZURE_OPENAI_ENDPOINT="$AI_ENDPOINT" \
  AZURE_OPENAI_API_KEY="$AI_KEY" \
  AZURE_OPENAI_DEPLOYMENT="$MODEL_NAME" \
  DEMO_PASSWORD="$DEMO_PASSWORD" \
  SECRET_KEY="$SECRET_KEY" \
  SESSION_COOKIE_SECURE=1 \
  LLM_DAILY_CALL_LIMIT="$DAILY_LIMIT" \
  SEED_DEMO_DATA=1
az webapp config set --resource-group "$RG" --name "$WEBAPP" --output none \
  --startup-file "gunicorn --preload --bind=0.0.0.0:8000 --workers 2 --timeout 120 wsgi:app"

step "Packaging and deploying the code (the build on Azure takes a few minutes)"
ZIP="$(mktemp -d)/opsai-hub.zip"
zip -qr "$ZIP" . -x '.env' '.venv/*' 'venv/*' '*__pycache__*' '*.db' '.git/*' \
  'deploy/.azure-deploy.env' '.pytest_cache/*' '.DS_Store'
az webapp deploy --resource-group "$RG" --name "$WEBAPP" --src-path "$ZIP" --type zip --timeout 900000 --output none

URL="https://$(az webapp show --resource-group "$RG" --name "$WEBAPP" --query defaultHostName -o tsv)"
LOGS="az webapp log tail -g $RG -n $WEBAPP"

else
# ---------------------------------------------------------------- Container Apps
command -v docker >/dev/null || fail "Docker not found. Install and open Docker Desktop first."
docker info >/dev/null 2>&1 || fail "Docker Desktop isn't running. Open it, wait until it says it's running, and try again."

step "Azure CLI extension for Container Apps"
az extension add --name containerapp --upgrade --only-show-errors --output none

step "Container registry $ACR (Basic)"
if ! az acr show --resource-group "$RG" --name "$ACR" --output none 2>/dev/null; then
  az acr create --resource-group "$RG" --name "$ACR" --location "$LOCATION" --sku Basic \
    --admin-enabled true --output none
else
  echo "already exists"
fi
ACR_SERVER="$(az acr show --resource-group "$RG" --name "$ACR" --query loginServer -o tsv)"
ACR_USER="$(az acr credential show --resource-group "$RG" --name "$ACR" --query username -o tsv)"
ACR_PASS="$(az acr credential show --resource-group "$RG" --name "$ACR" --query "passwords[0].value" -o tsv)"
IMAGE="$ACR_SERVER/opsai-hub:$(date +%Y%m%d%H%M%S)"

step "Building the app image on this Mac (linux/amd64) and pushing it to $ACR"
docker build --platform linux/amd64 -t "$IMAGE" .
printf '%s' "$ACR_PASS" | docker login "$ACR_SERVER" --username "$ACR_USER" --password-stdin >/dev/null
docker push "$IMAGE"

step "Container Apps environment $CA_ENV (the first one takes a few minutes)"
if ! az containerapp env show --resource-group "$RG" --name "$CA_ENV" --output none 2>/dev/null; then
  az containerapp env create --resource-group "$RG" --name "$CA_ENV" --location "$LOCATION" --output none \
    || fail "Container Apps environment failed (details above)."
else
  echo "already exists"
fi

SECRETS=("dburl=$DATABASE_URL" "aikey=$AI_KEY" "demopw=$DEMO_PASSWORD" "secretkey=$SECRET_KEY")
ENV_VARS=("DATABASE_URL=secretref:dburl" "LLM_PROVIDER=azure" "AZURE_OPENAI_ENDPOINT=$AI_ENDPOINT"
          "AZURE_OPENAI_API_KEY=secretref:aikey" "AZURE_OPENAI_DEPLOYMENT=$MODEL_NAME"
          "DEMO_PASSWORD=secretref:demopw" "SECRET_KEY=secretref:secretkey" "SESSION_COOKIE_SECURE=1"
          "LLM_DAILY_CALL_LIMIT=$DAILY_LIMIT" "SEED_DEMO_DATA=1")

step "Container app $CA_APP (secrets stored as Container Apps secrets, not in the image)"
if ! az containerapp show --resource-group "$RG" --name "$CA_APP" --output none 2>/dev/null; then
  az containerapp create --resource-group "$RG" --name "$CA_APP" --environment "$CA_ENV" \
    --image "$IMAGE" --registry-server "$ACR_SERVER" --registry-username "$ACR_USER" --registry-password "$ACR_PASS" \
    --target-port 8000 --ingress external \
    --min-replicas "$MIN_REPLICAS" --max-replicas 1 --cpu 0.5 --memory 1.0Gi \
    --secrets "${SECRETS[@]}" --env-vars "${ENV_VARS[@]}" --output none \
    || fail "Container app create failed (details above)."
else
  az containerapp secret set --resource-group "$RG" --name "$CA_APP" --secrets "${SECRETS[@]}" --output none
  az containerapp update --resource-group "$RG" --name "$CA_APP" --image "$IMAGE" \
    --min-replicas "$MIN_REPLICAS" --max-replicas 1 --set-env-vars "${ENV_VARS[@]}" --output none
fi

URL="https://$(az containerapp show --resource-group "$RG" --name "$CA_APP" --query properties.configuration.ingress.fqdn -o tsv)"
LOGS="az containerapp logs show -g $RG -n $CA_APP --follow"
fi

step "Waiting for $URL to come up (the first start loads the sample data through the model)"
for _ in $(seq 1 40); do
  if curl -fsS --max-time 30 "$URL/healthz" 2>/dev/null | grep -Eq '"llm_provider": ?"azure"'; then
    break
  fi
  sleep 15
done
curl -fsS --max-time 30 "$URL/healthz" || fail "The app isn't answering yet. See its log with: $LOGS"

cat >> "$STATE" <<EOF
URL=$URL
MODEL=$MODEL_NAME
EOF

printf '\n\nDone.\n  Site:      %s\n  Password:  %s\n  Model:     %s\n  Daily cap: %s model calls\n' \
  "$URL" "$DEMO_PASSWORD" "$MODEL_NAME" "$DAILY_LIMIT"
printf '\nThese are saved in deploy/.azure-deploy.env (never commit that file).\n'
printf 'Logs:        %s\n' "$LOGS"
printf 'Remove all:  az group delete --name %s --yes\n' "$RG"
