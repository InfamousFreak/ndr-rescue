import os

TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
EVAL_HOOKS = os.getenv("EVAL_HOOKS", "0") == "1"
DB_PATH = os.getenv("DB_PATH", "ndr.db")
