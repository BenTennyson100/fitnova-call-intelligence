"""Create indexes and seed the org hierarchy. Idempotent — safe to re-run."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.db import get_db, ensure_indexes

ORGS = [{"_id": 1, "name": "FitNova Sales"}]
TEAMS = [{"_id": 1, "org_id": 1, "name": "Pod Alpha"},
         {"_id": 2, "org_id": 1, "name": "Pod Bravo"}]
ADVISORS = [
    {"_id": 1, "team_id": 1, "org_id": 1, "name": "Ananya Rao",   "external_ref": "ADV-1001"},
    {"_id": 2, "team_id": 1, "org_id": 1, "name": "Rahul Menon",  "external_ref": "ADV-1002"},
    {"_id": 3, "team_id": 2, "org_id": 1, "name": "Priya Sharma", "external_ref": "ADV-1003"},
    {"_id": 4, "team_id": 2, "org_id": 1, "name": "Karan Gupta",  "external_ref": "ADV-1004"},
]


def seed(db):
    ensure_indexes(db)
    for coll, rows in [("orgs", ORGS), ("teams", TEAMS), ("advisors", ADVISORS)]:
        for r in rows:
            db[coll].update_one({"_id": r["_id"]}, {"$setOnInsert": r}, upsert=True)
    print(f"Seeded: {db.orgs.count_documents({})} org, "
          f"{db.teams.count_documents({})} teams, {db.advisors.count_documents({})} advisors.")


if __name__ == "__main__":
    seed(get_db())
