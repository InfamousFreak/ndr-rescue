"""Per-brand rules: tone of the greeting, what the agent may change, and reply languages."""
TONES = ["formal", "friendly"]
ACTIONS = ["reattempt", "address", "prepaid", "rto"]  # opt-out is always allowed: it is the law
LANGUAGES = ["en", "hinglish", "hi", "ta"]
KNOWN = ["Bewakoof", "boAt", "Bombay Shaving Co", "Lenskart Lite", "Mamaearth", "Plum", "Snitch",
         "Sugar Cosmetics", "The Souled Store", "Wakefit"]
DEFAULT = {"tone": "formal", "actions": ACTIONS, "languages": LANGUAGES}


def get(store, brand):
    return DEFAULT | (store.brand_settings().get(brand) or {})


def allows(store, brand, action):
    return action == "opt_out" or action in get(store, brand)["actions"]


def language(store, brand, wanted):
    allowed = get(store, brand)["languages"]
    return wanted if wanted in allowed else ("en" if "en" in allowed else allowed[0])
