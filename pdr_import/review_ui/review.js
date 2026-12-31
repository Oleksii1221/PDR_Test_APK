const $ = (id) => document.getElementById(id);
let dataset;
let rows;
let current = 0;
let saved = {};
let storageKey;

function message(text, isError = false) {
  $("message").textContent = text;
  $("message").classList.toggle("error", isError);
}

function persist() {
  localStorage.setItem(storageKey, JSON.stringify(saved));
  localStorage.setItem(`${storageKey}:reviewer`, $("reviewer").value.trim());
  updateProgress();
}

function updateProgress() {
  const values = Object.values(saved);
  const answered = values.filter((item) => item.checked && item.correct_option && item.reviewed_by).length;
  const drafted = values.filter((item) => item.explanation && item.pdr_references).length;
  const explained = values.filter((item) => item.explanation_checked && item.explanation_reviewed_by).length;
  const reviewedPendingExplanation = values.filter((item) => item.checked && !item.explanation_checked).length;
  const suspicious = rows.filter((row) => row.flags.includes("visual_ocr_disagreement") || row.flags.includes("ocr_without_visible_glyph"));
  const pending = suspicious.filter((row) => !saved[row.id]?.checked).length;
  $("progress").textContent = `Звірено ${answered}/${rows.length} · чернеток ${drafted}/${rows.length} · пояснень перевірено ${explained}/${rows.length} · звірених відповідей без пояснення ${reviewedPendingExplanation} · розбіжностей OCR до звірки ${pending}`;
}

function render() {
  const row = rows[current];
  const review = saved[row.id] || {};
  $("position").textContent = `${current + 1} з ${rows.length}`;
  $("question-heading").textContent = `Тема ${row.section} · питання ${row.number}`;
  $("question-text").textContent = row.text;
  $("source-location").textContent = `PDF відповідей: сторінка ${row.source_page}, рядок ${row.source_row + 1}, колонка ${row.source_column}`;
  $("scan").src = row.scan_image;
  const visual = row.visual_candidate_option == null ? "немає" : `${row.visual_candidate_option} (${row.visual_neighbors_agree}/3 найближчі зразки збігаються)`;
  const crosscheck = row.visual_crosscheck_option == null ? "немає" : `${row.visual_crosscheck_option} (${row.visual_crosscheck_neighbors_agree}/5 найближчих зразків)`;
  const warning = row.flags.includes("visual_ocr_disagreement") ? " Увага: OCR і форма цифри не збігаються." :
    row.flags.includes("ocr_without_visible_glyph") ? " Увага: OCR показує цифру, але у відповідній ділянці скану її не знайдено." : "";
  $("ocr-hint").textContent = `Підказка OCR: ${row.candidate_option ?? "не розпізнано"}. Підказка за формою цифри для порожнього OCR: ${visual}. Перехресна перевірка OCR: ${crosscheck}.${warning} Це не підтверджені відповіді. Ознаки невизначеності: ${row.flags.join(", ") || "немає"}.`;
  $("use-hint").disabled = row.candidate_option == null && row.visual_candidate_option == null;
  const options = $("options");
  options.replaceChildren();
  const answerChoices = $("answer-choices");
  answerChoices.replaceChildren();
  for (const option of row.options) {
    const item = document.createElement("li");
    item.textContent = option.text;
    options.append(item);
    const label = document.createElement("label");
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "correct-option";
    radio.value = String(option.number);
    radio.checked = review.correct_option === option.number;
    radio.addEventListener("change", () => {
      if (option.number !== review.correct_option) {
        $("checked-scan").checked = false;
        $("explanation-checked").checked = false;
      }
    });
    label.append(radio, document.createTextNode(String(option.number)));
    answerChoices.append(label);
  }
  const images = $("question-images");
  images.replaceChildren();
  for (const path of row.image_paths) {
    const image = document.createElement("img");
    image.src = path;
    image.alt = `Ілюстрація до питання ${row.id}`;
    images.append(image);
  }
  $("checked-scan").checked = Boolean(review.checked);
  $("explanation").value = review.explanation || "";
  $("references").value = review.pdr_references || "";
  $("explanation-checked").checked = Boolean(review.explanation_checked);
  $("previous").disabled = current === 0;
  $("next").disabled = current === rows.length - 1;
  message(review.checked ? "Цю відповідь уже звірено зі сканом." : "Перевірте номер відповіді в синій рамці на скані.");
}

function saveCurrent(event) {
  event.preventDefault();
  const row = rows[current];
  const selected = document.querySelector('input[name="correct-option"]:checked');
  const reviewer = $("reviewer").value.trim();
  if (!reviewer || !selected || !$("checked-scan").checked) {
    message("Вкажіть перевіряча, правильний варіант і підтвердіть звірку зі сканом.", true);
    return;
  }
  const explanation = $("explanation").value.trim();
  const references = $("references").value.trim();
  const explanationChecked = $("explanation-checked").checked;
  if (explanationChecked && (!explanation || !references)) {
    message("Для підтвердження пояснення заповніть текст і джерело.", true);
    return;
  }
  saved[row.id] = {
    correct_option: Number(selected.value),
    source_page: row.source_page,
    reviewed_by: reviewer,
    checked: true,
    explanation,
    pdr_references: references,
    explanation_checked: explanationChecked,
    explanation_reviewed_by: explanationChecked ? reviewer : "",
  };
  persist();
  if (event.submitter?.id === "save-next" && current < rows.length - 1) {
    current += 1;
    render();
  } else {
    message(`Збережено ${row.id}.`);
  }
}

function saveDraft() {
  const row = rows[current];
  const explanation = $("explanation").value.trim();
  const pdrReferences = $("references").value.trim();
  if (!explanation && !pdrReferences) {
    message("Напишіть пояснення або вкажіть пункт ПДР перед збереженням чернетки.", true);
    return;
  }
  saved[row.id] = {
    ...(saved[row.id] || {}),
    explanation,
    pdr_references: pdrReferences,
    explanation_checked: false,
    explanation_reviewed_by: "",
  };
  $("explanation-checked").checked = false;
  persist();
  message(`Чернетку для ${row.id} збережено. Відповідь зі скану цим не підтверджено.`);
}

function clearDraft() {
  const row = rows[current];
  const review = saved[row.id];
  if (!review?.explanation && !review?.pdr_references) return;
  if (review.checked) {
    saved[row.id] = { ...review, explanation: "", pdr_references: "",
      explanation_checked: false, explanation_reviewed_by: "" };
  } else {
    delete saved[row.id];
  }
  persist();
  render();
  message(`Чернетку для ${row.id} очищено.`);
}

function useHint() {
  const row = rows[current];
  const candidate = row.candidate_option ?? row.visual_candidate_option;
  const radio = [...document.querySelectorAll('input[name="correct-option"]')]
    .find((item) => Number(item.value) === candidate);
  if (!radio) return;
  radio.checked = true;
  $("checked-scan").checked = false;
  $("explanation-checked").checked = false;
  message(`Підставлено неперевірену підказку ${candidate}. Звірте цифру зі сканом і підтвердьте вручну.`);
}

function csv(rowsToWrite) {
  const quote = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;
  return `\ufeff${rowsToWrite.map((row) => row.map(quote).join(",")).join("\r\n")}\r\n`;
}

function download(name, content, type) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function exportAnswers() {
  const output = [["id", "correct_option", "source_page", "reviewed_by"]];
  for (const row of rows) {
    const review = saved[row.id];
    if (review?.checked && row.options.some((option) => option.number === review.correct_option) && review.reviewed_by) {
      output.push([row.id, review.correct_option, row.source_page, review.reviewed_by]);
    }
  }
  download("reviewed-answers.csv", csv(output), "text/csv;charset=utf-8");
  message(`Експортовано ${output.length - 1} із ${rows.length} відповідей для перегляду. Для пакувальника збережіть JSON-копію.`);
}

function exportExplanations() {
  const output = [["id", "explanation", "pdr_references"]];
  for (const row of rows) {
    const review = saved[row.id];
    if (review?.explanation && review?.pdr_references) {
      output.push([row.id, review.explanation, review.pdr_references]);
    }
  }
  download("explanations.csv", csv(output), "text/csv;charset=utf-8");
  message(`Експортовано ${output.length - 1} із ${rows.length} пояснень для перегляду. Для пакувальника збережіть JSON-копію.`);
}

async function importBackup(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const backup = JSON.parse(await file.text());
    if (backup.questions_sha256 !== dataset.questions_sha256 || backup.answers_sha256 !== dataset.answers_sha256 ||
        backup.answer_mapping_sha256 !== dataset.answer_mapping_sha256 ||
        !backup.saved || typeof backup.saved !== "object" || Array.isArray(backup.saved)) {
      throw new Error("Копія належить іншій версії джерел або карти відповідей чи пошкоджена. Для перенесення використайте carry-review.");
    }
    const known = new Map(rows.map((row) => [row.id, row]));
    for (const [id, review] of Object.entries(backup.saved)) {
      const row = known.get(id);
      const hasAnswer = row && row.options.some((option) => option.number === review?.correct_option);
      const validChecked = review?.checked !== true ||
        (hasAnswer && review.source_page === row.source_page &&
         typeof review.reviewed_by === "string" && Boolean(review.reviewed_by.trim()));
      const validExplanation = review?.explanation_checked !== true ||
        (typeof review.explanation === "string" && Boolean(review.explanation.trim()) &&
         typeof review.pdr_references === "string" && Boolean(review.pdr_references.trim()) &&
         typeof review.explanation_reviewed_by === "string" && Boolean(review.explanation_reviewed_by.trim()));
      if (!row || !review || typeof review !== "object" || Array.isArray(review) ||
          (review.correct_option != null && !hasAnswer) ||
          (review.source_page != null && review.source_page !== row.source_page) ||
          (review.checked != null && typeof review.checked !== "boolean") ||
          (review.explanation_checked != null && typeof review.explanation_checked !== "boolean") ||
          (review.explanation != null && typeof review.explanation !== "string") ||
          (review.pdr_references != null && typeof review.pdr_references !== "string") ||
          (review.explanation_reviewed_by != null && typeof review.explanation_reviewed_by !== "string") ||
          !validChecked || !validExplanation) {
        throw new Error(`Некоректний запис у копії: ${id}`);
      }
    }
    saved = backup.saved;
    $("reviewer").value = backup.reviewer || "";
    persist();
    render();
    message("Резервну копію відновлено.");
  } catch (error) { message(error.message, true); }
  event.target.value = "";
}

async function start() {
  const response = await fetch("review-data.json");
  if (!response.ok) throw new Error("Не вдалося завантажити дані перевірки.");
  dataset = await response.json();
  if (dataset.status !== "unverified" || !Array.isArray(dataset.questions) || !dataset.questions.length ||
      !/^[a-f0-9]{64}$/.test(dataset.answer_mapping_sha256 || "")) {
    throw new Error("Некоректні дані для перевірки.");
  }
  rows = dataset.questions;
  storageKey = `pdr-review:${dataset.questions_sha256}:${dataset.answers_sha256}:${dataset.answer_mapping_sha256}`;
  saved = JSON.parse(localStorage.getItem(storageKey) || "{}");
  $("reviewer").value = localStorage.getItem(`${storageKey}:reviewer`) || "";
  $("review-form").addEventListener("submit", saveCurrent);
  $("save-draft").addEventListener("click", saveDraft);
  $("clear-draft").addEventListener("click", clearDraft);
  for (const field of ["explanation", "references"]) {
    $(field).addEventListener("input", () => { $("explanation-checked").checked = false; });
  }
  $("use-hint").addEventListener("click", useHint);
  $("reviewer").addEventListener("change", persist);
  $("previous").addEventListener("click", () => { current -= 1; render(); });
  $("next").addEventListener("click", () => { current += 1; render(); });
  $("next-unreviewed").addEventListener("click", () => {
    const found = rows.findIndex((row, index) => index > current && !saved[row.id]?.checked);
    if (found < 0) message("Далі немає неперевірених питань.");
    else { current = found; render(); }
  });
  $("next-suspicious").addEventListener("click", () => {
    const flagged = (row) => row.flags.includes("visual_ocr_disagreement") || row.flags.includes("ocr_without_visible_glyph");
    const found = rows.findIndex((row, index) => index > current && flagged(row) && !saved[row.id]?.checked);
    if (found >= 0) { current = found; render(); }
    else message("Далі немає неперевірених розбіжностей OCR.");
  });
  $("next-unexplained").addEventListener("click", () => {
    const found = rows.findIndex((row, index) => index > current &&
      !saved[row.id]?.explanation_checked);
    if (found < 0) message("Далі немає питань без пояснення.");
    else { current = found; render(); }
  });
  $("next-reviewed-unexplained").addEventListener("click", () => {
    const found = rows.findIndex((row, index) => index > current &&
      saved[row.id]?.checked && !saved[row.id]?.explanation_checked);
    if (found < 0) message("Далі немає звірених відповідей без перевіреного пояснення.");
    else { current = found; render(); }
  });
  $("jump-button").addEventListener("click", () => {
    const found = rows.findIndex((row) => row.id === $("jump").value.trim());
    if (found < 0) message("Такого ID питання немає.", true);
    else { current = found; render(); }
  });
  for (const [buttonId, className] of [["scan-contrast", "high-contrast"], ["scan-zoom", "zoomed"]]) {
    $(buttonId).addEventListener("click", () => {
      const active = $("scan").classList.toggle(className);
      $(buttonId).setAttribute("aria-pressed", String(active));
    });
  }
  $("export-answers").addEventListener("click", exportAnswers);
  $("export-explanations").addEventListener("click", exportExplanations);
  $("export-backup").addEventListener("click", () => download("pdr-review-backup.json", JSON.stringify({
    questions_sha256: dataset.questions_sha256, answers_sha256: dataset.answers_sha256,
    answer_mapping_sha256: dataset.answer_mapping_sha256,
    reviewer: $("reviewer").value.trim(), saved,
  }), "application/json"));
  $("import-backup").addEventListener("change", importBackup);
  updateProgress();
  render();
}

start().catch((error) => message(error.message, true));
