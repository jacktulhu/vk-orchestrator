"""Локальная имитация REST API Jira: позволяет проверить настоящий MCP-сервер без сети."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .dataset import Ticket

STATUS = {"todo": ("To Do", "new"), "progress": ("In Progress", "indeterminate"),
          "review": ("In Review", "indeterminate"), "done": ("Done", "done")}


def issue_json(index: int, ticket: Ticket, now: str) -> dict:
    name, category = STATUS[ticket.status]
    fields = {
        "summary": ticket.summary, "description": ticket.description, "labels": ticket.labels,
        "issuetype": {"id": "1", "name": "Epic" if ticket.is_epic else "Task"},
        "status": {"id": "1", "name": name,
                   "statusCategory": {"id": 1, "key": category, "name": name, "colorName": "blue"}},
        "created": now, "updated": now, "project": {"id": "1", "key": "TEAM", "name": "Team"}}
    if ticket.parent is not None:
        fields["parent"] = {"id": str(ticket.parent + 1), "key": f"TEAM-{ticket.parent + 1}",
                            "fields": {"summary": "Epic"}}
    return {"id": str(index), "key": f"TEAM-{index}", "fields": fields,
            "changelog": {"histories": []}}


def start(tickets: list[Ticket], now: str) -> ThreadingHTTPServer:
    issues = [issue_json(i, t, now) for i, t in enumerate(tickets, 1)]

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, params: dict) -> None:
            path, code = urlparse(self.path).path, 200
            if path.endswith("/search"):
                # понимаем только фильтр по метке спринта, остальное отбирает оркестратор
                jql = str(params.get("jql", ""))
                rows = [i for i in issues
                        if "sprint-12" not in jql or "sprint-12" in i["fields"]["labels"]]
                at, size = int(params.get("startAt", 0)), int(params.get("maxResults", 50))
                body = {"startAt": at, "maxResults": size, "total": len(rows),
                        "issues": rows[at : at + size]}
            elif "/issue/" in path:
                key = path.rsplit("/", 1)[-1]
                body = next((i for i in issues if i["key"] == key), None)
                code = 200 if body else 404
            elif path.endswith("/field"):
                body = []
            elif path.endswith("/serverInfo"):
                body = {"version": "9.12.0", "deploymentType": "Server"}
            else:
                body = {"name": "demo", "displayName": "Demo"}
            data = json.dumps(body or {}, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply({k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()})

        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            self._reply(json.loads(self.rfile.read(size) or b"{}"))

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
