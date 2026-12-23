"""Вымышленная команда из 15 инженеров и жизненные циклы её задач."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

TEAM = {
    "Backend": ["Анна Смирнова", "Игорь Лебедев", "Олег Фомин", "Дарья Котова"],
    "iOS": ["Павел Зуев", "Мария Белова", "Тимур Асадов"],
    "Android": ["Елена Орлова", "Никита Громов", "Вера Седова"],
    "Frontend": ["Артём Волков", "Юлия Попова"],
    "QA": ["Ксения Мирова", "Роман Дьяков"],
    "DevOps": ["Сергей Ким"],
}
EPICS = ["Новая система оплаты", "Мобильное приложение 3.0", "Надёжность платформы",
         "Обновление внутренней админки"]
SPRINT_START_DAYS = 12

# (название, номер эпика, исполнитель, создана дней назад, [(часов назад, статус)], в спринте, блок)
D = 24
TASKS = [
    ("API создания платежа", 0, "Анна Смирнова", 14, [(9*D, "progress"), (30, "review"), (5, "done")], 1, 0),
    ("Возвраты по банковским картам", 0, "Анна Смирнова", 14, [(4, "progress")], 1, 0),
    ("Интеграция с платёжным шлюзом", 0, "Игорь Лебедев", 14, [(6*D, "progress")], 1, 1),
    ("Журнал платёжных операций", 0, "Олег Фомин", 14, [(8*D, "progress"), (3*D, "done")], 1, 0),
    ("Лимиты запросов к API", 2, "Олег Фомин", 13, [(20, "progress")], 1, 0),
    ("Миграция таблицы заказов", 2, "Дарья Котова", 14, [(5*D, "progress")], 1, 0),
    ("Срочная выгрузка для бухгалтерии", None, "Дарья Котова", 6, [(5*D, "progress"), (4*D, "done")], 1, 0),
    ("Экран оплаты на iOS", 1, "Павел Зуев", 14, [(7*D, "progress"), (18, "review")], 1, 0),
    ("Вход по Face ID", 1, "Мария Белова", 14, [(8*D, "progress"), (2*D, "done")], 1, 0),
    ("Push-уведомления на iOS", 1, "Мария Белова", 13, [(22, "progress")], 1, 0),
    ("Сбой при запуске на старых iPhone", 1, "Тимур Асадов", 4, [(3*D, "progress"), (10, "done")], 1, 0),
    ("Офлайн-режим на iOS", 1, "Тимур Асадов", 13, [], 1, 0),
    ("Экран оплаты на Android", 1, "Елена Орлова", 14, [(4*D, "progress")], 1, 0),
    ("Биометрический вход на Android", 1, "Никита Громов", 14, [(7*D, "progress"), (26, "review"), (3, "done")], 1, 0),
    ("Тёмная тема на Android", 1, "Вера Седова", 5, [(2*D, "progress")], 1, 0),
    ("Форма оплаты в веб-версии", 0, "Артём Волков", 14, [(6*D, "progress"), (12, "review")], 1, 0),
    ("Фильтры в админке", 3, "Юлия Попова", 14, [(6*D, "progress"), (4*D, "done")], 1, 0),
    ("Новая таблица пользователей в админке", 3, "Юлия Попова", 13, [(2*D, "progress"), (7, "done")], 1, 0),
    ("Автотесты платёжного сценария", 0, "Ксения Мирова", 14, [(4*D, "progress")], 1, 1),
    ("Регресс мобильного релиза", 1, "Роман Дьяков", 13, [(15, "progress")], 1, 0),
    ("Мониторинг задержек API", 2, "Сергей Ким", 14, [(8*D, "progress"), (2*D, "done")], 1, 0),
    ("Резервное копирование базы", 2, "Сергей Ким", 3, [(2*D, "progress"), (6, "review")], 1, 0),
    ("Аналитика отказов при оплате", 0, "Игорь Лебедев", 10, [], 0, 0),
    ("Виджет для главного экрана", 1, "Павел Зуев", 9, [], 0, 0),
]
PRIORITIES = (EPICS[0], EPICS[1])


@dataclass
class Ticket:
    summary: str
    parent: int | None
    labels: list[str]
    description: str
    status: str
    is_epic: bool = False


def build(now: datetime) -> list[Ticket]:
    """Сначала эпики, затем задачи. parent это индекс эпика в том же списке."""
    def stamp(hours: float) -> int:
        return int((now - timedelta(hours=hours)).timestamp())

    team_of = {name: team for team, names in TEAM.items() for name in names}
    result = [Ticket(name, None, ["orchestrator_demo"],
                     f"Тестовый эпик. simhist created {stamp(30 * D)} then {stamp(12 * D)} progress",
                     "progress", True) for name in EPICS]
    for summary, epic, dev, age, moves, in_sprint, blocked in TASKS:
        labels = ["orchestrator_demo", "dev_" + dev.replace(" ", "_"), "team_" + team_of[dev]]
        labels += ["sprint-12"] * in_sprint + ["blocked"] * blocked
        history = "".join(f" then {stamp(h)} {code}" for h, code in moves)
        result.append(Ticket(summary, epic, labels,
                             f"Тестовая задача. simhist created {stamp(age * D)}{history}",
                             moves[-1][1] if moves else "todo"))
    return result


def init_vault(cfg, now: datetime) -> None:
    """Создать примеры заметок. Уже существующие файлы не перезаписываются."""
    start = now.date() - timedelta(days=SPRINT_START_DAYS)
    vault = cfg["vault"]
    notes: dict[Path, str] = {
        cfg.note("priorities_file"): (
            "---\nowner: Руководитель разработки\nquarter: Q4\n---\n\n# Приоритеты\n\n"
            + "".join(f"{i}. {name}\n" for i, name in enumerate(PRIORITIES, 1))),
        cfg.note("epics_file"): (
            "---\ntags: [strategy, status]\nowner: Руководитель разработки\n---\n\n# Статус эпиков\n\n"
            f"## {vault['epics_heading']}\n\n## Мои заметки\n\nОбсудить оплату с финансовым отделом.\n"),
        cfg.note("sprint_file"): (
            f"---\nsprint: 12\nstart: {start}\nend: {start + timedelta(days=14)}\ntags: [sprint]\n---\n\n"
            f"# Спринт 12\n\n## {vault['sprint_goals_heading']}\n\n"
            "1. Запустить приём платежей через новый шлюз.\n"
            "2. Выпустить биометрический вход на iOS и Android.\n"
            "3. Настроить мониторинг задержек API.\n\n"
            f"## {vault['sprint_heading']}\n\n## Личные выводы\n\nЗаполню после встречи с командой.\n"),
        cfg.vault / vault["daily_dir"] / f"{now:%Y-%m-%d}.md": (
            f"---\ndate: {now:%Y-%m-%d}\nmood: рабочее\n---\n\n## План дня\n\n"
            "- [ ] Созвон с [[Финансовый отдел]]\n- [x] Разобрать почту\n\n"
            f"## {vault['daily_heading']}\n\n## Заметки\n\n> [!note] Мысль\n> Не забыть про отпуск Дарьи.\n"),
    }
    for path, text in notes.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
