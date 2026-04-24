from app.moderation import decide_comment, detect_language, is_emoji_only


def test_detect_language_cyrillic_ukrainian():
    assert detect_language("Дякую, яка ціна?") == "uk"


def test_detect_language_cyrillic_russian():
    assert detect_language("Спасибо, какая цена?") == "ru"


def test_casino_comment_is_hidden():
    decision = decide_comment(
        "Big casino bonus here https://example.com",
        user_stopwords=[],
        user_allowed_words=[],
    )

    assert decision.action == "hide"
    assert "casino_terms" in decision.reason


def test_promo_handle_comment_is_hidden_with_casino_context():
    decision = decide_comment(
        "Casino bonus code: WIN100 @lucky_slots",
        user_stopwords=[],
        user_allowed_words=[],
    )

    assert decision.action == "hide"
    assert "promo_code" in decision.reason
    assert "handle" in decision.reason


def test_stopword_translation_hides_russian_comment():
    decision = decide_comment(
        "Это полный скам",
        user_stopwords=["scam"],
        user_allowed_words=[],
    )

    assert decision.action == "hide"
    assert decision.reason == "user_stopword_match"


def test_allowed_list_wins_before_stopwords():
    decision = decide_comment(
        "casino royale question",
        user_stopwords=["casino"],
        user_allowed_words=["casino royale"],
    )

    assert decision.action == "reply"
    assert decision.reason == "allowed_list_match"


def test_emoji_only_replies():
    assert is_emoji_only("🔥🔥")
    decision = decide_comment("🔥🔥", user_stopwords=[], user_allowed_words=[])
    assert decision.action == "reply"
    assert decision.reply_text
