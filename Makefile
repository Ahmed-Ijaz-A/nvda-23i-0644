# Purpose: single-command entry points (all run inside the image).
.PHONY: test train up down mock-replay export-evidence
test:
	docker compose run --rm --no-deps app pytest -q
train:
	docker compose run --rm --no-deps app python -m src.training.train
up:
	docker compose up --build -d
down:
	docker compose down
mock-replay:
	bash scripts/mock_replay.sh
export-evidence:
	bash scripts/export_evidence.sh
