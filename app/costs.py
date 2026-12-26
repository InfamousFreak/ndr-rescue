"""What the pilot spends, in rupees. Prices checked 27 Dec 2026 from third-party trackers;
confirm them on the vendors' own pages before quoting to finance."""
USD_INR = 92.9
LLM_USD_PER_MILLION = {"gemini": (0.25, 1.50), "groq": (0.075, 0.30)}  # input, output
WHATSAPP_TEMPLATE_INR = 0.115 * 1.18  # India utility template plus 18% GST
TARGET_INR = 10.0  # the client needs "a story for finance" above this


def llm_inr(provider, tokens_in, tokens_out):
    price_in, price_out = LLM_USD_PER_MILLION.get(provider, max(LLM_USD_PER_MILLION.values()))
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000 * USD_INR


def summarise(llm_calls, templates, rescued):
    """llm_calls: [(provider, tokens_in, tokens_out)]. templates: business-initiated messages sent."""
    ai = sum(llm_inr(*c) for c in llm_calls)
    messaging = templates * WHATSAPP_TEMPLATE_INR
    return {"ai_inr": round(ai, 4), "messaging_inr": round(messaging, 4), "total_inr": round(ai + messaging, 4),
            "per_rescue_inr": round((ai + messaging) / rescued, 3) if rescued else None,
            "templates": templates, "llm_calls": len(llm_calls),
            "llm_tokens": sum(c[1] + c[2] for c in llm_calls), "target_inr": TARGET_INR}
