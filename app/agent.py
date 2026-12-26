"""Stage 1 placeholder agent: opening message and STOP. Stage 2 replaces the brains."""
import re

from . import writeback

OPENING = {
    "en": "Hi {name}, this is Dellivery for {brand}. We couldn't deliver your order today. When should we try again?",
    "hi": "नमस्ते {name}, {brand} का आपका ऑर्डर आज डिलीवर नहीं हो पाया। हम दोबारा कब आएँ?",
    "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டரை இன்று வழங்க முடியவில்லை. மீண்டும் எப்போது வரலாம்?",
}
STOP = re.compile(r"^\W*(stop|unsubscribe)\W*$", re.I)


def opening(ndr):
    lang = ndr["customer"].get("preferred_language") or "en"
    return OPENING.get(lang, OPENING["en"]).format(name=ndr["customer"]["name"].split()[0], brand=ndr["brand"])


async def reply(store, tms, conv, text):
    if conv["status"] == "opted_out":
        return []  # never message them again
    if STOP.match(text):
        await writeback.execute(store, tms, conv, "opt_out", {})
        store.set_status(conv["id"], "opted_out")
        return ["You have been opted out. You will not get any more messages from us."]
    return ["Thanks, we have noted your message."]
