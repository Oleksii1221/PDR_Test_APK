"""Compare independent answer readings for review triage, never approval."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .review import answer_mapping_sha256


def compare_reference_answers(mapping_json: Path, reference_json: Path) -> dict:
    mapping = json.loads(mapping_json.read_text(encoding="utf-8"))
    reference_bytes = reference_json.read_bytes()
    reference = json.loads(reference_bytes.decode("utf-8-sig"))
    mapped = mapping.get("answers")
    external = reference.get("questions")
    if (mapping.get("schema_version") != 1 or mapping.get("status") != "unverified"
            or not isinstance(mapped, list) or not mapped
            or mapping.get("question_count") != len(mapped)
            or not isinstance(external, list)):
        raise ValueError("Invalid answer mapping or independent reference")

    by_id = {}
    for question in external:
        section = str(question["section"])
        if section.startswith("33."):
            section = "33"  # HSC's section 33 uses continuous question numbers.
        number = question["number"]
        option = question["correctNumber"]
        if type(number) is not int or type(option) is not int or not 1 <= option <= 8:
            raise ValueError("Invalid independent reference number or answer")
        key = f"{section}:{number}"
        if key in by_id:
            raise ValueError(f"Duplicate independent reference ID: {key}")
        by_id[key] = option

    mapped_ids = [item["id"] for item in mapped]
    if len(set(mapped_ids)) != len(mapped_ids) or set(mapped_ids) != set(by_id):
        raise ValueError("Independent reference does not cover exactly the mapped question IDs")

    report = {
        "status": "diagnostic_only",
        "questions_sha256": mapping["questions_sha256"],
        "answers_sha256": mapping["answers_sha256"],
        "answer_mapping_sha256": answer_mapping_sha256(mapping),
        "reference_sha256": hashlib.sha256(reference_bytes).hexdigest(),
        "question_count": len(mapped),
        "ocr_same_count": 0,
        "visual_same_count": 0,
        "ocr_disagreements": [],
        "visual_disagreements": [],
        "no_hint": [],
    }
    for item in mapped:
        key = item["id"]
        detail = {
            "id": key,
            "source_page": item["source_page"],
            "source_row": item["source_row"],
            "source_column": item["source_column"],
            "reference_option": by_id[key],
        }
        if item["candidate_option"] is not None:
            if item["candidate_option"] == by_id[key]:
                report["ocr_same_count"] += 1
            else:
                report["ocr_disagreements"].append({**detail, "ocr_option": item["candidate_option"]})
        elif item.get("visual_candidate_option") is not None:
            if item["visual_candidate_option"] == by_id[key]:
                report["visual_same_count"] += 1
            else:
                report["visual_disagreements"].append({
                    **detail, "visual_option": item["visual_candidate_option"]
                })
        else:
            report["no_hint"].append(detail)
    return report
