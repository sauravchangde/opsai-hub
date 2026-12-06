"""Live check against Azure OpenAI: send each sample report and print the draft.

Needs LLM_PROVIDER=azure and the AZURE_OPENAI_* settings (in .env or the shell).
Run:  python -m scripts.check_azure
Nothing is saved to the database.
"""
import os
import sys
import time
from pathlib import Path

from app.poc.extract import ExtractionError, extract
from app.poc.llm import AzureLLM, LLMError


def load_dotenv(path=Path(__file__).resolve().parents[1] / ".env"):
    """Tiny .env reader so this script needs no extra package. Shell variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def main():
    load_dotenv()
    missing = [k for k in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_DEPLOYMENT")
               if not os.environ.get(k)]
    if missing:
        sys.exit(f"Missing settings: {', '.join(missing)}. Fill them in .env first.")

    llm = AzureLLM(
        endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        deployment=os.environ["AZURE_OPENAI_DEPLOYMENT"],
    )
    samples = sorted((Path(__file__).resolve().parents[1] / "samples" / "inspection_reports").glob("*.txt"))
    failures = 0
    for p in samples:
        print(f"\n=== {p.stem} ===")
        start = time.monotonic()
        try:
            draft, warnings = extract(llm, p.read_text(encoding="utf-8"), site="Sample site", asset=p.stem)
        except (ExtractionError, LLMError) as e:
            failures += 1
            print(f"FAILED: {e}")
            continue
        print(f"{time.monotonic() - start:.1f}s · attempts: {draft['attempts']} · priority: {draft['repair_order']['priority']}")
        print(f"summary: {draft['summary']}")
        for i, f in enumerate(draft["findings"], 1):
            flag = "" if f["grounded"] else "  <-- evidence NOT found in report"
            print(f"  {i}. {f['damage_type']} / {f['severity']} — {f['component']} @ {f['location']}{flag}")
        for w in warnings:
            print(f"  warning: {w}")
    print(f"\n{len(samples) - failures}/{len(samples)} reports processed by Azure OpenAI.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
