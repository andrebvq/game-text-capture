"""Merging per-frame lines into distinct lines (assessment R2-01, R2-03, R2-04)."""
from gametext.dedup import merge_lines


def e(t, jp, speaker="A", complete=1, file=None, idx=0, screen="dialogue"):
    return {"t": float(t), "file": file or f"{t}.jpg", "idx": idx, "screen": screen, "speaker": speaker,
            "japanese": jp, "reading": f"r:{jp}", "english": f"en:{jp}", "complete": complete}


def texts(entries):
    return [o["japanese"] for o in merge_lines(entries)]


# --- what must still merge ---------------------------------------------------------------------
def test_typing_line_keeps_the_finished_text():
    out = merge_lines([e(1, "今日は"), e(2, "今日はいい天気"), e(3, "今日はいい天気ですね。")])
    assert [o["japanese"] for o in out] == ["今日はいい天気ですね。"]
    assert out[0]["first_seen"] == 1 and out[0]["frames"] == 3
    assert out[0]["t"] == 3 and out[0]["file"] == "3.jpg"         # t and file are the same frame


def test_typing_that_pauses_at_punctuation_still_merges():
    assert texts([e(1, "若様！", "???"), e(2, "若様！　セレノア様！", "？？？")]) == ["若様！　セレノア様！"]


def test_one_character_fragment_merges():
    assert texts([e(1, "よ", complete=0), e(2, "よろしく頼む。")]) == ["よろしく頼む。"]   # R2-03 (c)


def test_repeats_merge_any_time_later_and_keep_order():
    lines = [e(1, "はい。"), e(2, "行こう！")] + [e(3 + i, f"台詞{i}番目です。") for i in range(50)] + \
            [e(60, "はい。"), e(61, "行こう!")]
    out = texts(lines)
    assert out[:2] == ["はい。", "行こう！"] and len(out) == 52


def test_backlog_repeat_with_missing_speaker_merges():
    out = merge_lines([e(1, "降伏しろ。", "セレノア"), e(5, "降伏しろ。", "", screen="backlog")])
    assert len(out) == 1 and out[0]["speaker"] == "セレノア"


def test_near_identical_readings_merge_and_majority_wins():
    out = merge_lines([e(1, "今日はいい天気ですね。"), e(2, "今日はいい天気ですねぇ。"),
                       e(3, "今日はいい天気ですね。"), e(4, "今日はいい天気ですね。")])
    assert [o["japanese"] for o in out] == ["今日はいい天気ですね。"]                 # R2-04: not the minority
    assert out[0]["reading"] == "r:今日はいい天気ですね。" and out[0]["variants"] == 2


# --- what must not merge (R2-01) -----------------------------------------------------------------
def test_never_merge_two_lines_of_one_frame():
    f = "tut.jpg"
    assert len(texts([e(1, "1.青のパネル … 移動可能な範囲（敵の射程外）", "", file=f, idx=1),
                      e(1, "2.紫のパネル … 移動可能な範囲（敵の射程内）", "", file=f, idx=2)])) == 2
    assert len(texts([e(1, "行動順", "", file=f, idx=0),
                      e(1, "行動順は、画面下部の「ATバー」に表示されます。", "", file=f, idx=2)])) == 2


def test_heading_and_body_on_different_frames_stay_apart():
    assert len(texts([e(1, "アクション", "", idx=0),
                      e(2.4, "アクションとアイテムは1回のコマンドでいずれか1種類のみ実行可能です。", "", idx=2)])) == 2
    assert len(texts([e(1, "メインメニューに「ユニット一覧」が追加されました。", "", idx=0),
                      e(3, "メインメニュー", "", idx=0)])) == 2


def test_short_reply_and_longer_line_by_another_speaker_stay_apart():
    assert len(texts([e(1, "はい", "セレノア"), e(2, "はいはい、わかったよ。", "ジーラ")])) == 2
    assert len(texts([e(1, "We", "A"), e(2, "Well, that was fast.", "B")])) == 2


def test_same_text_from_two_speakers_is_two_lines():
    out = merge_lines([e(1, "ありがとう。", "セレノア"), e(9, "ありがとう。", "フレデリカ")])
    assert [o["speaker"] for o in out] == ["セレノア", "フレデリカ"]


def test_different_numbers_stay_apart():
    assert len(texts([e(1, "カレーの素 ×2", ""), e(2, "カレーの素 ×3", "")])) == 2
    assert len(texts([e(1, "You got 5 gold coins.", ""), e(2, "You got 6 gold coins.", "")])) == 2


def test_fragment_far_from_any_continuation_is_not_merged():
    assert len(texts([e(1, "では、", complete=0), e(30, "では、出発しよう。")])) == 2


# --- completeness (R2-03) ------------------------------------------------------------------------
def test_complete_line_is_never_downgraded_by_a_joined_capture():
    """A finished sentence captured with the next line's first characters: keep the finished one."""
    out = merge_lines([e(1, "威勢の良さは立派だが。", complete=1),
                       e(1.5, "威勢の良さは立派だが。どうなさい", complete=0)])
    assert [(o["japanese"], o["complete"]) for o in out] == [("威勢の良さは立派だが。", 1)]


def test_fragment_takes_completeness_of_finished_line():
    out = merge_lines([e(1, "今日は", complete=0), e(2, "今日はいい天気ですね。", complete=1)])
    assert out[0]["complete"] == 1


def test_orphan_fragment_is_marked_incomplete():
    out = merge_lines([e(1, "では、港に向かいましょ", complete=0), e(2, "もう？")])
    assert [(o["japanese"], o["complete"]) for o in out] == [("では、港に向かいましょ", 0), ("もう？", 1)]


# --- a bubble split into sentences in one frame, whole in another --------------------------------
def test_sentence_split_in_one_frame_merges_into_the_whole_bubble():
    out = texts([e(139, "まだかよ！", "剣士", file="a", idx=0), e(139, "なァに、モタついてるンだ！", "剣士", file="a", idx=1),
                 e(144, "まだかよ！　なァに、モタついてるンだ！", "剣士", file="b", idx=0)])
    assert out == ["まだかよ！　なァに、モタついてるンだ！"]


def test_contained_text_from_another_speaker_or_much_later_stays():
    whole = e(10, "わかった。明日また来るよ。", "A", file="w")
    assert len(texts([e(5, "明日また来るよ。", "B", file="x"), whole])) == 2
    assert len(texts([e(100, "明日また来るよ。", "A", file="y"), whole])) == 2


def test_contained_text_on_the_same_screen_stays():
    out = texts([e(1, "そうだ。", file="s", idx=0), e(1, "そうだ。それでいい。", "A", file="s", idx=1)])
    assert len(out) == 2
