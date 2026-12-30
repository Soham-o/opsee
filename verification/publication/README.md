# Publication gate

Scans the complete Git history. See `docs/PUBLICATION_GATE.md` for the results.

```bash
pip install detect-secrets==1.5.0
cd verification/publication && npm ci --ignore-scripts && cd ../..
python verification/publication/gate.py
```

A finding is closed only by an exact, explained entry in `reviewed-findings.json`.
