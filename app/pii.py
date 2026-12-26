"""Mask personal data before anything leaves the server.

Messages that look like addresses are not sent at all (see agent.understand); this is the second layer.
"""
import re

PHONE = r"\+?\(?\d(?:[\s().\-]{0,3}\d){6,}"  # any 7+ digits, however they are spaced
# "my name is Priya", "I am Priya", "ask for Ramesh": the word after the phrase
INTRO = (r"(?i:\b(?:my name is|name is|this is|i am|i'm|myself|ask for|call|mera naam|main)\b|मेरा नाम|என் பெயர்)"
         r"(\s+)(?!(?:not|at|in|on|out|me|the|a|an|busy|home|here|there|available|back|free|going|coming|sorry)\b)"
         r"((?:[A-Z][a-z]+|[\u0900-\u097F]+|[\u0B80-\u0BFF]+)(?:\s+[A-Z][a-z]+)?)")


def mask(text, ndr=None):
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[EMAIL]", text)
    text = re.sub(PHONE, "[PHONE]", text)
    text = re.sub(r"\d{5,}", "[NUMBER]", text)
    if ndr:
        address = ndr.get("address", {})
        known = [(part, "[ADDRESS]") for part in (address.get("line1"), address.get("landmark"), address.get("city"))]
        known += [(part, "[NAME]") for part in ndr.get("customer", {}).get("name", "").split()]
        for value, label in known:
            if value and len(value) > 2:
                text = re.sub(re.escape(value), label, text, flags=re.I)
    return re.sub(INTRO, lambda m: m.group(0)[:m.start(2) - m.start()] + "[NAME]", text)
