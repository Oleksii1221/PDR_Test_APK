const $ = (id) => document.getElementById(id);
let attempt = null;
let currentIndex = 0;
let timerHandle = null;

async function request(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  let payload;
  try { payload = await response.json(); } catch { payload = {}; }
  if (!response.ok) throw new Error(payload.detail || `Помилка сервера (${response.status})`);
  return payload;
}

function show(name) {
  for (const id of ["welcome", "exam", "result"]) $(id).classList.toggle("hidden", id !== name);
  $("global-error").classList.add("hidden");
}

function error(message) {
  $("global-error").textContent = message;
  $("global-error").classList.remove("hidden");
}

function optionText(question, number) {
  return question.options.find((item) => item.number === number)?.text || "—";
}

function renderTimer() {
  if (!attempt || attempt.finished_at !== null) return;
  const remaining = Math.max(0, attempt.expires_at - Math.floor(Date.now() / 1000));
  const minutes = String(Math.floor(remaining / 60)).padStart(2, "0");
  const seconds = String(remaining % 60).padStart(2, "0");
  $("timer").textContent = `${minutes}:${seconds}`;
  $("timer").parentElement.classList.toggle("urgent", remaining <= 120);
  if (remaining === 0) refreshAttempt();
}

async function refreshAttempt() {
  if (!attempt || attempt.finished_at !== null) return;
  try {
    attempt = await request(`/api/exams/${encodeURIComponent(attempt.attempt_id)}`);
    render();
  } catch (failure) { error(failure.message); }
}

function renderNavigation() {
  const nav = $("question-nav");
  nav.replaceChildren();
  attempt.questions.forEach((question, index) => {
    const button = document.createElement("button");
    const answered = attempt.answers[question.id];
    button.type = "button";
    button.textContent = String(index + 1);
    button.setAttribute("aria-label", `Питання ${index + 1}${answered ? ", відповідь збережено" : ""}`);
    button.classList.toggle("current", currentIndex === index);
    button.classList.toggle("done", Boolean(answered?.correct));
    button.classList.toggle("wrong", Boolean(answered && !answered.correct));
    button.addEventListener("click", () => { currentIndex = index; render(); });
    nav.append(button);
  });
  $("answered-count").textContent = `${attempt.answered_count}/20`;
  $("mistakes-count").textContent = `${attempt.mistakes}/2`;
}

function renderFeedback(answer) {
  const box = $("feedback");
  box.replaceChildren();
  box.classList.toggle("hidden", !answer);
  box.classList.toggle("wrong", Boolean(answer && !answer.correct));
  if (!answer) return;
  const title = document.createElement("strong");
  title.textContent = answer.correct ? "Правильно" : "Неправильно";
  const explanation = document.createElement("p");
  explanation.textContent = answer.explanation;
  const references = document.createElement("small");
  references.textContent = `Пункти ПДР: ${answer.pdr_references}`;
  box.append(title, explanation, references);
}

function renderQuestion() {
  const question = attempt.questions[currentIndex];
  const answer = attempt.answers[question.id];
  $("question-position").textContent = `${currentIndex + 1} з 20`;
  $("question-topic").textContent = `Тема ${question.section} · питання ${question.number}`;
  $("question-text").textContent = question.text;
  const imageBox = $("question-images");
  imageBox.replaceChildren();
  for (const url of question.image_urls) {
    const img = document.createElement("img");
    img.src = url;
    img.alt = `Ілюстрація до питання ${currentIndex + 1}`;
    imageBox.append(img);
  }
  const options = $("options");
  options.replaceChildren();
  for (const choice of question.options) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "option";
    button.disabled = Boolean(answer);
    if (answer) {
      button.classList.toggle("correct", choice.number === answer.correct_option);
      button.classList.toggle("incorrect", choice.number === answer.selected_option && !answer.correct);
    }
    const number = document.createElement("span");
    number.className = "option-number";
    number.textContent = String(choice.number);
    const label = document.createElement("span");
    label.textContent = choice.text;
    button.append(number, label);
    button.addEventListener("click", () => submitAnswer(question.id, choice.number));
    options.append(button);
  }
  renderFeedback(answer);
  $("next-button").textContent = answer ? "Наступне питання" : "Пропустити поки що";
}

function renderResult() {
  clearInterval(timerHandle);
  sessionStorage.removeItem("pdr-attempt-id");
  const passed = attempt.passed;
  const reason = attempt.finish_reason;
  $("result-title").textContent = passed ? "Іспит складено" : "Іспит завершено";
  const reasonText = reason === "timeout" ? "Час вийшов." : reason === "mistakes" ? "Допущено три помилки." : reason === "stopped" ? "Ви завершили іспит достроково." : "Усі питання пройдено.";
  $("result-summary").textContent = `${reasonText} Відповідей: ${attempt.answered_count} із 20. Помилок: ${attempt.mistakes}.`;
  const list = $("review-list");
  list.replaceChildren();
  attempt.questions.forEach((question, index) => {
    const chosen = attempt.answers[question.id];
    const solution = attempt.solutions[question.id];
    const article = document.createElement("article");
    article.className = "review-item";
    const heading = document.createElement("h3");
    heading.textContent = `${index + 1}. ${question.text}`;
    const selected = document.createElement("p");
    selected.className = chosen?.correct ? "good" : "bad";
    selected.textContent = chosen ? `Ваша відповідь: ${optionText(question, chosen.selected_option)}` : "Без відповіді";
    const correct = document.createElement("p");
    correct.textContent = `Правильна відповідь: ${optionText(question, solution.correct_option)}`;
    const explanation = document.createElement("p");
    explanation.textContent = solution.explanation;
    const references = document.createElement("p");
    references.textContent = `Пункти ПДР: ${solution.pdr_references}`;
    article.append(heading, selected, correct, explanation, references);
    list.append(article);
  });
  show("result");
}

function render() {
  if (!attempt) return;
  if (attempt.finished_at !== null) { renderResult(); return; }
  show("exam");
  renderTimer();
  renderNavigation();
  renderQuestion();
}

async function submitAnswer(questionId, option) {
  if (!attempt || attempt.answers[questionId]) return;
  try {
    attempt = await request(`/api/exams/${encodeURIComponent(attempt.attempt_id)}/answers`, {
      method: "POST", body: JSON.stringify({ question_id: questionId, option }),
    });
    render();
  } catch (failure) {
    if (failure.message.includes("finished") || failure.message.includes("answered")) await refreshAttempt();
    else error(failure.message);
  }
}

async function startExam() {
  $("start-button").disabled = true;
  $("welcome-status").textContent = "Готуємо білет…";
  try {
    attempt = await request("/api/exams", { method: "POST" });
    sessionStorage.setItem("pdr-attempt-id", attempt.attempt_id);
    currentIndex = 0;
    clearInterval(timerHandle);
    timerHandle = setInterval(renderTimer, 1000);
    render();
  } catch (failure) { error(failure.message); }
  finally {
    $("start-button").disabled = false;
    $("welcome-status").textContent = "";
  }
}

$("start-button").addEventListener("click", startExam);
$("again-button").addEventListener("click", startExam);
$("next-button").addEventListener("click", () => {
  const next = attempt.questions.findIndex((question, index) => index > currentIndex && !attempt.answers[question.id]);
  currentIndex = next >= 0 ? next : (currentIndex + 1) % attempt.questions.length;
  render();
});
$("finish-button").addEventListener("click", async () => {
  if (!confirm("Завершити іспит і переглянути результат?")) return;
  try {
    attempt = await request(`/api/exams/${encodeURIComponent(attempt.attempt_id)}/finish`, { method: "POST" });
    render();
  } catch (failure) { error(failure.message); }
});

(async () => {
  try {
    const info = await request("/api/info");
    const demo = info.dataset_version.startsWith("synthetic-");
    $("source-label").textContent = demo ? "Демонстраційний режим · тестові дані" : "Питання з офіційної бази ГСЦ МВС";
    $("welcome-status").textContent = demo ? "Це демо інтерфейсу з вигаданими питаннями." : `У базі ${info.question_pool} перевірених питань.`;
    const saved = sessionStorage.getItem("pdr-attempt-id");
    if (saved) {
      attempt = await request(`/api/exams/${encodeURIComponent(saved)}`);
      timerHandle = setInterval(renderTimer, 1000);
      render();
    }
  } catch (failure) { error(failure.message); }
})();
