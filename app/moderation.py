from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


SUPPORTED_LANGUAGES = {"en", "ru", "uk", "es", "fr", "de", "pt", "it", "ar", "tr", "pl"}

CASINO_TERMS = {
    "en": {"casino", "slots", "jackpot", "bonus", "bet", "betting", "wager", "roulette", "poker"},
    "ru": {"казино", "слоты", "джекпот", "бонус", "ставки", "рулетка", "покер"},
    "uk": {"казино", "слоти", "джекпот", "бонус", "ставки", "рулетка", "покер"},
    "es": {"casino", "tragamonedas", "bono", "apuestas", "ruleta", "poker"},
    "fr": {"casino", "machines a sous", "bonus", "pari", "roulette", "poker"},
    "de": {"casino", "spielautomat", "bonus", "wetten", "roulette", "poker"},
    "pt": {"cassino", "slots", "bonus", "apostas", "roleta", "poker"},
    "it": {"casino", "slot", "bonus", "scommesse", "roulette", "poker"},
    "tr": {"casino", "slot", "bonus", "bahis", "rulet", "poker"},
    "pl": {"kasyno", "sloty", "bonus", "zaklady", "ruletka", "poker"},
}

SCAM_TERMS = {
    "en": {"crypto giveaway", "airdrop", "double your money", "work from home", "free money", "investment"},
    "ru": {"раздача крипты", "удвой деньги", "работа из дома", "бесплатные деньги", "инвестиции"},
    "uk": {"роздача крипти", "подвой гроші", "робота з дому", "безкоштовні гроші", "інвестиції"},
    "es": {"dinero gratis", "inversion", "trabaja desde casa"},
    "fr": {"argent gratuit", "investissement", "travail a domicile"},
    "de": {"kostenloses geld", "investition", "heimarbeit"},
    "pt": {"dinheiro gratis", "investimento", "trabalhe em casa"},
}

STOPWORD_TRANSLATIONS = {
    "spam": {"ru": "спам", "uk": "спам", "es": "spam", "fr": "spam", "de": "spam", "pt": "spam"},
    "casino": {"ru": "казино", "uk": "казино", "es": "casino", "fr": "casino", "de": "casino", "pt": "cassino"},
    "bet": {"ru": "ставка", "uk": "ставка", "es": "apuesta", "fr": "pari", "de": "wette", "pt": "aposta"},
    "bonus": {"ru": "бонус", "uk": "бонус", "es": "bono", "fr": "bonus", "de": "bonus", "pt": "bonus"},
    "scam": {"ru": "скам", "uk": "скам", "es": "estafa", "fr": "arnaque", "de": "betrug", "pt": "golpe"},
    "telegram": {"ru": "телеграм", "uk": "телеграм", "es": "telegram", "fr": "telegram", "de": "telegram", "pt": "telegram"},
    "whatsapp": {"ru": "ватсап", "uk": "ватсап", "es": "whatsapp", "fr": "whatsapp", "de": "whatsapp", "pt": "whatsapp"},
}

POSITIVE_EMOJI = {"👍", "❤️", "❤", "🔥", "😍", "👏", "🙌", "😊", "🙂", "💯", "✅", "🤩"}
NEGATIVE_EMOJI = {"😡", "🤬", "👎", "😢", "😭", "😞", "😠"}

URL_RE = re.compile(r"https?://|www\.|t\.me/|wa\.me/|bit\.ly|tinyurl", re.IGNORECASE)
HANDLE_RE = re.compile(r"(^|\s)[@#][\w.]{4,}", re.IGNORECASE)
PROMO_RE = re.compile(r"promo\s*code|promocode|bonus\s*code|code\s*[:=]", re.IGNORECASE)


@dataclass(frozen=True)
class ModerationDecision:
    action: str
    language: str
    reason: str
    confidence: float
    reply_text: str | None = None


def normalize_text(text: str) -> str:
    lowered = text.casefold()
    return unicodedata.normalize("NFKC", lowered)


def detect_language(text: str, default: str = "en") -> str:
    sample = text.strip()
    if not sample:
        return default if default in SUPPORTED_LANGUAGES else "en"
    cyrillic = sum(1 for ch in sample if "\u0400" <= ch <= "\u04ff")
    arabic = sum(1 for ch in sample if "\u0600" <= ch <= "\u06ff")
    latin = sum(1 for ch in sample if "a" <= ch.casefold() <= "z")
    if arabic:
        return "ar"
    if cyrillic:
        if any(ch in sample.casefold() for ch in ("і", "ї", "є", "ґ")):
            return "uk"
        return "ru"
    lowered = sample.casefold()
    if any(word in lowered for word in ("gracias", "hola", "precio", "cuanto", "envío", "envio")):
        return "es"
    if any(word in lowered for word in ("merci", "bonjour", "prix", "combien")):
        return "fr"
    if any(word in lowered for word in ("danke", "preis", "wie viel", "hallo")):
        return "de"
    if any(word in lowered for word in ("obrigado", "preço", "quanto", "ola", "olá")):
        return "pt"
    if any(word in lowered for word in ("ciao", "prezzo", "quanto costa")):
        return "it"
    if any(word in lowered for word in ("merhaba", "fiyat", "tesekkur", "teşekkür")):
        return "tr"
    if latin:
        return "en"
    return default if default in SUPPORTED_LANGUAGES else "en"


def is_emoji_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x1F000 <= code <= 0x1FAFF
        or 0x2600 <= code <= 0x27BF
        or unicodedata.category(ch) in {"So", "Sk"}
    )


def is_emoji_only(text: str) -> bool:
    chars = [ch for ch in text.strip() if not ch.isspace()]
    if not chars:
        return False
    meaningful = [ch for ch in chars if unicodedata.category(ch)[0] not in {"M", "P"}]
    return bool(meaningful) and all(is_emoji_char(ch) for ch in meaningful)


def emoji_sentiment(text: str) -> str:
    chars = set(text)
    if chars & NEGATIVE_EMOJI:
        return "negative"
    if chars & POSITIVE_EMOJI:
        return "positive"
    return "neutral"


def translated_stopwords(stopwords: list[str], language: str) -> set[str]:
    terms: set[str] = set()
    for word in stopwords:
        clean = normalize_text(word.strip())
        if not clean:
            continue
        terms.add(clean)
        translated = STOPWORD_TRANSLATIONS.get(clean, {}).get(language)
        if translated:
            terms.add(normalize_text(translated))
    return terms


def contains_any(text: str, terms: set[str]) -> bool:
    normalized = normalize_text(text)
    return any(term and term in normalized for term in terms)


def generate_reply(language: str, *, emoji_only: bool = False, sentiment: str = "neutral") -> str:
    replies = {
        "en": {
            "default": "Thanks for your comment! We will get back to you shortly.",
            "emoji": "Thanks for the reaction! 🙌",
            "negative": "Thanks for the feedback. We will check it carefully.",
        },
        "ru": {
            "default": "Спасибо за комментарий! Скоро ответим подробнее.",
            "emoji": "Спасибо за реакцию! 🙌",
            "negative": "Спасибо за обратную связь. Мы внимательно это проверим.",
        },
        "uk": {
            "default": "Дякуємо за коментар! Скоро відповімо детальніше.",
            "emoji": "Дякуємо за реакцію! 🙌",
            "negative": "Дякуємо за відгук. Ми уважно це перевіримо.",
        },
        "es": {
            "default": "Gracias por tu comentario. Te responderemos pronto.",
            "emoji": "Gracias por tu reacción! 🙌",
            "negative": "Gracias por tus comentarios. Lo revisaremos con atención.",
        },
        "fr": {
            "default": "Merci pour votre commentaire. Nous vous répondrons bientôt.",
            "emoji": "Merci pour votre réaction ! 🙌",
            "negative": "Merci pour votre retour. Nous allons vérifier cela avec attention.",
        },
        "de": {
            "default": "Danke für deinen Kommentar. Wir melden uns bald.",
            "emoji": "Danke für deine Reaktion! 🙌",
            "negative": "Danke für dein Feedback. Wir prüfen das sorgfältig.",
        },
        "pt": {
            "default": "Obrigado pelo comentário. Responderemos em breve.",
            "emoji": "Obrigado pela reação! 🙌",
            "negative": "Obrigado pelo feedback. Vamos verificar com atenção.",
        },
        "it": {
            "default": "Grazie per il commento. Ti risponderemo presto.",
            "emoji": "Grazie per la reazione! 🙌",
            "negative": "Grazie per il feedback. Lo controlleremo con attenzione.",
        },
        "tr": {
            "default": "Yorumunuz için teşekkürler. Kısa süre içinde yanıtlayacağız.",
            "emoji": "Tepkiniz için teşekkürler! 🙌",
            "negative": "Geri bildiriminiz için teşekkürler. Bunu dikkatle kontrol edeceğiz.",
        },
        "ar": {
            "default": "شكرا لتعليقك! سنرد عليك قريبا.",
            "emoji": "شكرا على التفاعل! 🙌",
            "negative": "شكرا لملاحظتك. سنراجع ذلك بعناية.",
        },
    }
    pack = replies.get(language, replies["en"])
    if emoji_only:
        key = "negative" if sentiment == "negative" else "emoji"
        return pack[key]
    return pack["default"]


def decide_comment(
    text: str,
    *,
    user_stopwords: list[str],
    user_allowed_words: list[str],
    default_language: str = "en",
) -> ModerationDecision:
    language = detect_language(text, default=default_language)
    normalized = normalize_text(text)

    allowed = {normalize_text(item.strip()) for item in user_allowed_words if item.strip()}
    if allowed and contains_any(text, allowed):
        return ModerationDecision("reply", language, "allowed_list_match", 0.7, generate_reply(language))

    stopwords = translated_stopwords(user_stopwords, language)
    if stopwords and contains_any(text, stopwords):
        return ModerationDecision("hide", language, "user_stopword_match", 0.92)

    casino_terms = set(CASINO_TERMS.get(language, set())) | set(CASINO_TERMS["en"])
    scam_terms = set(SCAM_TERMS.get(language, set())) | set(SCAM_TERMS["en"])
    risk_score = 0.0
    reasons: list[str] = []
    if contains_any(text, {normalize_text(term) for term in casino_terms}):
        risk_score += 0.65
        reasons.append("casino_terms")
    if contains_any(text, {normalize_text(term) for term in scam_terms}):
        risk_score += 0.5
        reasons.append("scam_terms")
    if URL_RE.search(text):
        risk_score += 0.2
        reasons.append("link")
    if HANDLE_RE.search(text):
        risk_score += 0.15
        reasons.append("handle")
    if PROMO_RE.search(text):
        risk_score += 0.2
        reasons.append("promo_code")
    if risk_score >= 0.7:
        return ModerationDecision("hide", language, "+".join(reasons), min(risk_score, 0.99))

    if is_emoji_only(text):
        sentiment = emoji_sentiment(text)
        return ModerationDecision(
            "reply",
            language,
            f"emoji_only_{sentiment}",
            0.75,
            generate_reply(language, emoji_only=True, sentiment=sentiment),
        )

    if not normalized:
        return ModerationDecision("ignore", language, "empty_comment", 0.8)

    return ModerationDecision("reply", language, "normal_comment", 0.55, generate_reply(language))
