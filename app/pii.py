"""Mask personal data before anything leaves the server."""
import re


def mask(text, ndr=None):
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<EMAIL>", text)
    text = re.sub(r"\+?\d[\d\s-]{8,}\d", "<PHONE>", text)
    text = re.sub(r"\d{5,}", "<NUMBER>", text)
    if ndr:
        secrets = ndr.get("customer", {}).get("name", "").split()
        address = ndr.get("address", {})
        secrets += [address.get("line1", ""), address.get("city", "")]
        for s in filter(lambda s: len(s) > 2, secrets):
            text = re.sub(re.escape(s), "<PII>", text, flags=re.I)
    return text
