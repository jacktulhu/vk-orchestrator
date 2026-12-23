"""Точка входа: python -m orchestrator.main run | serve | demo"""
from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path

import yaml

from . import analytics, reports
from .agent import Agent
from .analytics import Issue
from .config import Config, env
from .llm import LLMClient
from .markdown_engine import Document, inject, read_text, wikilink, write_atomic
from .mcp_client import connect_jira

log = logging.getLogger("orchestrator")
KINDS = ("standup", "epics", "retro")


def front_matter(path: Path) -> dict:
    doc = Document.parse(read_text(path).removeprefix("\ufeff"))
    head = next((n.source for n in doc.nodes if n.type == "front_matter"), "")
    return yaml.safe_load(head.strip().strip("-")) or {} if head else {}


def _day(value: object) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


class Orchestrator:
    def __init__(self, cfg: Config, llm, jira):
        self.cfg, self.vault = cfg, cfg["vault"]
        self.agent, self.llm = Agent(llm, jira, cfg), llm
        self.titles: dict[str, Issue] = {}

    async def run(self, kind: str) -> Path:
        cfg, now, project = self.cfg, self.cfg.now(), self.cfg["jira"]["project"]
        if kind == "standup":
            hours = cfg["analysis"]["delta_hours"]
            jql = f'project = {project} AND (updated >= "-{hours}h" OR statusCategory != Done)'
            compute = lambda issues: analytics.standup(issues, now, cfg)
            path = cfg.vault / self.vault["daily_dir"] / f"{now:%Y-%m-%d}.md"
            heading = self.vault["daily_heading"]
        elif kind == "epics":
            priorities = read_text(cfg.note("priorities_file"))
            if not priorities.strip():
                raise RuntimeError(f"Нет файла приоритетов: {cfg.note('priorities_file')}")
            jql = f"project = {project}"
            compute = lambda issues: analytics.epics(issues, now, cfg, priorities)
            path, heading = cfg.note("epics_file"), self.vault["epics_heading"]
        else:
            path, heading = cfg.note("sprint_file"), self.vault["sprint_heading"]
            meta = front_matter(path)
            if "start" not in meta:
                raise RuntimeError(f"В YAML заметки {path.name} нужна дата start")
            # задачи, созданные в день старта, считаются планом спринта
            start = datetime.combine(_day(meta["start"]) + timedelta(days=1), time.min, cfg.tz)
            goals = Document.parse(read_text(path).removeprefix("\ufeff")).section_text(
                self.vault["sprint_goals_heading"])
            jql = cfg["jira"]["sprint_jql"]
            compute = lambda issues: analytics.retro(issues, start, goals)

        def analyze(issues: list[Issue]) -> dict:
            self.titles = {i.key: i for i in issues}
            return compute(issues)

        report, facts = await self.agent.run(kind, jql, analyze, f"{now:%Y-%m-%d}")
        body = reports.render(kind, report, facts, f"{now:%Y-%m-%d %H:%M}", self.llm.label)
        inject(path, heading, kind, body)
        created = self.create_task_notes(body)
        log.info("Обновлено: %s, новых узлов графа: %d", path.relative_to(cfg.vault), created)
        return path

    def create_task_notes(self, body: str) -> int:
        """Создать заметки для новых задач, чтобы wikilinks вели на узлы графа."""
        count = 0
        for key, issue in self.titles.items():
            path = self.cfg.vault / self.vault["tasks_dir"] / f"{key}.md"
            if f"[[{key}]]" not in body or path.exists():
                continue  # существующую заметку пользователя не трогаем
            meta = yaml.safe_dump({"key": key, "title": issue.summary, "type": issue.type},
                                  allow_unicode=True, sort_keys=False)
            links = f"Эпик: {wikilink(issue.parent)}\n" if issue.parent else ""
            write_atomic(path, f"---\n{meta}---\n\n{links}")
            count += 1
        return count

    def sprint_ends_today(self) -> bool:
        path = self.cfg.note("sprint_file")
        end = front_matter(path).get("end") if path.exists() else None
        return bool(end) and _day(end) == self.cfg.now().date()


async def session(cfg: Config, kinds, llm, jira_env: dict) -> bool:
    ok = True
    async with connect_jira(jira_env) as jira:
        service = Orchestrator(cfg, llm, jira)
        for kind in kinds:
            if kind == "retro_if_due":
                if not service.sprint_ends_today():
                    continue
                kind = "retro"
            try:
                await service.run(kind)
            except Exception as exc:  # сбой одного отчёта не отменяет остальные
                ok = False
                log.error("%s не обновлён: %s", kind, exc)
    return ok


def make_llm(cfg: Config) -> LLMClient:
    return LLMClient(env("LLM_BASE_URL"), env("LLM_API_KEY"), env("LLM_MODEL"),
                     cfg["agent"]["temperature"])


def live_settings(cfg: Config):
    return make_llm(cfg), {k: env(k) for k in ("JIRA_URL", "JIRA_USERNAME", "JIRA_API_TOKEN")}


async def serve(cfg: Config) -> None:
    llm, jira_env = live_settings(cfg)
    at = time.fromisoformat(cfg["schedule"]["time"])
    while True:
        now = cfg.now()
        target = datetime.combine(now.date(), at, cfg.tz)
        if target <= now:
            target = datetime.combine(now.date() + timedelta(days=1), at, cfg.tz)
        log.info("Следующий запуск: %s", target.strftime("%Y-%m-%d %H:%M"))
        while (left := (target - cfg.now()).total_seconds()) > 0:
            await asyncio.sleep(min(left, 60))  # короткий сон переживает спящий режим
        try:
            await session(cfg, ("standup", "epics", "retro_if_due"), llm, jira_env)
        except Exception:
            log.exception("Запуск не удался, следующая попытка по расписанию")


def main() -> None:
    parser = argparse.ArgumentParser(description="ИИ-оркестратор: Jira, LLM, Obsidian")
    parser.add_argument("--config", default="config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="разовый запуск")
    run.add_argument("--report", choices=(*KINDS, "all"), default="all")
    sub.add_parser("serve", help="фоновая служба по расписанию")
    demo = sub.add_parser("demo", help="локальная проверка без Jira и ключей")
    demo.add_argument("--real-llm", action="store_true", help="взять LLM из .env")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config.load(args.config)

    if args.command == "serve":
        asyncio.run(serve(cfg))
        return
    if args.command == "demo":
        from demo.run import run_demo
        ok = run_demo(cfg, make_llm(cfg) if args.real_llm else None)
    else:
        kinds = KINDS if args.report == "all" else (args.report,)
        ok = asyncio.run(session(cfg, kinds, *live_settings(cfg)))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
