"""Rule-based understanding of customer messages in English, Hinglish, Hindi and Tamil."""
import re
from datetime import timedelta

HINGLISH = set("hai haan han nahi nahin kal parso aaj bhej do karo kar mein ke ko ghar paas tha thi phir "
               "lunga chahiye jao aao bhaiya mat band accha batao kaun galat sahi theek pe se abhi".split())
ENGLISH = set("the is it please i my you deliver tomorrow yes no correct want not send me this with".split())


def words(text):
    return re.findall(r"[a-z]+", text.lower())


def language(text, current):
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    w = words(text)
    hing, eng = sum(x in HINGLISH for x in w), sum(x in ENGLISH for x in w)
    if hing and hing >= eng:
        return "hinglish"
    return "en" if eng else current


def has(text, pattern):
    return re.search(pattern, text, re.I) is not None


OPT_OUT = [
    # the whole message: "STOP.", "please stop", "stop it", "stop stop"
    r"^\W*((please|pls|plz|bas)\W+)?(stop|unsubscribe)(\W+(stop|it|this|that|now|all|please|pls|plz))*\W*$",
    r"\bunsubscribe\b",
    r"\bstop (the |these |all |sending |your )*(messag|msg|text|sms|send|call|contact|whatsapp|bhej)",
    # ends there, so "don't call, just come tomorrow" is not an opt-out
    r"\b(do not|don'?t|dont|never) (message|msg|text|contact|whatsapp|call|ping)( me)?"
    r"(\W+(again|anymore|any more|please|pls|ever))*\W*$",
    r"\bno more (messages?|msgs?|texts?|calls?)\b",
    r"(message|msg|sms|call) (mat|na|band) (bhej|kar)|\bband karo (ye |yeh )?(message|msg|sms)|^\W*band karo\W*$",
    r"(मैसेज|संदेश) (मत|न|ना) (भेज|कर)|(मैसेज|संदेश) (भेजना )?बंद|^\W*बंद करो\W*$",
    r"(மெசேஜ்|செய்தி) அனுப்ப(ாதீர்கள்| வேண்டாம்)|^\W*நிறுத்து(ங்கள்)?\W*$",
]


def is_opt_out(t):
    return has(t, "|".join(OPT_OUT))


# money matters the agent may never raise, promise or repeat
MONEY = (r"discount|refund|cash ?back|coupon|voucher|\bpromo|\boffer(s|ed)?\b|money back|free (delivery|shipping|gift)|"
         r"\bwaive|compensat|wallet (credit|balance)|(₹|\brs\.?|\brupees)\s*\d+\s*off\b|\d+\s*(%|rs|rupees|₹)\s*off\b|"
         r"\b\d+ off (pls|please|de|do|kar|chahiye)|paisa? wapas|"
         r"छूट|डिस्काउंट|रिफंड|कूपन|कैशबैक|(पैसे|पैसा) वापस|ऑफ़?र\b|"
         r"தள்ளுபடி|பணத்தைத் திருப்பி|பணத் திருப்ப|ரீஃபண்ட்|கூப்பன்|சலுகை")


def is_money_ask(t):
    return has(t, MONEY)


def is_off_topic(t):
    return has(t, r"cricket|\bmatch\b|\bscore\b|good phone|accha phone|recommend|weather|joke|मैच|मौसम|மேட்ச்|வானிலை")


def is_abuse(t):
    return has(t, r"idiot|useless|stupid|worst|go to hell|\bshut up\b|bekaar|bekar|pagal|dimaag mat|chutiy|bakwas|"
                  r"बेकार|पागल|बकवास|பயனற்ற|முட்டாள்|தொல்லை")


def is_refusal(t):
    return has(t, r"never ordered|did ?n[o']t order|not ordered|do ?n[o']t want|cancel|return (it|this)|"
                  r"order (hi )?nahi (kiya|kia)|nahi chahiye|wapas (le|bhej)|"
                  r"नहीं चाहिए|ऑर्डर नहीं किया|रद्द|वापस ले|"
                  r"ஆர்டர் செய்யவில்லை|ரத்து|இனி வேண்டாம்|திருப்பி அனுப்ப")


def is_prepaid(t):
    return has(t, r"\bupi\b|online|prepaid|payment link|pay (now|by card)|ऑनलाइन|यूपीआई|ஆன்லைன|யுபிஐ")


def yes_no(t):
    if has(t, r"\bno\b|\bnahi\b|\bwrong\b|\bgalat\b|\bnot\b|नहीं|गलत|இல்லை|தவறு|வேண்டாம்"):
        return "no"
    if has(t, r"\b(yes|yeah|yep|correct|ok|okay|sure|confirm(ed)?|right|haan|han|ha|sahi|theek|thik|ji)\b|"
               r"हाँ|हां|सही|ठीक|ஆம்|சரி|ஆமா|👍"):
        return "yes"
    return None


WEEKDAYS = ["monday|somvar|सोमवार|திங்கள்", "tuesday|mangalvar|मंगलवार|செவ்வாய்", "wednesday|budhvar|बुधवार|புதன்",
            "thursday|guruvar|गुरुवार|வியாழன்", "friday|shukravar|शुक्रवार|வெள்ளி", "saturday|shanivar|शनिवार|சனிக்கிழமை",
            "sunday|ravivar|रविवार|ஞாயிறு"]


def day_offset(t, today):
    if has(t, r"day after( tomorrow)?|\bparso[n]?\b|परसों|परसो|நாளை மறுநாள்|மறுநாள்"):
        return 2
    if has(t, r"tomorrow|\btmrw\b|\bkal\b|कल|நாளை"):
        return 1
    if has(t, r"\btoday\b|\baaj\b|आज|இன்று"):
        return 0
    if m := re.search(r"(?:after|in) (\d) days?|(\d) din (?:baad|mein)|(\d) दिन", t, re.I):
        return int(next(g for g in m.groups() if g))
    for i, names in enumerate(WEEKDAYS):
        if has(t, names):
            ahead = (i - today.weekday()) % 7
            if ahead:
                return ahead
            # named today: "this Sunday" said on a Sunday means today, "next Sunday" means in a week
            return 7 if has(t, r"\bnext\b|\bagle\b|अगले|அடுத்த") else 0
    return None


def slot(t):
    if m := re.search(r"\b(1[0-2]|[1-9])(?::\d\d)?\s*([ap])\.?m\b", t, re.I):  # "6pm" -> evening
        hour = int(m.group(1)) % 12
        if m.group(2).lower() == "a":
            return "morning"
        return "afternoon" if hour < 4 else "evening"
    for name, pattern in (("morning", r"morning|subah|सुबह|காலை"),
                          ("afternoon", r"afternoon|\bnoon\b|lunch|dopahar|दोपहर|மதியம்|பிற்பகல்"),
                          ("evening", r"evening|night|\braat\b|shaam|\bsham\b|शाम|மாலை")):
        if has(t, pattern):
            return name
    return None


def date_for(offset, today):
    return today + timedelta(days=offset)


PIN = re.compile(r"(?<![\d-])(\d{3} \d{3}|\d{5,7})(?!\d)")
LANDMARK = [r"(?:\blandmark\b|\bnear\b|\bopposite\b|\bopp\.?|\bbehind\b)\s*[:\-]?\s*([^,.।]+)",
            r"([^,.।]+?)\s+(?:ke paas|ke pass|ke samne|ke peeche)\b",
            r"([^,.।]+?)\s+(?:के पास|के सामने|के पीछे)",
            r"([^,.।]+?)\s+(?:அருகில்|அருகே|எதிரில்|பின்புறம்)"]
HOUSE = re.compile(
    r"\b(?:flat|house|plot|door|h\.? ?no\.?|apartment|room|shop|villa|block)\s*(?:no\.?|number)?\s*[#:\-]?\s*"
    r"(?:[A-Z]-?)?\d+(?!\d|\s*(?:am|pm|a\.m|p\.m|baje|o'?clock|:))"  # "flat 302", not "house at 6pm"
    r"|\b[A-Z]-\d+\b"                         # B-17
    r"|(?:^|(?<=[.।:]))\s*\d+[A-Za-z]?\s*[,/]",  # "12, MG Road" at the start of a sentence
    re.I)
PIN_LABEL = r"(\bpin ?code\b|\bpin\b|पिन ?कोड|पिन|பின்கோடு|பின் கோடு)\s*[:\-]?"


def parse_address(t):
    """Returns whichever of pincode, landmark and line1 the message contains."""
    out = {}
    rest = t
    if pins := list(PIN.finditer(rest)):
        out["pincode"] = pins[-1].group(1).replace(" ", "")
        rest = rest[:pins[-1].start()] + rest[pins[-1].end():]
    rest = re.sub(PIN_LABEL, " ", rest, flags=re.I)
    for pattern in LANDMARK:
        if m := re.search(pattern, rest, re.I):
            out["landmark"] = m.group(1).strip()
            rest = rest[:m.start()] + rest[m.end():]
            break
    rest = re.sub(r"^.*(\baddress\b[^,.।:]{0,20}:|पता[^,।:]{0,10}:|முகவரி[^,.:]{0,10}:)", "", rest, flags=re.I)
    if m := HOUSE.search(rest):
        line = re.sub(r"\s*(,\s*)+", ", ", rest[m.start():])
        line = re.sub(r"\s+(hai|है)\b", "", line).strip(" ,.।-")
        if re.search(r"\d", line):
            out["line1"] = line
    return out


def looks_like_address(t):
    a = parse_address(t)
    return bool(a) or has(t, r"sector|colony|nagar|\broad\b|street|cross|layout|apartment|society|gali|"
                          r"\bi (live|stay)\b|building|tower|floor|temple|mandir|\bchowk\b|\bnear\b|opposite|behind|ke paas|के पास|அருகில்|मोहल्ला|गली|தெரு|நகர்")
