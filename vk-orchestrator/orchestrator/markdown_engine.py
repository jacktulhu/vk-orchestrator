"""AST-инжектор для заметок Obsidian.

markdown-it-py строит синтаксическое дерево, но не умеет собирать Markdown обратно
в исходном виде. Поэтому каждый узел верхнего уровня хранит свой исходный текст.
Операции (найти, удалить, вставить) выполняются над узлами дерева, а при сборке
незатронутые узлы попадают в файл байт в байт: YAML, callout, таблицы, wikilinks.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from mdit_py_plugins.front_matter import front_matter_plugin


class MarkdownEngineError(RuntimeError):
    """Файл нельзя изменить безопасно. Запись не выполняется."""


@dataclass
class Node:
    type: str           # heading, paragraph, front_matter, html_block, gap, ...
    source: str         # исходный текст узла без изменений
    level: int = 0      # уровень заголовка
    text: str = ""      # текст заголовка


@dataclass
class Document:
    nodes: list[Node] = field(default_factory=list)
    newline: str = "\n"

    @classmethod
    def parse(cls, source: str) -> "Document":
        if re.search(r"\r(?!\n)", source):
            raise MarkdownEngineError("Неподдерживаемые переводы строк (одиночный CR)")
        parser = MarkdownIt("commonmark").enable("table").use(front_matter_plugin)
        tree = SyntaxTreeNode(parser.parse(source))
        lines = re.findall(r"[^\n]*\n|[^\n]+$", source)
        nodes: list[Node] = []
        cursor = 0
        for child in tree.children:
            if not child.map:
                continue
            start, end = child.map
            # map списка может захватывать пустые строки в конце: отдаём их узлу gap
            while end > start + 1 and end <= len(lines) and not lines[end - 1].strip():
                end -= 1
            if start > cursor:
                nodes.append(Node("gap", "".join(lines[cursor:start])))
            node = Node(child.type, "".join(lines[start:end]))
            if child.type == "heading":
                node.level = int(child.tag[1])
                node.text = child.children[0].content.strip() if child.children else ""
            nodes.append(node)
            cursor = end
        if cursor < len(lines):
            nodes.append(Node("gap", "".join(lines[cursor:])))
        doc = cls(nodes, "\r\n" if "\r\n" in source else "\n")
        if doc.render() != source:
            raise MarkdownEngineError("Дерево не воспроизводит исходный файл")
        return doc

    def render(self) -> str:
        return "".join(node.source for node in self.nodes)

    def find_heading(self, text: str, level: int = 2) -> int | None:
        for i, node in enumerate(self.nodes):
            if node.type == "heading" and node.level == level and node.text == text:
                return i
        return None

    def section_end(self, heading_index: int) -> int:
        level = self.nodes[heading_index].level
        for i in range(heading_index + 1, len(self.nodes)):
            if self.nodes[i].type == "heading" and self.nodes[i].level <= level:
                return i
        return len(self.nodes)

    def section_text(self, heading: str, level: int = 2) -> str:
        index = self.find_heading(heading, level)
        if index is None:
            return ""
        return "".join(n.source for n in self.nodes[index + 1 : self.section_end(index)]).strip()

    def _find_block(self, block_id: str) -> tuple[int, int] | None:
        """Найти узлы-маркеры. Любая неоднозначность останавливает запись."""
        start_mark, end_mark = markers(block_id)
        found = []
        for mark in (start_mark, end_mark):
            hits = [i for i, n in enumerate(self.nodes)
                    if n.type == "html_block" and n.source.strip() == mark]
            if self.render().count(mark) != len(hits) or len(hits) > 1:
                raise MarkdownEngineError(f"Маркер {mark} повреждён или повторяется")
            found.append(hits[0] if hits else None)
        start, end = found
        if start is None and end is None:
            return None
        if start is None or end is None or start > end:
            raise MarkdownEngineError(f"У блока {block_id} нет парного маркера")
        return start, end

    def upsert_block(self, heading: str, block_id: str, markdown: str, level: int = 2) -> None:
        """Вставить блок под заголовок или заменить прежний блок с тем же id."""
        nl = self.newline
        start_mark, end_mark = markers(block_id)
        if start_mark in markdown or end_mark in markdown:
            raise MarkdownEngineError("Текст блока содержит служебный маркер")
        body = markdown.strip().replace("\r\n", "\n").replace("\n", nl)
        block = Node("generated", f"{start_mark}{nl}{nl}{body}{nl}{nl}{end_mark}{nl}")

        old = self._find_block(block_id)
        head = self.find_heading(heading, level)
        if old and head is not None and head < old[0] and old[1] < self.section_end(head):
            if not self.nodes[old[1]].source.endswith("\n"):
                block.source = block.source[: -len(nl)]
            self.nodes[old[0] : old[1] + 1] = [block]
            return
        if old:  # блок оказался вне нужного раздела: переносим его под заголовок
            del self.nodes[old[0] : old[1] + 1]
            head = self.find_heading(heading, level)
        if head is None:
            text = self.render()
            if text and not text.endswith("\n"):
                self.nodes.append(Node("gap", nl))
            if text.strip():
                self.nodes.append(Node("gap", nl))
            self.nodes.append(Node("heading", f"{'#' * level} {heading}{nl}", level, heading))
            head = len(self.nodes) - 1
        if not self.nodes[head].source.endswith("\n"):
            self.nodes[head].source += nl
        self.nodes[head + 1 : head + 1] = [Node("gap", nl), block]


def markers(block_id: str) -> tuple[str, str]:
    return f"<!-- orchestrator:{block_id}:start -->", f"<!-- orchestrator:{block_id}:end -->"


def wikilink(target: str, alias: str | None = None) -> str:
    clean = re.sub(r"[\[\]|#^]", " ", target).strip()
    return f"[[{clean}|{plain(alias)}]]" if alias else f"[[{clean}]]"


def plain(value: object) -> str:
    """Обезвредить текст извне (LLM, Jira): одна строка без разметки, ломающей заметку."""
    text = " ".join(str(value or "").split())
    text = text.replace("<", "‹").replace(">", "›").replace("`", "'")
    return re.sub(r"[\[\]|]", " ", text).strip()


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8") if path.exists() else ""


def write_atomic(path: Path, text: str) -> None:
    """Запись через временный файл: сбой посередине не оставит полузаписанную заметку."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".orchestrator-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def inject(path: Path, heading: str, block_id: str, markdown: str, template: str = "") -> bool:
    """Обновить блок в файле. Возвращает False, если содержимое не изменилось."""
    before = read_text(path)
    source = before if path.exists() else template
    bom = "\ufeff" if source.startswith("\ufeff") else ""
    doc = Document.parse(source.removeprefix("\ufeff"))
    doc.upsert_block(heading, block_id, markdown)
    after = bom + doc.render()
    Document.parse(after.removeprefix("\ufeff"))._find_block(block_id)  # контроль результата
    if after == before:
        return False
    write_atomic(path, after)
    return True
