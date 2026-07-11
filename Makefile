# FitNova Call Intelligence — one-command demo.
# `make demo` runs the whole loop with NO models (mock transcriber + baseline
# analyzer), so a reviewer needs only Python + a local MongoDB. Real Whisper +
# Phi-3 are opt-in via `make real` (see README).

.PHONY: demo install up seed generate run real api clean

demo: install up seed generate run api   ## full demo: check mongo -> seed -> calls -> pipeline -> dashboard

install:            ## install python deps
	pip install -r requirements.txt

up:                 ## verify local MongoDB is reachable (see README to install/start it)
	@python -c "import config, pymongo; pymongo.MongoClient(config.MONGO_URI, serverSelectionTimeoutMS=3000).admin.command('ping'); print('MongoDB ready at', config.MONGO_URI)" \
		|| (echo "MongoDB is not reachable at MONGO_URI - start your local MongoDB first (see README)"; exit 1)

seed:               ## create indexes + seed org/teams/advisors
	python scripts/init_db.py

generate:           ## render synthetic stereo calls (+ ground truth)
	python scripts/generate_synthetic_calls.py

run:                ## process every call — mock transcriber + baseline analyzer
	TRANSCRIBER=mock ANALYZER=mock python scripts/run.py

real:               ## opt-in: real ASR + LLM (needs faster-whisper + Ollama running phi3:14b)
	TRANSCRIBER=whisper ANALYZER=ollama python scripts/run.py

api:                ## serve dashboard + API at http://localhost:8000
	@echo "Dashboard -> http://localhost:8000"
	uvicorn src.api:app --host 0.0.0.0 --port 8000

clean:              ## drop the demo database + remove generated calls
	python -c "import config, pymongo; pymongo.MongoClient(config.MONGO_URI).drop_database(config.MONGO_DB); print('dropped database:', config.MONGO_DB)"
	rm -f data/calls/*.wav data/calls/*.json data/calls/index.json
