"""Демо: настоящий цикл агента и настоящий MCP-сервер, но локальные данные."""
from __future__ import annotations

import asyncio
import json

from orchestrator.main import KINDS, session

from . import dataset, fake_jira


class ScriptedLLM:
    """Заглушка вместо LLM: делает те же вызовы инструментов, тексты собирает по шаблону."""
    label = "демо-режим, тексты без LLM"

    async def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        done = [m for m in messages if m["role"] == "tool"]
        if not done:
            system = messages[0]["content"]
            jql = system.split("jira_search с jql: ", 1)[1].split("\n", 1)[0]
            return self._call("jira_search", {"jql": jql})
        if len(done) == 1:
            return self._call("analyze_issues", {})
        return self._call("submit_report", self._report(json.loads(done[1]["content"])))

    @staticmethod
    def _call(name: str, args: dict) -> dict:
        return {"tool_calls": [{"id": f"call_{name}", "type": "function", "function": {
            "name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}

    @staticmethod
    def _report(f: dict) -> dict:
        if "developers" in f:
            bad = [a for d in f["developers"] for a in d["anomalies"]]
            return {"overview": f"Активных инженеров: {len(f['developers'])}. Требуют внимания: {len(bad)}.",
                    "developers": [{"name": d["name"], "summary":
                                    f"изменений за период {len(d['progress'])}, в работе {len(d['focus'])}."}
                                   for d in f["developers"]],
                    "anomalies": [{"key": a["key"], "comment": "Причина в трекере не указана."}
                                  for a in bad]}
        if "epics" in f:
            return {"overview": f"Целевых эпиков: {len(f['epics'])}.",
                    "epics": [{"key": e["key"],
                               "progress": f"за период закрыто задач: {len(e['closed'])}.",
                               "risk": f"заблокировано задач: {len(e['blocked'])}."} for e in f["epics"]]}
        goals = [g.lstrip("0123456789.- ").rstrip(".") for g in f["goals_text"].splitlines() if g.strip()]
        return {"overview": f"Закрыто задач: {f['done_total']} из {f['total']}.",
                "goals": [{"goal": g, "result": "частично",
                           "comment": "Условная оценка: для содержательной нужна LLM."} for g in goals],
                "carry_over": [{"key": t["key"], "reason": "Задача не завершена."}
                               for t in f["carry_over"]]}


def run_demo(cfg, llm=None) -> bool:
    cfg["vault"]["path"] = "./demo_vault"
    cfg["analysis"]["use_simulated_history"] = True
    now = cfg.now()
    dataset.init_vault(cfg, now)
    server = fake_jira.start(dataset.build(now), now.strftime("%Y-%m-%dT%H:%M:%S.000%z"))
    try:
        env = {"JIRA_URL": f"http://127.0.0.1:{server.server_port}", "JIRA_PERSONAL_TOKEN": "demo",
               "JIRA_USERNAME": "", "JIRA_API_TOKEN": "", "NO_PROXY": "127.0.0.1"}
        return asyncio.run(session(cfg, KINDS, llm or ScriptedLLM(), env))
    finally:
        server.shutdown()
