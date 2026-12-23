import asyncio
import json
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from mcp_atlassian.models.jira import JiraIssue

from demo import dataset
from demo.run import ScriptedLLM, run_demo
from orchestrator import analytics, reports
from orchestrator.agent import Agent
from orchestrator.config import Config
from scripts import seed_jira

ROOT = Path(__file__).parent.parent


@pytest.fixture
def cfg(tmp_path):
    config = Config.load(ROOT / "config.yaml")
    config.root = tmp_path
    return config


def test_demo_end_to_end_through_real_mcp(cfg):
    assert run_demo(cfg)
    files = {p: p.read_text(encoding="utf-8") for p in cfg.vault.rglob("*.md")}
    daily = next(t for p, t in files.items() if p.parent.name == "Daily")
    epics, sprint = files[cfg.note("epics_file")], files[cfg.note("sprint_file")]
    assert daily.startswith("---\ndate:") and "Не забыть про отпуск Дарьи" in daily
    assert "API создания платежа" in daily and "без движения" in daily and "заблокирована" in daily
    assert "Новая система оплаты" in epics and "Обновление внутренней админки" not in epics
    assert "1. Запустить приём платежей" in sprint and "Срочная выгрузка" in sprint
    links = [p.stem for p in files if p.parent.name == "Tasks"]
    assert links and all(f"[[{key}]]" in daily + epics + sprint for key in links)

    mine = next(p for p in files if p.parent.name == "Tasks")
    mine.write_text("моё", encoding="utf-8")
    assert run_demo(cfg)
    again = {p: p.read_text(encoding="utf-8") for p in cfg.vault.rglob("*.md")}
    assert set(again) == set(files) and again[mine] == "моё"
    assert all(t.count(":start -->") <= 1 for t in again.values())


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows не умеет менять TZ процесса")
def test_real_changelog_is_understood(cfg, monkeypatch):
    """Формат берём у самой библиотеки mcp-atlassian, а не придумываем."""
    monkeypatch.setenv("TZ", "UTC")  # так же, как оркестратор запускает MCP-сервер
    time.tzset()
    user = {"displayName": "Иван", "accountId": "1"}
    raw = {"id": "1", "key": "TEAM-1", "fields": {
        "summary": "Задача", "created": "2026-01-01T10:00:00.000+0000", "labels": ["sprint-12"],
        "assignee": user, "status": {"name": "Своя колонка", "statusCategory": {"name": "In Progress"}},
        "issuetype": {"name": "Task"}, "parent": {"key": "TEAM-9", "fields": {"summary": "Э"}}},
        "changelog": {"histories": [
            {"id": "2", "author": user, "created": "2026-01-05T10:00:00.000+0300", "items": [
                {"field": "labels", "fieldtype": "jira", "fromString": "", "toString": "sprint-12"}]},
            {"id": "1", "author": user, "created": "2026-01-03T10:00:00.000+0300", "items": [
                {"field": "status", "fieldtype": "jira", "fromString": "To Do", "toString": "Своя колонка"}]}]}}
    issue = analytics.normalize(
        JiraIssue.from_api_response(raw, requested_fields="*all").to_simplified_dict(), cfg)
    assert (issue.assignee, issue.parent, issue.category) == ("Иван", "TEAM-9", "in_progress")
    assert issue.history[0][2] == "Своя колонка"
    assert issue.last_move.isoformat() == "2026-01-03T10:00:00+03:00"
    assert issue.added_to_sprint.day == 5


def test_invented_task_is_rejected():
    facts = {"developers": [{"name": "А", "team": "Т", "progress": [], "focus": [], "anomalies": []}]}
    report = {"overview": "x", "developers": [{"name": "А", "summary": "x"}],
              "anomalies": [{"key": "TEAM-999", "comment": "выдумка"}]}
    assert "TEAM-999" in reports.validate("standup", report, facts)[0]


def test_agent_without_report_fails(cfg):
    class Silent:
        async def complete(self, messages, tools):
            return {"content": "Вот отчёт текстом"}

    class NoJira:
        async def tool_specs(self):
            return []

    with pytest.raises(RuntimeError, match="лимит шагов"):
        asyncio.run(Agent(Silent(), NoJira(), cfg).run("standup", "q", lambda i: {}, "сегодня"))


def test_agent_recovers_after_bad_call(cfg):
    """Неверный JSON и ранняя сдача возвращаются модели как ошибка, цикл продолжается."""
    now = cfg.now()

    class Jira:
        async def tool_specs(self):
            return []

        async def call(self, name, args):
            return {"total": 1, "issues": [{"key": "TEAM-1", "summary": "З", "labels": [],
                    "created": (now - timedelta(days=9)).isoformat(), "status": {"name": "In Progress"}}]}

    script = [("jira_search", "{битый"), ("submit_report", "{}"), ("jira_search", '{"jql": "q"}'),
              ("analyze_issues", "{}"), ("submit_report", "{}"), ("submit_report", json.dumps({
                  "overview": "x", "developers": [{"name": "Не назначен", "summary": "x"}],
                  "anomalies": [{"key": "TEAM-1", "comment": "x"}]}))]

    class LLM:
        async def complete(self, messages, tools):
            name, args = script.pop(0)
            return {"tool_calls": [{"id": "1", "function": {"name": name, "arguments": args}}]}

    report, facts = asyncio.run(Agent(LLM(), Jira(), cfg).run(
        "standup", "q", lambda issues: analytics.standup(issues, now, cfg), "сегодня"))
    assert facts["developers"][0]["anomalies"][0]["stale"] and not script


def test_seeder_creates_epics_tasks_and_moves(cfg):
    created, moved = [], []

    def handler(request):
        path = request.url.path
        if path.endswith("/issuetypes"):
            return httpx.Response(200, json={"issueTypes": [
                {"id": "1", "name": "Эпик", "hierarchyLevel": 1}, {"id": "2", "name": "Задача"}]})
        if path.endswith("/transitions"):
            if request.method == "POST":
                moved.append(json.loads(request.content)["transition"]["id"])
                return httpx.Response(204)
            return httpx.Response(200, json={"transitions": [
                {"id": "p", "to": {"name": "В работе", "statusCategory": {"key": "indeterminate"}}},
                {"id": "d", "to": {"name": "Готово", "statusCategory": {"key": "done"}}}]})
        created.append(json.loads(request.content)["fields"])
        return httpx.Response(201, json={"key": f"TEAM-{len(created)}"})

    tickets = dataset.build(cfg.now())
    with httpx.Client(base_url="https://x.test", transport=httpx.MockTransport(handler)) as client:
        keys = seed_jira.seed(client, "TEAM", tickets)
    assert len(keys) == len(tickets) == len(created)
    assert created[0]["issuetype"]["id"] == "1" and created[4]["parent"] == {"key": "TEAM-1"}
    assert moved.count("d") == sum(t.status == "done" for t in tickets)
    assert len({n for names in dataset.TEAM.values() for n in names}) == 15
