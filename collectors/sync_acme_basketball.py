"""Локальная сборка ACME-баскетбольного носителя; сеть не используется."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collectors.acme_basketball import ROOT, build  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    carrier = build()
    target = ROOT / "data" / "acme_basketball.json"
    report = ROOT / "data" / "acme_basketball_report.json"
    target.write_text(json.dumps(carrier, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report.write_text(json.dumps(carrier["report"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    unresolved = sum(bool(game.get("review")) for game in carrier["matches"])
    print(f"ACME: матчей {len(carrier['matches'])}, standings {len(carrier['standings'])}, "
          f"конфликтов {unresolved} → {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
