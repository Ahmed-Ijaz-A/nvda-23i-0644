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
	@echo "TODO P4: run mock scenario end-to-end"
export-evidence:
	bash scripts/export_evidence.sh
