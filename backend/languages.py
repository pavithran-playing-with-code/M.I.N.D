# Which languages THIS user speaks, and which ones are therefore "someone else talking".
#
# Why this file exists: the list used to be "languages the owner doesn't speak", typed in by hand. On his
# laptop that was right. On a friend's laptop it was a disaster: a friend who speaks Hindi would have had
# EVERY ask muted, because Hindi was on the never-spoken list. Nothing here is about one person now - it
# reads "speaks" from their own profile and works out the rest.
#
# Add a language = one entry in LANGUAGES. Nothing else needs changing.
import re

from memory import profile

# Each language: what it's called, the letters only it uses, and a few of its commonest words in English
# letters (people type Hindi/Spanish in plain letters, so letters alone aren't enough).
# "chars" are Unicode ranges - whole writing systems, so no word list is needed for those.
LANGUAGES = {
    "english":    {"name": "English", "chars": "", "words": ""},
    "tamil":      {"name": "Tamil", "chars": "஀-௿", "words": ""},
    "hindi":      {"name": "Hindi", "chars": "ऀ-ॿ",
                   # Not "hai" (Whisper writes "Hi" that way), not "hum"/"sun"/"main" (real English words)
                   "words": "kaise|kya|kyun|kyon|hain|nahi|nahin|achha|accha|theek|aap|mera|meri|raha|rahe|"
                            "karo|chalo|bolo|abhi|dekho|samjha|bhai|keh|kehta|kehna|kehte|hota|hote|hoga|"
                            "honge|karna|karta|karte|mujhe|tumhe|tumhara|bohot|bahut|thoda|zyada|matlab|"
                            "waise|lekin|phir|kuch|kitna|kahan|kaun|yaar|arre|dekh|bol|jaldi|haan"},
    "telugu":     {"name": "Telugu", "chars": "ఀ-౿", "words": ""},
    "kannada":    {"name": "Kannada", "chars": "ಀ-೿", "words": ""},
    "malayalam":  {"name": "Malayalam", "chars": "ഀ-ൿ", "words": ""},
    "bengali":    {"name": "Bengali", "chars": "ঀ-৿", "words": ""},
    "gujarati":   {"name": "Gujarati", "chars": "઀-૿", "words": ""},
    "punjabi":    {"name": "Punjabi", "chars": "਀-੿", "words": ""},
    "odia":       {"name": "Odia", "chars": "଀-୿", "words": ""},
    "sinhala":    {"name": "Sinhala", "chars": "඀-෿", "words": ""},
    "marathi":    {"name": "Marathi", "chars": "ऀ-ॿ", "words": ""},   # also Devanagari
    "urdu":       {"name": "Urdu", "chars": "؀-ۿ", "words": ""},
    "arabic":     {"name": "Arabic", "chars": "؀-ۿ", "words": ""},
    "hebrew":     {"name": "Hebrew", "chars": "֐-׿", "words": ""},
    "greek":      {"name": "Greek", "chars": "Ͱ-Ͽ", "words": ""},
    "russian":    {"name": "Russian", "chars": "Ѐ-ӿ", "words": ""},
    "thai":       {"name": "Thai", "chars": "฀-๿", "words": ""},
    "chinese":    {"name": "Chinese", "chars": "一-鿿", "words": ""},
    "japanese":   {"name": "Japanese", "chars": "぀-ヿ一-鿿", "words": ""},
    "korean":     {"name": "Korean", "chars": "가-힯", "words": ""},
    "spanish":    {"name": "Spanish", "chars": "¿¡ñáéíóúü",
                   "words": "qué|dices|ahora|oye|vale|gracias|hola|estoy|pero|porque|también|muy"},
    "french":     {"name": "French", "chars": "çàâêèëîïôûùœéü",
                   "words": "pourquoi|quel|quelle|vous|oui|merci|bonjour|féminin|c'est|avec|mais"},
    "german":     {"name": "German", "chars": "ßäöü",
                   "words": "ich|nein|danke|bitte|aber|auch|sehr|schon|dinge|nicht|und|ist|das"},
    "portuguese": {"name": "Portuguese", "chars": "ãõçáâéêíóôú",
                   "words": "você|obrigado|não|muito|então|porque"},
    "italian":    {"name": "Italian", "chars": "àèéìòù",
                   "words": "perché|grazie|sono|anche|molto|questo"},
}

ALWAYS = "english"  # M.I.N.D's own language: everyone is taken to speak it, so it is never "someone else"

def spoken():
    # The languages this user speaks, lower case. "speaks" in profile.json (the Controls panel writes it).
    said = profile.get("speaks")
    if not said:
        # Not set yet: fall back to how they have M.I.N.D replying, so an upgrade keeps working with no setup
        said = profile.get("language", ALWAYS)
    if isinstance(said, str):
        said = re.split(r"[,/]|\band\b", said)
    names = {ALWAYS}
    for one in said:
        one = str(one).strip().lower()
        if one in LANGUAGES:
            names.add(one)
        else:  # they may have typed what it's called ("Tamil") rather than the key
            for key, about in LANGUAGES.items():
                if one == about["name"].lower():
                    names.add(key)
    return names

def known_names():
    return [about["name"] for key, about in LANGUAGES.items() if key != ALWAYS]

def _pattern(unspoken, speak):
    # One regex for "letters and words that belong ONLY to languages they don't speak".
    # The subtraction matters: a German speaker uses "ü", which Spanish also uses, so "ü" must not count
    # as foreign for them. Same for a word two languages share.
    ours_chars = "".join(LANGUAGES[l]["chars"] for l in speak)
    ours_words = {w for l in speak for w in LANGUAGES[l]["words"].split("|") if w}
    chars, words = "", []
    for one in unspoken:
        for bit in re.findall(r".-.|.", LANGUAGES[one]["chars"]):   # a range like "a-z", or one letter
            if bit not in ours_chars:
                chars += bit
        words += [w for w in LANGUAGES[one]["words"].split("|") if w and w not in ours_words]
    parts = []
    if chars:
        parts.append("[" + chars + "]")
    if words:
        parts.append(r"\b(" + "|".join(sorted(set(words))) + r")\b")
    if not parts:
        return None   # they speak everything M.I.N.D knows: nothing is ever another language
    return re.compile("|".join(parts), re.I)

_cache = {}

def other_language(text):
    # True when the words are in a language this user does NOT speak, so it's the room/TV talking, not them.
    if not text or not text.strip():
        return False
    speak = frozenset(spoken())
    if speak not in _cache:
        _cache[speak] = _pattern([l for l in LANGUAGES if l not in speak], speak)
    pattern = _cache[speak]
    return bool(pattern and pattern.search(text))

# ---------- "Did the hearing come back in the wrong letters?" ----------
# Groq's whisper-large-v3-turbo writes Tamil in ENGLISH letters, and it is sure of itself while doing it
# ("நாளைக்கு மழை வருமா?" came back as "Naalekku malai varumaa?", and as "4K, M.I.D.I.D.I.D.M.A"), so a
# confidence score can never catch it. What does catch it: the user speaks a language with its own letters,
# none of those letters came back, and what did come back isn't English either.
# The commonest English words plus the words commands start with - a real English ask has one of these.
COMMON_ENGLISH = ("the|an|is|are|was|were|am|be|do|does|did|can|could|will|would|should|have|has|had|"
                  "me|my|you|your|it|its|this|that|these|those|he|she|they|we|us|them|his|her|their|"
                  "what|when|where|who|which|how|why|whose|"
                  "to|of|in|on|at|for|with|from|by|about|into|over|under|up|down|out|off|again|now|then|"
                  "and|or|not|no|yes|but|if|so|just|very|much|more|some|any|all|please|thanks|thank|ok|okay|"
                  "play|pause|stop|resume|open|close|show|hide|send|tell|type|write|read|search|find|look|"
                  "set|turn|put|make|run|start|check|call|message|remind|remember|forget|delete|save|copy|"
                  "paste|move|switch|next|previous|back|volume|louder|quieter|mute|song|music|video|weather|"
                  "time|battery|screen|mail|email|note|notes|reminder|timer|project|folder|file|tab|window|"
                  "laptop|phone|mind|hey|hi|hello|sir|bro|boss|"
                  # the things M.I.N.D itself is asked for by name
                  "jarvis|mode|hud|guard|settings|offline|online|update|help|tour|usual|yesterday|"
                  "build|test|code|chat|claude|terminal|server|wifi|bluetooth|brightness|dark|light|"
                  "add|new|list|done|clear|edit|pin|repeat|replay|again|everything|nothing")
_english = None

def looks_english(text):
    # Does this read as English at all? One everyday English word is enough - a romanised Tamil or a
    # garbled "4.5.5" has none.
    global _english
    if _english is None:
        _english = re.compile(r"\b(" + COMMON_ENGLISH + r")\b", re.I)
    return bool(_english.search(text or ""))

def own_letters():
    # The letters of the writing systems this user's languages use (English adds none).
    return "".join(LANGUAGES[one]["chars"] for one in spoken())

def wrong_letters(text):
    # True when this user writes in their own letters, the hearing came back without a single one of them,
    # and it isn't English either: the words are almost certainly a romanised mis-hearing.
    letters = own_letters()
    text = (text or "").strip()
    if not letters or not text:
        return False
    if re.search("[" + letters + "]", text):
        return False   # their own letters came back: nothing wrong
    return not looks_english(text)
