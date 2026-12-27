from jiang_theatre.beats.signals import beat_signals, signal_evidence


def test_tags_follow_fixed_priority_and_count_keyword_hits() -> None:
    assert beat_signals("他砸碎杯子，竟然说出真名。她找到证据，哭着说对不起。") == (
        ("conflict", 1),
        ("reveal", 2),
        ("secret", 1),
        ("breakdown", 2),
        ("discovery", 1),
        ("action", 1),
    )


def test_overlap_is_counted_once_per_tag_and_priority_is_stable() -> None:
    text = "原来我发现了秘密，必须找到证据。"
    assert beat_signals(text) == beat_signals(text)
    assert beat_signals(text) == (("reveal", 1), ("secret", 2), ("decision", 1), ("discovery", 3))


def test_other_families_and_action_marker_are_separate_hits() -> None:
    assert beat_signals("△她转身，走向门口。") == (("action", 3),)
    assert beat_signals("我在，别怕，我会陪你，谢谢你，我喜欢你。") == (("tender", 5),)
    assert beat_signals("你等着，不会放过你，记住，好自为之。") == (("closure", 4),)
    assert beat_signals("我要签字，决定答应，必须拒绝。") == (("decision", 6),)


def test_negative_question_hypothesis_and_quotes_are_ignored() -> None:
    assert beat_signals("我没有砸东西。你要签字吗？如果你找到证据就告诉我。") == ()
    assert beat_signals("她说：“我喜欢你，等着，砸碎证据。”随后转身。") == (("action", 1),)
    assert beat_signals("他不再哭了。她没有说对不起。") == ()


def test_long_text_and_multiline_unclosed_quote() -> None:
    assert beat_signals("平静。" * 500 + "秘密") == (("secret", 1),)
    assert beat_signals("秘密" + "平静" * 100_000) == (("secret", 1),)
    assert beat_signals("她说：“等着，秘密\n然后发现证据。”随后转身。") == (("action", 1),)


def test_evidence_offsets_keep_original_unicode_coordinates() -> None:
    text = "🚉。“台词里有秘密。”她后来发现证据。"
    evidence = signal_evidence(text)
    assert evidence == (
        ("secret", 1, text.index("证据"), text.index("证据") + 2),
        ("discovery", 1, text.index("发现"), text.index("发现") + 2),
    )
    assert all(
        text[start:end] == expected
        for (_, _, start, end), expected in zip(evidence, ("证据", "发现"), strict=True)
    )
    marked = "△她转身"
    action = signal_evidence(marked)[0]
    assert action == ("action", 2, 2, 4) and marked[action[2] : action[3]] == "转身"
    assert beat_signals("") == ()


def test_brackets_never_count_as_motion_and_quoted_dialogue_is_not_action() -> None:
    assert beat_signals("（夜雨。窗边一盏灯。）") == ()
    assert beat_signals("（她没有拿起手机。）") == ()
    assert signal_evidence("（窗外下雨。她转身。）") == (("action", 1, 7, 9),)
    assert beat_signals("他在读“她说‘证据’与秘密”。") == ()
    assert beat_signals("我在站台等车。身份证在包里。让我签的字。") == ()


def test_english_contractions_and_sentence_boundaries() -> None:
    assert beat_signals("I didn't find evidence. She found proof. He freezes!") == (
        ("secret", 1),
        ("discovery", 1),
        ("reaction", 1),
    )
    assert beat_signals("If she decides, I must leave. Do you love me? Thank you!") == (
        ("tender", 1),
    )
    assert beat_signals("你签字？她看见证据。") == (("secret", 1), ("discovery", 1))
