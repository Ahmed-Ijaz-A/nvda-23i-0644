# Purpose: single-command entry points (stubs; fill in P1).
.PHONY: test train up down mock-replay export-evidence
test:
	@echo "TODO P1: docker compose run --rm app pytest -q"
train:
	@echo "TODO P1: docker compose run --rm app python -m src.training.train"
up:
	@echo "TODO P1: docker compose up --build -d"
down:
	@echo "TODO P1: docker compose down   # never -v"
mock-replay:
	@echo "TODO P4: run mock scenario end-to-end"
export-evidence:
	@echo "TODO P7: bash scripts/export_evidence.sh"
