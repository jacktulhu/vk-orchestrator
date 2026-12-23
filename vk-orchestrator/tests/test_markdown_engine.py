import pytest

from orchestrator.markdown_engine import Document, MarkdownEngineError, inject, plain

NOTE = """---
tags: [a, b]   # комментарий
status:   "в работе"
---

# Заметка

## План
- [ ] дело [[Ссылка|имя]]
* другой маркер

## Авто-Standup
Моя ручная строка.

## Заметки
> [!note] Важно
> текст

```md
## Авто-Standup
```

| a | b |
|---|:-:|
| 1 | 2 |

[ref]: https://example.com
последняя строка без перевода"""


def test_lossless_roundtrip():
    for text in (NOTE, NOTE.replace("\n", "\r\n"), "", "\n\n", "текст", "---\na: 1\n---\n"):
        assert Document.parse(text).render() == text


def test_insert_keeps_everything_else(tmp_path):
    path = tmp_path / "n.md"
    path.write_text(NOTE, encoding="utf-8")
    inject(path, "Авто-Standup", "standup", "Сводка один")
    text = path.read_text(encoding="utf-8")
    block = text[text.index("\n<!--"): text.index(":end -->") + len(":end -->\n")]
    assert text.replace(block, "", 1) == NOTE
    assert text.index("## Авто-Standup") < text.index("Сводка один") < text.index("Моя ручная строка")


def test_repeat_is_idempotent_and_replaces(tmp_path):
    path = tmp_path / "n.md"
    path.write_text(NOTE, encoding="utf-8")
    assert inject(path, "Авто-Standup", "standup", "Сводка один") is True
    first = path.read_bytes()
    for _ in range(5):
        assert inject(path, "Авто-Standup", "standup", "Сводка один") is False
    assert path.read_bytes() == first
    inject(path, "Авто-Standup", "standup", "- новая\n- сводка")
    text = path.read_text(encoding="utf-8")
    assert "Сводка один" not in text and text.count("- новая") == 1
    assert text.replace("- новая\n- сводка", "Сводка один").encode() == first


def test_new_file_and_missing_heading(tmp_path):
    path = tmp_path / "Daily" / "2026-01-01.md"
    inject(path, "Авто-Standup", "standup", "Текст")
    assert path.read_text(encoding="utf-8").startswith("## Авто-Standup\n\n<!-- orchestrator")
    path.write_text("Моё", encoding="utf-8")
    inject(path, "Авто-Standup", "standup", "Текст")
    assert path.read_text(encoding="utf-8").startswith("Моё\n\n## Авто-Standup\n")


def test_crlf_preserved(tmp_path):
    path = tmp_path / "n.md"
    path.write_bytes(NOTE.replace("\n", "\r\n").encode())
    inject(path, "Авто-Standup", "standup", "один\nдва")
    assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")


def test_block_moved_by_user_returns_under_heading(tmp_path):
    path = tmp_path / "n.md"
    path.write_text("## A\n\n<!-- orchestrator:x:start -->\n\nold\n\n<!-- orchestrator:x:end -->\n\n## B\n",
                    encoding="utf-8")
    inject(path, "B", "x", "new")
    text = path.read_text(encoding="utf-8")
    assert "old" not in text and text.index("## B") < text.index("new")


@pytest.mark.parametrize("broken", [
    "## H\n\n<!-- orchestrator:x:start -->\n\nтекст без конца\n",
    "## H\n\n<!-- orchestrator:x:end -->\n\n<!-- orchestrator:x:start -->\n",
    "## H\n\n<div>\n<!-- orchestrator:x:start -->\n</div>\n\n<!-- orchestrator:x:end -->\n",
])
def test_broken_markers_leave_file_untouched(tmp_path, broken):
    path = tmp_path / "n.md"
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(MarkdownEngineError):
        inject(path, "H", "x", "new")
    assert path.read_text(encoding="utf-8") == broken


def test_external_text_cannot_break_note():
    text = plain("ok\n## взлом <!-- orchestrator:x:end --> [[link]]")
    assert "\n" not in text and "<!--" not in text and "[[" not in text
