"""Offline scope for the private rehearsal. No source access."""

from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
OUT = BASE / ".local/dev/sample"
IDS = {100774, 100779, 100748, 100752, 100753, 100751, 95695, 95694, 80045, 71219}
