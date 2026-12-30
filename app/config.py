"""Settings, read once from the environment and the local .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
COMPANY = "Haven Works"      # who the invoices must be addressed to (invented)
MAX_BYTES = 4_000_000
MAX_PAGES = 8


def env(name, default=""):
    """A real environment variable wins over .env. Read each time, so a key added later works without a restart."""
    if os.environ.get(name):
        return os.environ[name].strip()
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name and value.strip():
                return value.strip().strip("\"'")
    return default


PUBLIC = env("PUBLIC") == "1"          # on a small shared server: fewer PDF helpers, so less memory
