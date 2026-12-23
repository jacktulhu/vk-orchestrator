"""Сидер: наполняет бесплатный Jira Cloud тестовыми эпиками и задачами.

    python -m scripts.seed_jira --dry-run    показать план без записи
    python -m scripts.seed_jira              создать задачи и примеры заметок

Jira Cloud не разрешает задать даты истории задним числом. Поэтому реальные переходы
выполняются сейчас, а имитация дат записывается в описание (строка simhist).
"""
from __future__ import annotations

import argparse
import sys

import httpx

from demo import dataset
from orchestrator.config import Config, env

CATEGORY = {"progress": "indeterminate", "review": "indeterminate", "done": "done"}
NAMES = {"progress": ("In Progress", "В работе"), "review": ("In Review", "На проверке"),
         "done": ("Done", "Готово")}


def request(client: httpx.Client, method: str, url: str, **kwargs) -> dict:
    response = client.request(method, url, **kwargs)
    if response.is_error:
        raise SystemExit(f"Jira ответила {response.status_code} на {url}: {response.text[:500]}")
    return response.json() if response.content else {}


def issue_types(client: httpx.Client, project: str) -> tuple[str, str]:
    data = request(client, "GET", f"/rest/api/3/issue/createmeta/{project}/issuetypes")
    types = data.get("issueTypes") or data.get("values") or []
    epic = next((t for t in types if t.get("hierarchyLevel") == 1
                 or t["name"].casefold() in ("epic", "эпик")), None)
    plain = [t for t in types if t is not epic and not t.get("subtask")]
    task = next((t for t in plain if t["name"].casefold() in ("task", "задача")), plain[0] if plain else None)
    if not epic or not task:
        raise SystemExit("В проекте нужны типы задач Epic и Task. Создайте проект по шаблону Scrum")
    return epic["id"], task["id"]


def move(client: httpx.Client, key: str, code: str) -> None:
    url = f"/rest/api/3/issue/{key}/transitions"
    options = request(client, "GET", url)["transitions"]
    chosen = next((t for t in options if t["to"]["name"] in NAMES[code]), None) or next(
        (t for t in options if t["to"]["statusCategory"]["key"] == CATEGORY[code]), None)
    if chosen:
        request(client, "POST", url, json={"transition": {"id": chosen["id"]}})
    else:
        print(f"  {key}: нет перехода в статус {code}, пропускаю")


def seed(client: httpx.Client, project: str, tickets: list) -> list[str]:
    epic_type, task_type = issue_types(client, project)
    keys: list[str] = []
    for ticket in tickets:
        fields = {"project": {"key": project}, "summary": ticket.summary, "labels": ticket.labels,
                  "issuetype": {"id": epic_type if ticket.is_epic else task_type},
                  "description": {"type": "doc", "version": 1, "content": [
                      {"type": "paragraph", "content": [{"type": "text", "text": ticket.description}]}]}}
        if ticket.parent is not None:
            fields["parent"] = {"key": keys[ticket.parent]}
        key = request(client, "POST", "/rest/api/3/issue", json={"fields": fields})["key"]
        keys.append(key)
        if ticket.status != "todo":
            if ticket.status != "progress":
                move(client, key, "progress")
            move(client, key, ticket.status)
        print(f"{key}: {ticket.summary} [{ticket.status}]")
    return keys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true", help="создать ещё один набор задач")
    args = parser.parse_args()
    cfg = Config.load(args.config)
    now, project = cfg.now(), cfg["jira"]["project"]
    tickets = dataset.build(now)
    if args.dry_run:
        for t in tickets:
            print(f"{'эпик  ' if t.is_epic else 'задача'} {t.summary} [{t.status}]")
        print(f"Всего: {len(tickets)}")
        return
    with httpx.Client(base_url=env("JIRA_URL").rstrip("/"), timeout=30,
                      auth=(env("JIRA_USERNAME"), env("JIRA_API_TOKEN"))) as client:
        found = request(client, "GET", "/rest/api/3/search/jql", params={
            "jql": f"project = {project} AND labels = orchestrator_demo", "maxResults": 1})
        if found.get("issues") and not args.force:
            sys.exit("Тестовые задачи уже созданы. Для второго набора добавьте --force")
        seed(client, project, tickets)
    dataset.init_vault(cfg, now)
    print(f"Готово. Примеры заметок: {cfg.vault}")


if __name__ == "__main__":
    main()
