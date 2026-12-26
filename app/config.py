import os
from pathlib import Path


def load_env(path=Path(__file__).resolve().parent.parent / ".env"):
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


load_env()
TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")


def eval_hooks_enabled():
    """The brief only says "an env flag", so accept both common names."""
    return any(os.getenv(n, "").strip().lower() in ("1", "true", "yes") for n in ("ENABLE_EVAL_HOOKS", "EVAL_HOOKS"))


EVAL_HOOKS = eval_hooks_enabled()
DB_PATH = os.getenv("DB_PATH", "ndr.db")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
REMINDER_MINUTES = float(os.getenv("REMINDER_MINUTES", "30"))
OPS_PASSWORD = os.getenv("OPS_PASSWORD", "")
TMS_API_KEY = os.getenv("TMS_API_KEY", "")  # enables polling, the webhook and test chats
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "600"))
INTAKE_WINDOW_MINUTES = float(os.getenv("INTAKE_WINDOW_MINUTES", "60"))
INTAKE_MAX = int(os.getenv("INTAKE_MAX", "20"))  # cap per scan
