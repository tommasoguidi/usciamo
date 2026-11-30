// Pookie: a little heart that pleads. At every no the Yes grows, the No asks
// again, and the heart takes it worse. The rules every template follows are
// in templates/README.md.

// What the No says after each dodge. The second and third follow the
// recipient's gender, so the manifest sets gendered_copy, and there is a
// neutral form for when none is given.
const NO_LABELS = {
  f: ["No", "Sicura?", "Sicura sicura?", "Pensaci bene", "Guarda che piango"],
  m: ["No", "Sicuro?", "Sicuro sicuro?", "Pensaci bene", "Guarda che piango"],
  neutral: ["No", "Davvero?", "Davvero davvero?", "Pensaci bene", "Guarda che piango"],
};
// What the heart says meanwhile, one line per dodge but the last.
const PLEAS = ["ehm...", "ma come no?", "ti offro anche il dolce", "*singhiozzo*"];
// After the last dodge (the manifest's no_gag_limit) the No is a real one.
const GIVEN_UP = { label: "Ok, davvero no", plea: "va bene, rispetto" };
const MOODS = {
  hopeful: "Un cuoricino speranzoso",
  worried: "Un cuoricino preoccupato",
  crying: "Un cuoricino in lacrime",
};
const DEFAULT_MESSAGE = "Ho una cosa da chiederti.";
const SEND_FAILED = "Non è partita, riprova tra un attimo.";

let invite;
// The answer as the app holds it: the stored one, then whatever was sent last.
let stored = null;
let noAttempts = 0;
let lastNo = -Infinity;

function $(selector) {
  return document.querySelector(selector);
}

function make(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  // Always as text: names and notes come from people, never trust them as HTML.
  if (text) el.textContent = text;
  return el;
}

function fillText(selector, text, root = document) {
  for (const el of root.querySelectorAll(selector)) el.textContent = text;
}

// The question carries the recipient's name: with a long one the type shrinks
// until it takes the lines it is given (data-fit) and no more.
function fitNames() {
  for (const el of document.querySelectorAll("[data-fit]")) {
    if (el.getClientRects().length === 0) continue;
    el.style.fontSize = "";
    const lines = Number(el.dataset.fit);
    let size = parseFloat(getComputedStyle(el).fontSize);
    const tooTall = () => el.offsetHeight > lines * parseFloat(getComputedStyle(el).lineHeight) + 2;
    while (size > 20 && (tooTall() || el.scrollWidth > el.clientWidth)) {
      size -= 2;
      el.style.fontSize = `${size}px`;
    }
  }
}

function show(id) {
  for (const screen of document.querySelectorAll("[data-screen]")) {
    screen.hidden = screen.id !== id;
  }
  // For the styles: the song's player stays out of the opening.
  document.body.dataset.showing = id;
  $("main").hidden = false;
  fitNames();
  window.scrollTo(0, 0);
  // Focus the new heading, so keyboard and screen reader users follow along.
  document.querySelector(`#${id} [tabindex="-1"]`)?.focus({ preventScroll: true });
}

// --- Dates ---

function dayOf(slot) {
  const date = new Date(`${slot.date}T12:00:00`);
  const day = new Intl.DateTimeFormat(invite.locale, { weekday: "long", day: "numeric", month: "long" }).format(date);
  return day.charAt(0).toUpperCase() + day.slice(1);
}

function countdown(slot) {
  const [year, month, day] = slot.date.split("-").map(Number);
  const now = new Date();
  const days = Math.round(
    (Date.UTC(year, month - 1, day) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000,
  );
  if (days < 0) return "";
  if (days === 0) return "è oggi!";
  return days === 1 ? "manca 1 giorno" : `mancano ${days} giorni`;
}

// --- The gag ---

function dodging() {
  return invite.no_gag.enabled && noAttempts < invite.no_gag.limit;
}

// Draws the question as the dodges so far have left it.
function drawGag() {
  const dodges = invite.no_gag.enabled ? noAttempts : 0;
  const over = dodges > 0 && !dodging();
  document.documentElement.style.setProperty("--n", dodges);
  const labels = NO_LABELS[invite.recipient_gender] ?? NO_LABELS.neutral;
  $("#no").textContent = over ? GIVEN_UP.label : labels[Math.min(dodges, labels.length - 1)];
  $("#plea").textContent = dodges === 0 ? "" : over ? GIVEN_UP.plea : PLEAS[Math.min(dodges, PLEAS.length) - 1];
  const mood = dodges === 0 ? "hopeful" : dodges < 3 ? "worried" : "crying";
  $("#mood use").setAttribute("href", `#heart-${mood}`);
  $("#mood").setAttribute("aria-label", MOODS[mood]);
}

function onNo() {
  // A double tap is one tap: the second must not burn a line, nor answer.
  if (performance.now() - lastNo < 400) return;
  lastNo = performance.now();
  if (dodging()) {
    noAttempts += 1;
    usciamo.track("no_attempt");
    drawGag();
    return;
  }
  send(
    { answer: "no", slot_id: null, custom_slot: null, option_id: null, custom_option: null, note: null },
    $("#ask-error"),
  );
}

// --- The picker ---

function choice(name, value, className, mark) {
  const label = make("label", `choice ${className}`);
  const input = make("input");
  input.type = "radio";
  input.name = name;
  input.value = value;
  mark.setAttribute("aria-hidden", "true");
  const text = make("span", "text");
  label.append(input, mark, text);
  return label;
}

// The line for a proposal of one's own. Inside a card it is chosen by writing
// on it: a tap on the field does not reach the radio it sits over.
function proposalField(name, hint, card) {
  const field = make("input", "custom");
  field.type = "text";
  field.id = `${name}-custom`;
  field.maxLength = 200;
  field.placeholder = hint;
  field.setAttribute("aria-label", `La tua proposta: ${hint}`);
  if (card) {
    const radio = card.querySelector("input[type=radio]");
    field.addEventListener("focus", () => {
      radio.checked = true;
    });
    card.querySelector(".text").append(make("strong", "", "Propongo io"), field);
  }
  return field;
}

function buildSlots() {
  const box = $("#slots .stack");
  for (const slot of invite.slots) {
    const card = choice("slot", slot.id, "", make("span", "dot"));
    const detail = [slot.time, slot.label].filter(Boolean).join(" · ");
    card.querySelector(".text").append(make("strong", "", dayOf(slot)), make("span", "time", detail));
    box.append(card);
  }
  if (invite.allow_custom_slot) {
    if (invite.slots.length === 0) {
      // Nothing listed: the proposal is the whole question, and it is optional.
      box.append(proposalField("slot", "quando ti va? (se vuoi)"));
    } else {
      const card = choice("slot", "custom", "", make("span", "dot"));
      proposalField("slot", "quando ti va?", card);
      box.append(card);
    }
  }
  $("#slots").hidden = invite.slots.length === 0 && !invite.allow_custom_slot;
}

function buildOptions() {
  const box = $("#options .tiles");
  // Two tiles side by side hold a few words each: anything more goes one per row.
  const roomy = invite.options.some((option) => option.title.length > 30 || option.note || option.address);
  box.classList.toggle("rows", roomy);
  for (const option of invite.options) {
    const card = choice("option", option.id, "tile", make("span", `icon ${option.kind}`));
    const text = card.querySelector(".text");
    text.append(make("strong", "", option.title));
    for (const detail of [option.note, option.address]) {
      if (detail) text.append(make("small", "", detail));
    }
    box.append(card);
  }
  if (invite.allow_custom_option) {
    if (invite.options.length === 0) {
      box.classList.add("rows");
      box.append(proposalField("option", "cosa ti va? (se vuoi)"));
    } else {
      const card = choice("option", "custom", "tile wide", make("span", "icon own"));
      proposalField("option", "cosa ti va?", card);
      box.append(card);
    }
  }
  $("#options").hidden = invite.options.length === 0 && !invite.allow_custom_option;
}

function buildPicker() {
  buildSlots();
  buildOptions();
  const toPick = [invite.slots.length > 0 && "quando", invite.options.length > 0 && "cosa"].filter(Boolean).join(" e ");
  const open = !$("#slots").hidden || !$("#options").hidden;
  $("#pick-intro").textContent = toPick ? `Allora scegli tu ${toPick}.` : open ? "Hai un'idea? Scrivila qui." : "";
}

// Reads one question: a listed id, a proposal, or nothing. `asked` says
// whether an answer is due (there are choices to pick from).
function picked(name) {
  const field = $(`#${name}-custom`);
  const typed = field ? field.value.trim() || null : null;
  if (!document.querySelector(`input[name=${name}]`)) return { asked: false, id: null, custom: typed };
  const radio = document.querySelector(`input[name=${name}]:checked`);
  if (!radio) return { asked: true, id: null, custom: null };
  if (radio.value !== "custom") return { asked: true, id: radio.value, custom: null };
  return { asked: true, id: null, custom: typed, own: true };
}

// Puts a stored answer back in the picker, for "Cambia risposta".
function prefill(name, id, custom) {
  const field = $(`#${name}-custom`);
  const radio = document.querySelector(`input[name=${name}][value="${id || "custom"}"]`);
  if (id && radio) radio.checked = true;
  if (!id && custom && field) {
    field.value = custom;
    if (radio) radio.checked = true;
  }
}

function onSubmit(event) {
  event.preventDefault();
  const slot = picked("slot");
  const option = picked("option");
  // A yes picks one of the listed choices, or writes a proposal in their place.
  const lacks = (answer) => answer.asked && !answer.id && !answer.custom;
  if (lacks(slot) || lacks(option)) {
    const blank = (lacks(slot) && slot.own) || (lacks(option) && option.own);
    $("#pick-error").textContent = blank
      ? "Scrivi la tua proposta!"
      : lacks(slot) && lacks(option)
        ? "Mancano il quando e il cosa!"
        : lacks(slot)
          ? "Manca il quando!"
          : "Manca il cosa!";
    return;
  }
  send(
    {
      answer: "yes",
      slot_id: slot.id,
      custom_slot: slot.custom,
      option_id: option.id,
      custom_option: option.custom,
      note: $("#note").value.trim() || null,
    },
    $("#pick-error"),
  );
}

// --- Sending, and how it ends ---

async function send(payload, errorBox) {
  // One answer at a time: the buttons wait for the server.
  const buttons = document.querySelectorAll("main button");
  for (const button of buttons) button.disabled = true;
  errorBox.textContent = "";
  try {
    await usciamo.answer({ ...payload, no_attempts: noAttempts });
  } catch {
    errorBox.textContent = SEND_FAILED;
    return;
  } finally {
    for (const button of buttons) button.disabled = false;
  }
  // A yes with a proposal of the recipient's own waits for the sender to agree.
  const pending = payload.answer === "yes" && Boolean(payload.custom_slot || payload.custom_option);
  stored = { ...payload, pending };
  showEnding();
}

function showEnding() {
  if (stored.answer === "no") {
    show("declined");
    return;
  }
  const slot = invite.slots.find((one) => one.id === stored.slot_id);
  const option = invite.options.find((one) => one.id === stored.option_id);
  const when = slot ? [dayOf(slot), slot.time, slot.label].filter(Boolean).join(", ") : stored.custom_slot;
  const what = option ? option.title : stored.custom_option;
  // Saying "it's a date" would be untrue while the proposal waits.
  const screen = $(stored.pending ? "#proposed" : "#done");
  fillText("[data-when]", when || "", screen);
  fillText("[data-what]", what || "", screen);
  screen.querySelector("[data-when-line]").hidden = !when;
  screen.querySelector("[data-what-line]").hidden = !what;
  screen.querySelector("[data-summary]").hidden = !when && !what;
  $("#countdown").textContent = slot ? countdown(slot) : "";
  show(screen.id);
}

function changeAnswer() {
  prefill("slot", stored.slot_id, stored.custom_slot);
  prefill("option", stored.option_id, stored.custom_option);
  $("#note").value = stored.note || "";
  show("pick");
}

async function main() {
  try {
    invite = await usciamo.ready();
  } catch {
    // No invite behind this address, or no connection: say so, not an empty page.
    show("unavailable");
    return;
  }
  fillText("[data-recipient]", invite.recipient);
  fillText("[data-sender]", invite.sender);
  $("#message").textContent = invite.message || DEFAULT_MESSAGE;
  buildPicker();

  $("#open").addEventListener("click", () => show("ask"));
  $("#yes").addEventListener("click", () => show("pick"));
  $("#no").addEventListener("click", onNo);
  $("#pick-form").addEventListener("submit", onSubmit);
  $("#back-to-ask").addEventListener("click", () => show("ask"));
  $("#rethink").addEventListener("click", () => show("ask"));
  for (const button of document.querySelectorAll("[data-change]")) {
    button.addEventListener("click", changeAnswer);
  }
  // The question was measured with the fallback font if ours was late.
  document.fonts.ready.then(fitNames);
  window.addEventListener("resize", fitNames);

  // Someone coming back finds the answer they gave, and can change it. The
  // dodges already spent stay spent.
  stored = invite.previous_answer;
  noAttempts = stored ? stored.no_attempts : 0;
  drawGag();
  if (stored) showEnding();
  else show("opening");
}

main();
