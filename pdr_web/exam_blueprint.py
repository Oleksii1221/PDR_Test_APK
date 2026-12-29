"""Category-specific question pools for the current HSC topic layout."""

from __future__ import annotations

import secrets
import re
from typing import Any


TOPIC_COUNTS = {"rules": 10, "safety": 4, "vehicle": 4, "first_aid": 2}
CATEGORY_GROUPS = {
    "A1": ("A",), "A": ("A",),
    "B1": ("B",), "B": ("B",),
    "C1": ("C",), "C": ("C",),
    "D1": ("D",), "D": ("D",),
    "BE": ("B", "trailer"),
    "C1E": ("C", "trailer"), "CE": ("C", "trailer"),
    "D1E": ("D", "trailer"), "DE": ("D", "trailer"),
    "T": ("T",),
}
SECTION_GROUP_STARTS = {40: "A", 44: "B", 48: "C", 52: "D", 56: "trailer", 60: "T"}
SECTION_TOPIC_ORDER = ("rules", "vehicle", "rules", "safety")


def section_topic(section: str) -> tuple[str, str]:
    """Return (topic, vehicle group); fail closed for an unfamiliar PDF layout."""
    if not isinstance(section, str) or not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)?", section):
        raise ValueError(f"Unknown HSC section: {section}")
    number = int(section.split(".", 1)[0])
    if 1 <= number <= 34:
        return "rules", "common"
    if number == 35 or number in (38, 39):
        return "safety", "common"
    if number == 36:
        return "rules", "common"
    if number == 37:
        return "first_aid", "common"
    for first, group in SECTION_GROUP_STARTS.items():
        if first <= number < first + 4:
            return SECTION_TOPIC_ORDER[number - first], group
    raise ValueError(f"Unknown HSC section: {section}")


def pools_for_category(questions: dict[str, dict[str, Any]], category: str) -> dict[str, list[str]]:
    if category not in CATEGORY_GROUPS:
        raise ValueError(f"Unknown vehicle category: {category}")
    groups = set(CATEGORY_GROUPS[category])
    vehicle_group = "trailer" if "trailer" in groups else next(iter(groups))
    pools: dict[str, list[str]] = {topic: [] for topic in TOPIC_COUNTS}
    for key, question in questions.items():
        topic, group = section_topic(question["section"])
        if topic == "vehicle":
            allowed = group == vehicle_group
        else:
            allowed = group == "common" or group in groups
        if allowed:
            pools[topic].append(key)
    return pools


def available_categories(questions: dict[str, dict[str, Any]]) -> list[str]:
    return [
        category for category in CATEGORY_GROUPS
        if all(len(pool) >= TOPIC_COUNTS[topic]
               for topic, pool in pools_for_category(questions, category).items())
    ]


def select_exam_questions(questions: dict[str, dict[str, Any]], category: str) -> list[str]:
    pools = pools_for_category(questions, category)
    if any(len(pools[topic]) < count for topic, count in TOPIC_COUNTS.items()):
        raise ValueError(f"Not enough reviewed questions for category {category}")
    random = secrets.SystemRandom()
    selected = [key for topic, count in TOPIC_COUNTS.items()
                for key in random.sample(pools[topic], count)]
    if len(set(selected)) != sum(TOPIC_COUNTS.values()):
        raise ValueError("Exam topic pools overlap")
    random.shuffle(selected)
    return selected
