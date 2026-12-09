"""Fail-closed entry point. Matrix execution is not implemented/authorized yet."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
for gate in (1,2):
    path=ROOT/f'registry/m3/gate{gate}_linux.json'
    if not path.exists() or json.loads(path.read_text())['status']!='passed':
        raise SystemExit(f'Gate {gate} not passed: zero matrix tasks dispatched')
raise SystemExit('No accepted isolated matrix runner: zero tasks dispatched')
