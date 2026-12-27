import pytest

from jiang_theatre.importers.screenplay import fdx_rows, fountain_rows
from jiang_theatre.importers.tables import is_script_header, table_records, table_rows
from jiang_theatre.provenance import Origin
from jiang_theatre.text import InputSecurityError


def test_fountain_blocks_use_physical_lines() -> None:
    text = (
        "Title: Draft\nAuthor: Example\n\nINT. HALL - NIGHT #1#\n\nA door opens.\n\n"
        "ALICE (V.O.)\n(quietly)\nWait.\nPlease.\n\n@林晚\n（回头）\n怎么了？\n"
    )
    assert list(fountain_rows(text)) == [
        ("INT. HALL - NIGHT", Origin(start=4, end=4)),
        ("A door opens.", Origin(start=6, end=6)),
        ("ALICE (V.O., quietly): Wait. Please.", Origin(start=8, end=11)),
        ("林晚（回头）：怎么了？", Origin(start=13, end=15)),
    ]


def test_fountain_forced_elements_notes_and_chinese_cues() -> None:
    text = (
        "/* 移除\n这一段 */\n.屋顶\n!CLOCK: 12\n\n小周\n你好。[[备注]]\n\n"
        "@Mary ^\nHello.\n\n# 第2集\nEXT. ROAD - DAY\nA bus stops."
    )
    assert list(fountain_rows(text)) == [
        ("场景：屋顶", Origin(start=3, end=3)),
        ("△CLOCK: 12", Origin(start=4, end=4)),
        ("小周：你好。", Origin(start=6, end=7)),
        ("Mary: Hello.", Origin(start=9, end=10)),
        ("第2集", Origin(start=12, end=12)),
        ("EXT. ROAD - DAY", Origin(start=13, end=13)),
        ("A bus stops.", Origin(start=14, end=14)),
    ]


def test_fountain_inline_voice_and_interrupted_dialogue() -> None:
    text = (
        "# Act One\n= notes\nI/E. CAR - DAY\n\n林晚VO\n等我。\n[[改稿]]\n别走。\n\nCARLOS\nHello."
    )
    assert list(fountain_rows(text)) == [
        ("INT./EXT. CAR - DAY", Origin(start=3, end=3)),
        ("林晚（VO）：等我。 别走。", Origin(start=5, end=8)),
        ("CARLOS: Hello.", Origin(start=10, end=11)),
    ]


@pytest.mark.parametrize("text", ["/* 秘密", "[[秘密", "@秘密", "Title: 秘密\n", "@秘密\n(紧张)"])
def test_invalid_fountain(text: str) -> None:
    with pytest.raises(InputSecurityError) as error:
        list(fountain_rows(text))
    assert "秘密" not in str(error.value)


def test_fdx_body_only_direct_runs_and_paragraph_ranges() -> None:
    text = """<FinalDraft xmlns="urn:example">
    <TitlePage><Content><Paragraph><Text>Title</Text></Paragraph></Content></TitlePage>
    <Content>
      <Paragraph Type="Scene Heading"><Text>EXT. ROAD - DAY</Text>
        <SceneProperties><Paragraph><Text>Notes</Text></Paragraph></SceneProperties>
      </Paragraph>
      <Paragraph Type="Action"/>
      <Paragraph Type="Action"><Text>Rain </Text><Text Style="Bold">falls.</Text></Paragraph>
      <Paragraph Type="Character"><Text>林晚</Text></Paragraph>
      <Paragraph Type="Parenthetical"><Text>（画外音）</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>等我。&#13;别走。</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>等等！</Text></Paragraph>
      <Paragraph Type="Character"><Text>BOB</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>Hi.</Text></Paragraph>
    </Content></FinalDraft>"""
    assert list(fdx_rows(text)) == [
        ("EXT. ROAD - DAY", Origin(start=1, end=1)),
        ("Rain falls.", Origin(start=3, end=3)),
        ("林晚（画外音）：等我。 别走。 等等！", Origin(start=4, end=7)),
        ("BOB: Hi.", Origin(start=8, end=9)),
    ]


def test_fdx_dual_dialogue_does_not_repeat_wrapper_or_note_text() -> None:
    text = """<FinalDraft><Content><Paragraph><DualDialogue>
      <Paragraph Type="Character"><Text>AL</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>Hi.</Text><ScriptNote><Text>Cut</Text></ScriptNote></Paragraph>
      <Paragraph Type="Character"><Text>LI (O.S.)</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>Hello.</Text></Paragraph>
    </DualDialogue></Paragraph><Paragraph Type="Action"><Text>Sign: OK</Text></Paragraph>
    </Content></FinalDraft>"""
    assert list(fdx_rows(text)) == [
        ("AL: Hi.", Origin(start=1, end=2)),
        ("LI (O.S.): Hello.", Origin(start=3, end=4)),
        ("△Sign: OK", Origin(start=5, end=5)),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "<!DOCTYPE FinalDraft><FinalDraft><Content><Paragraph><Text>秘密</Text></Paragraph></Content></FinalDraft>",
        '<!DOCTYPE FinalDraft [<!ENTITY x "秘密">]><FinalDraft><Content><Paragraph><Text>&x;</Text></Paragraph></Content></FinalDraft>',
        "<FinalDraft><Content/><Content><Paragraph><Text>秘密</Text></Paragraph></Content></FinalDraft>",
        '<!DOCTYPE FinalDraft [<!ENTITY e SYSTEM "file:///秘密">]><FinalDraft><Content><Paragraph><Text>&e;</Text></Paragraph></Content></FinalDraft>',
        "<FinalDraft><Content>秘密",
        "<Other><Content><Paragraph><Text>秘密</Text></Paragraph></Content></Other>",
        "<FinalDraft><TitlePage><Content/></TitlePage></FinalDraft>",
        '<FinalDraft><Content><Paragraph Type="Dialogue"><Text>秘密</Text></Paragraph></Content></FinalDraft>',
    ],
)
def test_invalid_or_unsafe_fdx(text: str) -> None:
    with pytest.raises(InputSecurityError) as error:
        list(fdx_rows(text))
    assert "秘密" not in str(error.value)


def test_csv_multiline_and_repeated_headings() -> None:
    text = (
        '集号,场景,动作,角色,台词\n1,门口,开门。,小夏,"你好，\n请进。"\n'
        '1,门口,,BOB,"Hi, ""Alice""."\n2,门口,,林晚,再见。\n'
    )
    first = Origin(start=2, end=3, record=2)
    last = Origin(start=5, end=5, record=4)
    assert list(table_rows(text, "csv")) == [
        ("第1集", first),
        ("场景：门口", first),
        ("△开门。", first),
        ("小夏：你好， 请进。", first),
        ('BOB: Hi, "Alice".', Origin(start=4, end=4, record=3)),
        ("第2集", last),
        ("场景：门口", last),
        ("林晚：再见。", last),
    ]


def test_tsv_english_header_and_blank_records() -> None:
    text = (
        'Scene Heading\tSpeaker\tParenthetical\tDialogue\n\nINT. HALL - DAY\tBob\tV.O.\t"I\nknow."'
    )
    origin = Origin(start=3, end=4, record=3)
    assert list(table_rows(text, "tsv")) == [
        ("INT. HALL - DAY", origin),
        ("Bob (V.O.): I know.", origin),
    ]


def test_table_records_keep_supplied_origin() -> None:
    header = ["场号", "地点", "说话人", "内容"]
    assert is_script_header(header)
    assert not is_script_header(["名称", "价格"])
    origin = Origin(start=7, end=8, table=2, record=5)
    rows = list(
        table_records([(header, Origin(start=1, end=1)), (["2", "桥边", "甲", "走。"], origin)])
    )
    assert [line for line, _ in rows] == ["第2场 桥边", "甲：走。"]
    assert all(source is origin for _, source in rows)


def test_table_type_text_and_numbered_scenes() -> None:
    text = (
        "\ufeffType, Role,Text\nEpisode,,EPISODE 2\nScene,,3\nAction,,Knock.\nDialogue,Mary,Yes?\n"
    )
    assert list(table_rows(text, "csv")) == [
        ("EPISODE 2", Origin(start=2, end=2, record=2)),
        ("第3场", Origin(start=3, end=3, record=3)),
        ("△Knock.", Origin(start=4, end=4, record=4)),
        ("Mary: Yes?", Origin(start=5, end=5, record=5)),
    ]


@pytest.mark.parametrize("column", ["序号", "ID", "行号"])
def test_numeric_id_never_replaces_record_number(column: str) -> None:
    assert list(table_rows(f"{column},角色,台词\n0042,甲,走。", "csv")) == [
        ("甲：走。", Origin(start=2, end=2, record=2)),
    ]
    with pytest.raises(InputSecurityError):
        list(table_rows(f"{column},角色,台词\n其他正文,甲,走。", "csv"))


def test_table_raw_and_structured_single_columns() -> None:
    assert list(table_rows('正文\n"甲：下雨了。"', "csv")) == [
        ("甲：下雨了。", Origin(start=2, end=2, record=2)),
    ]
    assert list(table_rows("场次,动作\n2-1,△落雨。", "csv")) == [
        ("2-1", Origin(start=2, end=2, record=2)),
        ("△落雨。", Origin(start=2, end=2, record=2)),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "姓名,年龄\n秘密,20",
        "演员,台词\n秘密,你好",
        "角色,台词,杂项\n秘密,你好,未知",
        "人物,台词,正文\n甲,你好,秘密",
        "类型,文本\n未知,秘密",
        "类型,动作\n对白,秘密",
        "场号,文本\n未知,秘密",
        "内外景,文本\n外景,秘密",
        "角色,台词\n",
        "角色,台词,对白\n甲,秘密,不明",
        "speaker,dialogue\nBOB,秘密,extra",
        "角色,台词\n秘密",
        '角色,台词\n甲,"秘密',
        "角色,台词\n秘密,",
        "角色,台词\n,秘密",
        "集号,角色,台词\n无效,甲,秘密",
    ],
)
def test_ambiguous_tables_fail_without_echo(text: str) -> None:
    with pytest.raises(InputSecurityError) as error:
        list(table_rows(text, "csv"))
    assert "秘密" not in str(error.value)


def test_no_delimiter_guessing() -> None:
    with pytest.raises(InputSecurityError):
        list(table_rows("speaker,dialogue\nALICE,Hello.", "txt"))
