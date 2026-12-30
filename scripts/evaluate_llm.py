"""Compares LLM models on invented tables, using the same prompts and checks as the application.

Needs only the DPS_LLM_ variables (and DPS_CA_BUNDLE when the office uses a private certificate authority):
    backend/.venv/bin/python scripts/evaluate_llm.py model-a model-b
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from dps.adapters.llm import LLMError, make_llm
from dps.core.jobs import PermanentError
from dps.core.settings import Settings
from dps.domain.enrichment import PROMPTS, check_metadata, check_metrics, check_semantic

# table -> (comment, columns)
TABLES = {
    "fct_card_txn": (
        "One row for each card transaction",
        "txn_id bigint, card_no varchar(19), cust_id bigint, mcht_cat_cd varchar(4), txn_amt decimal(18,2), "
        "txn_ccy varchar(3), txn_ts timestamp, is_reversal boolean",
    ),
    "acct_bal_dly": (
        None,
        "acct_no varchar(20), bal_dt date, lcy_eod_bal decimal(18,2), od_flg char(1), prod_cd varchar(8)",
    ),
    "dim_employee": (None, "emp_no varchar(12), full_nm varchar(100), dept_cd varchar(6), hire_dt date"),
}


def columns_of(text: str) -> list[dict]:
    parts = [p.strip().split(" ", 1) for p in text.replace(", ", "\n").split("\n")]
    return [{"name": n, "type": t, "comment": None, "tests": []} for n, t in parts]


def evaluate(settings: Settings, model: str) -> None:
    llm = make_llm(settings.model_copy(update={"llm_model": model, "llm_fallback_model": ""}))
    valid = total = kept = dropped = described = columns_total = 0
    problems, started = [], time.monotonic()
    for table, (comment, text) in TABLES.items():
        columns = columns_of(text)
        facts = {"columns": columns, "tests": [], "keys": {}, "sql": None}
        data = {"table": table, "schema": "sample", "type": "TABLE", "comment": comment, "sql": None}
        data |= {"existing_concepts": [], "existing_properties": [], "existing_metrics": [], "terms": []}
        for kind, (instructions, answer_type) in PROMPTS.items():
            total += 1
            try:
                answer, _ = llm.generate(instructions, {**data, "columns": columns}, answer_type)
            except (LLMError, PermanentError) as exc:
                problems.append(f"{table} {kind}: {exc}")
                continue
            valid += 1
            if kind == "METADATA":
                good, bad = check_metadata(answer, facts, comment, first=True)
                described += sum(g[0].startswith("columns.") for g in good)
                columns_total += len(columns)
            elif kind == "SEMANTIC":
                good, bad = check_semantic(answer, facts, comment, set())
            else:
                good, bad = check_metrics(answer, facts, data["schema"])
            kept, dropped = kept + len(good), dropped + len(bad)
            problems += [f"{table} {kind}: {b}" for b in bad]
    seconds = (time.monotonic() - started) / total
    print(f"\n{model}")
    print(f"  valid answers         {valid} of {total}")
    print(f"  columns described     {described} of {columns_total}")
    print(f"  suggestions kept      {kept}, discarded {dropped}")
    print(f"  average time          {seconds:.1f} seconds")
    for p in problems[:12]:
        print(f"  - {p}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare LLM models")
    parser.add_argument("models", nargs="*")
    settings = Settings(database_url="not-used://")
    for name in parser.parse_args().models or [settings.llm_model]:
        evaluate(settings, name)
    print("\nRead some suggestions yourself too. These numbers do not measure whether the text is right.")
