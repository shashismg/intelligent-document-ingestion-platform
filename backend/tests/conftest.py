import os

# Tests must never pick up a developer's .env or real credentials by accident.
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("LOG_FORMAT", "json")
