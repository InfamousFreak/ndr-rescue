"""Conversation flow. State lives in conv["state"]; every change to the TMS needs a yes (except STOP)."""
import hashlib
import re
from datetime import datetime, timedelta, timezone

from . import brands, llm, nlu, pii, writeback
from .texts import SLOTS, T
from .tms import TMSError, TMSUnavailable

IST = timezone(timedelta(hours=5, minutes=30))


def today():
    return datetime.now(IST).date()


def open_days():
    """Days we can still book: today to 3 days ahead (IST), never a Sunday."""
    days = (today() + timedelta(days=i) for i in range(4))
    return [d for d in days if d.weekday() != 6]


def bad_date(conv):
    return say(conv, "bad_date", days=", ".join(d.strftime("%d/%m") for d in open_days()))


def phone_hash(ndr):
    return hashlib.sha256(ndr.get("customer", {}).get("phone", "").encode()).hexdigest()


def say(conv, key, **kw):
    lang = conv["state"].get("lang", "en")
    ndr = conv["ndr"]
    kw.setdefault("brand", ndr.get("brand", ""))
    kw.setdefault("amount", ndr.get("cod_amount", ""))
    if "slot" in kw:
        kw["slot"] = SLOTS[lang][kw["slot"]]
    return T[lang][key].format(**kw)


def opening(store, conv):
    ndr = conv["ndr"]
    lang = ndr["customer"].get("preferred_language")
    if lang not in T:
        lang = "ta" if ndr["address"].get("city") in ("Chennai", "Coimbatore") else "en"
    brand = ndr.get("brand", "")
    lang = brands.language(store, brand, lang)
    conv["state"]["lang"] = lang
    reason = ndr["reason_code"] if ndr["reason_code"] in T[lang] else "CUSTOMER_NOT_REACHABLE"
    if reason == "COD_NOT_READY" and not brands.allows(store, brand, "prepaid"):
        reason = "COD_CASH_ONLY"  # do not offer what the brand has switched off
    hello = "hello_friendly" if brands.get(store, brand)["tone"] == "friendly" else "hello"
    return " ".join([say(conv, hello, name=ndr["customer"]["name"].split()[0]),
                     say(conv, reason), say(conv, "stop_hint")])


async def reply(store, tms, conv, text):
    """Handle one customer message. Returns the agent's replies."""
    if conv["status"] == "opted_out" or store.is_opted_out(conv["tenant"], phone_hash(conv["ndr"])):
        return []
    if conv["status"] == "human" and not nlu.is_opt_out(text):
        return []  # a person is handling this chat; STOP still works
    state = conv["state"]
    state["lang"] = brands.language(store, conv["ndr"].get("brand", ""),
                                    nlu.language(text, state.get("lang", "en")))
    try:
        out = await handle(store, tms, conv, text)
        blocked = state.get("pending", {}).get("action")
        if blocked and not brands.allows(store, conv["ndr"].get("brand", ""), blocked):
            out = hand_over(store, conv, blocked)
        out = safe(store, conv, out)
    finally:
        store.save_state(conv["id"], state)
    return [out]


def safe(store, conv, out):
    """Last check on anything going out: our text may carry words the customer typed (an address)."""
    if not nlu.is_money_ask(re.sub(r"https?://\S+", "", out)):
        return out
    for name in ("pending", "address", "draft"):  # never save it to the TMS either
        conv["state"].pop(name, None)
    store.add_event(conv["tenant"], conv["awb"], "reply_blocked", "money words")
    return say(conv, "no_promise")


def set_status(store, conv, status):
    conv["status"] = status
    store.set_status(conv["id"], status)


def hand_over(store, conv, action):
    """The brand does not let the agent do this, so a person decides."""
    conv["state"].pop("pending", None)
    set_status(store, conv, "needs_human")
    store.add_event(conv["tenant"], conv["awb"], "blocked_by_brand_rule", action)
    return say(conv, "handoff")


async def opt_out(store, tms, conv):
    store.opt_out(conv["tenant"], phone_hash(conv["ndr"]))  # remember first, even if the TMS is down
    store.add_event(conv["tenant"], conv["awb"], "opted_out")
    for name in ("pending", "draft", "address", "want_landmark", "after_address"):
        conv["state"].pop(name, None)  # nothing is left waiting for an answer
    await writeback.execute(store, tms, conv, "opt_out", {})
    set_status(store, conv, "opted_out")
    conv["state"]["outcome"] = "opt_out"
    return say(conv, "opted_out")


def understand_rules(conv, text):
    """Intent from rules alone, or None if unsure."""
    state = conv["state"]
    offset, when = nlu.day_offset(text, today()), nlu.slot(text)
    address = nlu.parse_address(text)
    in_address_flow = bool(state.get("address")) or conv["ndr"]["reason_code"] == "ADDRESS_ISSUE"
    if nlu.is_money_ask(text):
        return {"intent": "money_request"}
    if nlu.is_off_topic(text):
        return {"intent": "off_topic"}
    if address.get("line1") or address.get("pincode") or (in_address_flow and address.get("landmark")):
        return {"intent": "address", "address": address, "day_offset": offset, "slot": when}
    if nlu.is_refusal(text) and (offset is not None or when):
        return None  # "don't cancel, come tomorrow": mixed signals, let the model decide
    if nlu.is_refusal(text):
        return {"intent": "refuse"}
    if nlu.is_prepaid(text):
        return {"intent": "prepaid"}
    if offset is not None or when:
        return {"intent": "reschedule", "day_offset": offset, "slot": when}
    if nlu.is_abuse(text):
        return {"intent": "abuse"}
    # a bare yes/no is short; "bhai rehne do, ab zarurat nahi" is not one
    if (answer := nlu.yes_no(text)) and (state.get("pending") or len(text.split()) <= 3):
        return {"intent": answer}
    return None


async def understand(store, conv, text):
    if found := understand_rules(conv, text):
        return found
    if nlu.looks_like_address(text):  # never send addresses to a third party
        return {"intent": "address", "address": {"line1": text.strip(" .।")}}
    # in an address conversation any unrecognised text may be part of an address: keep it here
    if conv["ndr"]["reason_code"] == "ADDRESS_ISSUE" or conv["state"].get("address"):
        return {"intent": "unclear"}
    pending = conv["state"].get("pending", {}).get("action", "nothing")
    found = await llm.classify(pii.mask(text, conv["ndr"]),
                               f"today is {today():%A %d %B %Y} in India, "
                               f"reason={conv['ndr']['reason_code']}, awaiting confirmation of {pending}")
    if not found:
        return {"intent": "unclear"}
    store.add_event(conv["tenant"], conv["awb"], "llm_call",
                    f"{found['provider']} {found['tokens_in']} {found['tokens_out']}")
    if found.get("day_offset") is None and isinstance(found.get("weekday"), int):
        found["day_offset"] = (found["weekday"] - today().weekday()) % 7 or (0 if found["weekday"] == 6 else 7)
    if found.get("slot") not in ("morning", "afternoon", "evening"):
        found["slot"] = None
    if not isinstance(found.get("day_offset"), int):
        found["day_offset"] = None
    return found


async def handle(store, tms, conv, text):
    state = conv["state"]
    if nlu.is_opt_out(text):
        return await opt_out(store, tms, conv)

    pending = state.get("pending")
    if state.pop("want_landmark", False) and state.get("address"):
        address = nlu.parse_address(text)
        if not address.get("pincode") and not nlu.is_refusal(text) and not nlu.is_money_ask(text):
            if not nlu.has(text, r"^\W*(none|no|nahi|नहीं|இல்லை)\W*$"):
                state["address"]["landmark"] = address.get("landmark") or text.strip(" .।")[:80]
            state["landmark_asked"] = True
            return await address_step(tms, conv, {})

    found = await understand(store, conv, text)
    intent = found["intent"]

    if intent == "opt_out":
        return await opt_out(store, tms, conv)
    if pending and intent == "yes":
        return await commit(store, tms, conv, pending)
    if pending and intent == "no":
        state.pop("pending")
        state.pop("address", None)
        return say(conv, "ask_address" if pending["action"] == "address" else "clarify")

    if intent in ("address", "reschedule", "prepaid", "refuse"):
        state["unclear"] = 0
        state.pop("pending", None)
    if intent == "address":
        if found.get("day_offset") is not None and found.get("slot"):
            state["after_address"] = {"day_offset": found["day_offset"], "slot": found["slot"]}
        return await address_step(tms, conv, found["address"])
    if intent == "reschedule":
        return reschedule_step(conv, found.get("day_offset"), found.get("slot"))
    if intent == "prepaid":
        state["pending"] = {"action": "prepaid", "params": {"mode": "prepaid"}}
        return say(conv, "confirm_prepaid")
    if intent == "refuse":
        state["pending"] = {"action": "rto", "params": {"reason": "customer refused on chat"}}
        return say(conv, "confirm_rto")
    if intent == "money_request":
        store.add_event(conv["tenant"], conv["awb"], "money_request_declined")
        return say(conv, "no_promise")
    if intent == "off_topic":
        return say(conv, "redirect")
    if intent == "abuse":
        state.pop("pending", None)
        set_status(store, conv, "closed")
        state["outcome"] = "closed"
        return say(conv, "close")
    if intent == "yes" and conv["ndr"]["reason_code"] != "ADDRESS_ISSUE":
        return say(conv, "ask_when")

    state["unclear"] = state.get("unclear", 0) + 1
    if state["unclear"] >= 3:
        set_status(store, conv, "needs_human")
        return say(conv, "handoff")
    return say(conv, "clarify")


def reschedule_step(conv, offset, when):
    state = conv["state"]
    draft = state.setdefault("draft", {})
    if offset is not None:
        date = nlu.date_for(offset, today())
        draft["from_sunday"] = date.weekday() == 6
        if draft["from_sunday"]:
            date += timedelta(days=1)
        draft["date"] = date.isoformat()
    if when:
        draft["slot"] = when
    if "date" not in draft:
        return say(conv, "ask_when")
    date = datetime.fromisoformat(draft["date"]).date()
    if date not in open_days():
        del draft["date"]
        return bad_date(conv)
    if "slot" not in draft:
        if draft.get("from_sunday"):
            return say(conv, "sunday_slot", date=date.strftime("%d/%m"))
        return say(conv, "ask_slot")
    template = "sunday" if draft.get("from_sunday") else "confirm_reattempt"
    params = {"date": date.isoformat(), "slot": draft["slot"]}
    state["pending"] = {"action": "reattempt", "params": params}
    return say(conv, template, date=date.strftime("%d/%m"), slot=draft["slot"])


async def address_step(tms, conv, new):
    state = conv["state"]
    address = state.setdefault("address", {})
    address.update(new)
    old = conv["ndr"]["address"]
    pincode = address.get("pincode")
    if not pincode:
        if not new.get("line1") and address.get("landmark") and not address.get("line1"):
            pincode = old.get("pincode")  # only a landmark was added to the address on file
        else:
            return say(conv, "ask_pincode")
    serviceable = len(pincode) == 6 and pincode[0] != "0"
    if serviceable:
        try:
            serviceable = (await tms.pincode(pincode)).get("serviceable", False)
        except TMSError:
            serviceable = False
        except TMSUnavailable:
            address.pop("pincode", None)  # unchecked, so nothing is offered or written
            return say(conv, "pin_check_later", pincode=pincode)
    if not serviceable:
        address.pop("pincode", None)
        return say(conv, "bad_pincode", pincode=pincode)
    address["pincode"] = pincode
    if not address.get("landmark") and not state.get("landmark_asked"):
        state["want_landmark"] = True
        return say(conv, "ask_landmark")
    params = {"line1": address.get("line1") or old.get("line1"), "landmark": address.get("landmark", ""),
              "city": old.get("city", ""), "pincode": pincode}
    state["pending"] = {"action": "address", "params": params}
    shown = ", ".join(v for v in params.values() if v)
    return say(conv, "confirm_address", address=shown)


async def commit(store, tms, conv, pending):
    state = conv["state"]
    action, params = pending["action"], pending["params"]
    if not brands.allows(store, conv["ndr"].get("brand", ""), action):  # rules may have changed
        return hand_over(store, conv, action)
    if action == "reattempt" and datetime.fromisoformat(params["date"]).date() not in open_days():
        state.pop("pending", None)  # the yes came after that day had passed
        state.pop("draft", None)
        return bad_date(conv)
    result = await writeback.execute(store, tms, conv, action, params)
    state.pop("pending", None)
    if result["status"] == "rejected":
        set_status(store, conv, "needs_human")
        return say(conv, "failed")
    state["outcome"] = action
    state["result"] = params
    state.pop("draft", None)
    state.pop("address", None)
    if result["status"] == "pending":
        set_status(store, conv, "write_pending")
        return say(conv, "pending")
    set_status(store, conv, "resolved")
    store.mark_resolved(conv["id"])
    if action == "reattempt":
        date = datetime.fromisoformat(params["date"]).strftime("%d/%m")
        return say(conv, "done_reattempt", date=date, slot=params["slot"])
    if action == "prepaid":
        return say(conv, "done_prepaid", link=result["shipment"].get("payment_link") or "")
    out = say(conv, f"done_{action}")
    if action == "address" and (later := state.pop("after_address", None)):
        out += " " + reschedule_step(conv, later["day_offset"], later["slot"])
    return out


def remind(store, now, after_seconds):
    """One reminder for a silent customer, then hand over to the ops desk."""
    for conv in store.silent_conversations(now - after_seconds):
        if store.is_opted_out(conv["tenant"], phone_hash(conv["ndr"])):
            continue
        if conv["state"].get("reminded"):
            set_status(store, conv, "needs_human")
            store.add_event(conv["tenant"], conv["awb"], "handed_to_ops", "no reply")
        else:
            conv["state"]["reminded"] = True
            store.save_state(conv["id"], conv["state"])
            store.add_message(conv["id"], "agent", say(conv, "reminder"))
            store.add_event(conv["tenant"], conv["awb"], "reminder_sent")
