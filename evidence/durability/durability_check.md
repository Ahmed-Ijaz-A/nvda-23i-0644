# Durability check (`scripts/durability_check.sh`)

Format: `model_version | rows in state events table | total evidence JSONL lines`.

## 1. Replay stack against the mock (`-p nvda-dur -f compose.yaml -f compose.mock.yaml`), after 3 mock events

```
before:          nvda-ee6548fc548e|1|12
after restart:   nvda-ee6548fc548e|1|12
after down/up:   nvda-ee6548fc548e|1|12
DURABILITY OK: model, state and evidence survived restart and down/up
```

Only `evt-0003` was predicted. The events opened 3 s apart, and I did not set `poll_seconds: 1` in the mock config, so the agent followed the mock's slower poll hint and slept through events 1 and 2. That is a fault in how I drove the test, not in the app. The scripted rehearsal (`scripts/mock_replay.sh`) sets the poll hint and predicted 6 of 6, including across a mid-run restart (see `evidence/mock_replay/`).

After down/up the in-memory mock reset to WAITING; the agent's SQLite state (submitted `evt-0003` with its receipt, 753 bars, outbox, kv) and the evidence files were unchanged.

## 2. Main stack, offline mode (`docker compose up --build -d`)

```
after down/up:   nvda-9c58350b88d2|0|0
DURABILITY OK
```

The served model persisted through the named `models` volume. Offline mode writes no events, so the counts are 0.
