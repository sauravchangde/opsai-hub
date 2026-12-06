"""LLM clients behind one small interface: complete(system, user) -> str.

- AzureLLM calls an Azure OpenAI chat deployment in JSON mode.
- OfflineLLM is a rule-based stand-in so the app, the demo and the tests run
  without Azure credentials. It is NOT a model; it exists so the rest of the
  pipeline (validation, grounding check, review, approval) can be exercised.
"""
import json
import re


class LLMError(RuntimeError):
    pass


class AzureLLM:
    """Azure OpenAI through the v1 API (https://<resource>.openai.azure.com/openai/v1/).

    The v1 API needs no dated api-version and works with current models.
    Newer reasoning models reject temperature=0; if a call fails for that
    reason, it is retried once without temperature and later calls skip it.
    """

    name = "azure"

    def __init__(self, endpoint, api_key, deployment, client=None):
        if client is None:
            if not endpoint or not api_key or not deployment:
                raise LLMError("AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT "
                               "must be set for LLM_PROVIDER=azure")
            from openai import OpenAI

            client = OpenAI(base_url=v1_base_url(endpoint), api_key=api_key, timeout=60, max_retries=2)
        self.client = client
        self.deployment = deployment
        self.send_temperature = True

    def _create(self, system, user):
        kwargs = dict(
            model=self.deployment,  # Azure: the deployment name
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_object"},
        )
        if self.send_temperature:
            kwargs["temperature"] = 0
        return self.client.chat.completions.create(**kwargs)

    def complete(self, system, user):
        try:
            try:
                resp = self._create(system, user)
            except Exception as e:
                if self.send_temperature and "temperature" in str(e).lower():
                    self.send_temperature = False  # model only supports its default temperature
                    resp = self._create(system, user)
                else:
                    raise
        except Exception as e:  # network, auth, content filter, quota
            raise LLMError(f"Azure OpenAI call failed: {e}") from e
        return resp.choices[0].message.content or ""


def v1_base_url(endpoint):
    """Accept the resource endpoint in any common form and return the v1 base URL."""
    base = endpoint.strip().rstrip("/")
    for suffix in ("/openai/v1", "/openai"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return base + "/openai/v1/"


class OfflineLLM:
    """Keyword rules over the report's sentences. Good enough for a demo, nothing more."""

    name = "offline"

    RULES = [
        ("corrosion_under_insulation", r"\b(corrosion|corroded|rust|rusty)\b"),
        ("wet_insulation", r"\b(wet|soaked|saturated|water ingress|moisture)\b"),
        ("missing_insulation", r"\b(missing|removed and not replaced|bare|exposed)\b"),
        ("sealing_failure", r"\b(sealant|seal|caulk|mastic)\b.*\b(cracked|failed|gone|missing|open)\b"),
        ("heat_loss", r"\b(hot spot|hotspot|warm to the touch|heat loss|thermal image)\b"),
        ("damaged_cladding", r"\b(dent|dented|crushed|torn|loose|bent|damaged)\b.*\b(cladding|jacket|jacketing|sheet)\b"
                             r"|\b(cladding|jacket|jacketing|sheet)\b.*\b(dent|dented|crushed|torn|loose|bent|damaged)\b"),
    ]
    HIGH = r"\b(severe|severely|heavy|heavily|extensive|large|leak|leaking|flaking|pitting)\b"
    LOW = r"\b(minor|slight|small|light|surface)\b"
    COMPONENT = r"\b(pipe|pipework|line|vessel|tank|valve|flange|elbow|tee|column|exchanger|duct)\b"
    NEGATION = r"\b(no|not|without|none)\b"
    LOCATION = r"\b(?:at|near|on|around|under|by)\s+(?:the\s+)?([^.,;]{3,80})"

    def complete(self, system, user):
        text = user.split("REPORT:", 1)[-1]
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
        findings = []
        for s in sentences:
            low = s.lower()
            if re.search(self.NEGATION, low):
                continue  # "no signs of moisture" is not a finding
            for damage, pattern in self.RULES:
                if re.search(pattern, low):
                    comp = re.search(self.COMPONENT, low)
                    loc = re.search(self.LOCATION, s, flags=re.IGNORECASE)
                    severity = "high" if re.search(self.HIGH, low) else "low" if re.search(self.LOW, low) else "medium"
                    findings.append({
                        "component": comp.group(1) if comp else "unspecified",
                        "location": _trim(loc.group(1)) if loc else "not stated",
                        "damage_type": damage,
                        "severity": severity,
                        "evidence": s,
                    })
                    break  # one finding per sentence keeps the stand-in predictable
        summary = f"{len(findings)} finding(s) extracted by the offline rule-based stand-in."
        return json.dumps({"findings": findings, "summary": summary})


def _trim(text, limit=60):
    """Cut a location phrase at a word boundary so it never ends mid-word."""
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0]


def build_llm(config):
    provider = (config.get("LLM_PROVIDER") or "offline").lower()
    if provider == "azure":
        return AzureLLM(
            endpoint=config.get("AZURE_OPENAI_ENDPOINT"),
            api_key=config.get("AZURE_OPENAI_API_KEY"),
            deployment=config.get("AZURE_OPENAI_DEPLOYMENT"),
        )
    if provider == "offline":
        return OfflineLLM()
    raise LLMError(f"unknown LLM_PROVIDER '{provider}' (use 'azure' or 'offline')")
