"""Agent Loop (ReAct): LLM выбирает действие, оркестратор перехватывает и исполняет его."""
from __future__ import annotations

import json
import logging
from typing import Callable

from . import reports
from .analytics import Issue, normalize

log = logging.getLogger("agent")
FIELDS = "summary,description,status,issuetype,assignee,labels,parent,created,updated"


def _tool(name: str, description: str, parameters: dict) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": parameters}}


class Agent:
    def __init__(self, llm, jira, cfg):
        self.llm, self.jira, self.cfg = llm, jira, cfg

    async def run(self, kind: str, jql: str, analyze: Callable[[list[Issue]], dict],
                  today: str) -> tuple[dict, dict]:
        """Вернуть (отчёт LLM, факты). Без проверенного submit_report бросает исключение."""
        self.jql, self.analyze, self.kind = jql, analyze, kind
        self.issues: dict[str, Issue] | None = None
        self.facts: dict | None = None
        tools = await self.jira.tool_specs() + [
            _tool("analyze_issues", "Посчитать факты по задачам, найденным через jira_search",
                  {"type": "object", "properties": {}}),
            _tool("submit_report", "Сдать готовый отчёт", reports.SCHEMAS[kind])]
        messages = [
            {"role": "system", "content": reports.system_prompt(kind, jql, today)},
            {"role": "user", "content": "Собери контекст и сдай отчёт."}]

        for step in range(1, self.cfg["agent"]["max_steps"] + 1):
            answer = await self.llm.complete(messages, tools)
            calls = answer.get("tool_calls") or []
            messages.append({"role": "assistant", "content": answer.get("content") or "",
                             **({"tool_calls": calls} if calls else {})})
            if not calls:
                messages.append({"role": "user", "content":
                                 "Отчёт принимается только через инструмент submit_report."})
                continue
            for call in calls:
                name = call["function"]["name"]
                log.info("%s, шаг %d: %s", kind, step, name)
                try:
                    args = json.loads(call["function"].get("arguments") or "{}") or {}
                    if not isinstance(args, dict):
                        raise ValueError("Аргументы должны быть объектом JSON")
                    if name == "submit_report":
                        self._check(args)
                        return args, self.facts
                    result = await self._execute(name, args)
                except Exception as exc:  # ошибка становится наблюдением для LLM
                    log.warning("%s: %s", name, exc)
                    result = {"error": str(exc)[:1500]}
                messages.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                                 "content": json.dumps(result, ensure_ascii=False)})
        raise RuntimeError(f"{kind}: лимит шагов исчерпан, файлы не изменены")

    def _check(self, report: dict) -> None:
        if self.facts is None:
            raise ValueError("Сначала вызови analyze_issues")
        if errors := reports.validate(self.kind, report, self.facts):
            raise ValueError("Исправь отчёт. " + "; ".join(errors))

    async def _execute(self, name: str, args: dict) -> dict:
        if name == "jira_search":
            jql = args.get("jql", "")
            found = await self._search(jql)
            if " ".join(jql.split()) == " ".join(self.jql.split()):
                self.issues = found
            return {"count": len(found), "issues": [
                {"key": i.key, "summary": i.summary, "status": i.status} for i in found.values()]}
        if name == "jira_get_issue":
            key = str(args.get("issue_key", ""))
            if not key.startswith(self.cfg["jira"]["project"] + "-"):
                raise ValueError("Доступны только задачи проекта команды")
            raw = await self.jira.call(name, {"issue_key": key})
            return {k: raw.get(k) for k in ("key", "summary", "description", "status", "labels")}
        if name == "analyze_issues":
            if self.issues is None:
                raise ValueError(f"Сначала вызови jira_search ровно с этим jql: {self.jql}")
            self.facts = self.analyze(list(self.issues.values()))
            return self.facts
        raise ValueError(f"Неизвестный инструмент {name}")

    async def _search(self, jql: str) -> dict[str, Issue]:
        """Оркестратор сам добавляет историю, ограничивает проект и листает страницы."""
        found: dict[str, Issue] = {}
        limit, token, start = self.cfg["jira"]["max_issues"], None, 0
        while True:
            args = {"jql": jql, "fields": FIELDS, "limit": 50, "expand": "changelog",
                    "projects_filter": self.cfg["jira"]["project"]}
            args |= {"page_token": token} if token else {"start_at": start}
            page = await self.jira.call("jira_search", args)
            rows = page.get("issues", [])
            found |= {r["key"]: normalize(r, self.cfg) for r in rows}
            start += len(rows)
            token = page.get("next_page_token")
            if not rows or not (token or start < (page.get("total") or 0)):
                return found
            if len(found) >= limit:
                raise ValueError(f"Найдено больше {limit} задач. Сузь JQL или увеличь max_issues")
