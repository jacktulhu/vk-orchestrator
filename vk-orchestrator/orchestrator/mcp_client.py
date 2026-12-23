"""MCP-клиент: запускает готовый сервер mcp-atlassian и вызывает его инструменты."""
from __future__ import annotations

import json
import os
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ALLOWED_TOOLS = ("jira_search", "jira_get_issue")  # только чтение


class JiraMCP:
    def __init__(self, session: ClientSession):
        self.session = session

    async def tool_specs(self) -> list[dict]:
        tools = (await self.session.list_tools()).tools
        specs = [{"type": "function", "function": {
            "name": t.name, "description": (t.description or "")[:600],
            "parameters": t.inputSchema}} for t in tools if t.name in ALLOWED_TOOLS]
        if not any(s["function"]["name"] == "jira_search" for s in specs):
            raise RuntimeError("MCP-сервер не предоставил jira_search. Проверьте доступ к Jira")
        return specs

    async def call(self, name: str, arguments: dict) -> dict:
        if name not in ALLOWED_TOOLS:
            raise ValueError(f"Инструмент {name} запрещён")
        result = await self.session.call_tool(name, arguments)
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if result.isError:
            raise RuntimeError(text)
        data = json.loads(text)
        if isinstance(data, dict) and data.get("error"):
            raise RuntimeError(str(data["error"]))
        return data


@asynccontextmanager
async def connect_jira(jira_env: dict[str, str]):
    binary = Path(sys.executable).parent / "mcp-atlassian"
    command = str(binary) if binary.exists() else shutil.which("mcp-atlassian")
    if not command:
        raise SystemExit("Не найден mcp-atlassian. Выполните: pip install -r requirements.txt")
    params = StdioServerParameters(command=command, args=["--transport", "stdio"], env={
        **os.environ, "READ_ONLY_MODE": "true", "TZ": "UTC", "TOOLSETS": "all",
        "ENABLED_TOOLS": ",".join(ALLOWED_TOOLS), **jira_env})
    with open(os.devnull, "w") as quiet:
        log = sys.stderr if os.getenv("MCP_DEBUG") else quiet
        async with stdio_client(params, errlog=log) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield JiraMCP(session)
