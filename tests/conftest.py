import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    """Tests never call a real AI service, even when .env has the keys."""
    from app import config
    real = config.env
    monkeypatch.setattr(config, "env", lambda name, default="": default if "_API_KEY" in name else real(name, default))
