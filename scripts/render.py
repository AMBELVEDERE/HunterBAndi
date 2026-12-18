#!/usr/bin/env python3
"""Rigenera docs/index.html a partire da docs/bandi.json."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "docs" / "bandi.json"
TEMPLATE = ROOT / "templates" / "report.html"
OUTPUT = ROOT / "docs" / "index.html"


def render_report(data: dict, output: Path = OUTPUT) -> Path:
    payload = json.dumps(data, ensure_ascii=False, indent=1).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__BANDI_DATA__", payload)
    output.write_text(html, encoding="utf-8")
    return output


if __name__ == "__main__":
    out = render_report(json.loads(DATA_FILE.read_text(encoding="utf-8")))
    print(f"Report scritto in {out}")
