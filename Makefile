.PHONY: up down build logs ps test eval bench benchmark seed clean

up:
	@test -f .env || cp .env.example .env
	docker compose up --build -d

down:
	docker compose down

build:
	@test -f .env || cp .env.example .env
	docker compose build

logs:
	docker compose logs -f

ps:
	docker compose ps

seed:
	docker compose exec -T backend python -m scripts.generate_seed_corpus --output-dir /app/data/corpus --ingest

test:
	docker compose exec -T backend pytest -v --tb=short

eval:
	docker compose exec -T backend python -m evals.run_evals --provider auto

bench: benchmark

benchmark:
	docker compose exec -T backend python -m benchmarks.run_benchmarks --users 10 --provider auto

clean:
	docker compose down -v --remove-orphans
