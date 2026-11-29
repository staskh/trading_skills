# ABOUTME: Tests for the ib-create-consolidated-report skill script's output filenames.
# ABOUTME: Report files start with the ET date and time; no IB connection needed.

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = (
    Path(__file__).parent.parent
    / ".claude/skills/ib-create-consolidated-report/scripts/consolidate.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location("consolidate_script", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


report_paths = _load_script().report_paths

NOW = datetime(2026, 11, 30, 14, 45, tzinfo=timezone.utc)


def test_paths_with_account_start_with_date(tmp_path):
    md_path, csv_path = report_paths(tmp_path, "U123", NOW)
    assert md_path == tmp_path / "2026-11-30_0945_U123_consolidated_trades.md"
    assert csv_path == tmp_path / "2026-11-30_0945_U123_consolidated_trades.csv"


def test_paths_without_account_start_with_date(tmp_path):
    md_path, csv_path = report_paths(tmp_path, None, NOW)
    assert md_path == tmp_path / "2026-11-30_0945_consolidated_trades.md"
    assert csv_path == tmp_path / "2026-11-30_0945_consolidated_trades.csv"
