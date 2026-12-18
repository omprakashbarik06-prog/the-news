.PHONY: help install init verify ingest stats export test lint clean

help:
	@echo "install  install package + dev deps"
	@echo "init     create the database and register sources"
	@echo "verify   fetch every enabled source once and report"
	@echo "ingest   run the pipeline (24h window)"
	@echo "stats    database contents"
	@echo "export   write data/edition.jsonl for the editorial stage"
	@echo "test     run the offline test suite"
	@echo "clean    remove the local database and cache"

install:
	pip install -e ".[dev]"

init:
	paperd init

verify:
	paperd sources verify --limit 5

ingest:
	paperd ingest --since 24h

stats:
	paperd stats

export:
	paperd export --out data/edition.jsonl --since 48h --min-words 120

test:
	pytest -q

lint:
	ruff check src tests

clean:
	rm -rf data
