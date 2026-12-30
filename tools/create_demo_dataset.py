"""Create a clearly synthetic local dataset for UI testing only."""

import json
from collections import Counter
from pathlib import Path


def main() -> None:
    destination = Path("data/demo/dataset.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    sections = ["1"] * 10 + ["35"] * 4 + ["45"] * 4 + ["37"] * 2
    numbers: Counter[str] = Counter()
    questions = []
    for index, section in enumerate(sections, start=1):
        numbers[section] += 1
        number = numbers[section]
        questions.append({
            "id": f"{section}:{number}",
            "section": section,
            "number": number,
            "text": f"Тестове питання {index}: оберіть правильний варіант для перевірки інтерфейсу.",
            "options": [
                {"number": 1, "text": "Тестовий правильний варіант"},
                {"number": 2, "text": "Тестовий неправильний варіант"},
            ],
            "image_paths": [],
            "correct_option": 1,
            "answer_reviewed_by": "synthetic-demo",
            "explanation": "Це демонстраційне пояснення. Воно не описує правила дорожнього руху.",
            "pdr_references": "демо",
            "explanation_reviewed_by": "synthetic-demo",
        })
    destination.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "status": "reviewed_package",
                "dataset_version": "synthetic-demo-only",
                "question_count": len(questions),
                "questions": questions,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(destination.resolve())


if __name__ == "__main__":
    main()
