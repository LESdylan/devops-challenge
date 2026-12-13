"""Numbers worth comparing between solutions, not only pass or fail."""
import json


class Metrics:
    def __init__(self, path):
        self.path = path
        self.values = {}

    def record(self, name, value, unit=""):
        self.values[name] = {"value": value, "unit": unit}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        merged = json.loads(self.path.read_text()) if self.path.exists() else {}
        merged.update(self.values)
        self.path.write_text(json.dumps(merged, indent=2, sort_keys=True) + "\n")
