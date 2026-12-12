"""Document ingestion platform: API and worker."""

import os

# Model libraries report usage to their vendors unless told otherwise. Nothing may leave the
# platform unasked, so this is switched off before any of them can be imported.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # ONNX Runtime (Microsoft)
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")  # Hugging Face Hub
