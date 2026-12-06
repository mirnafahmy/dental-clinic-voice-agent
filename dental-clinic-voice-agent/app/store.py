"""In-memory appointments and handoffs, saved to app/data/appointments.json."""

import json
from pathlib import Path

PATH = Path(__file__).parent / "data" / "appointments.json"


class Store:
    def __init__(self, path: Path = PATH) -> None:
        self.path = path
        self.data: dict[str, list[dict]] = (
            json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        )

    def add(self, collection: str, record: dict) -> dict:
        self.data.setdefault(collection, []).append(record)
        self.save()
        return record

    def all(self, collection: str) -> list[dict]:
        return self.data.get(collection, [])

    def save(self) -> None:
        """Write to disk. Call after changing a record returned by all()."""
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")


store = Store()
