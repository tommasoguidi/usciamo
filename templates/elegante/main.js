// Elegante: a formal invitation in its envelope, answered like an RSVP: with
// pleasure, maybe, regretfully no. No gag: the no works at once. The rules
// every template follows are in templates/README.md.

const SEND_FAILED = "L'invio non è riuscito. Riprova tra un momento.";

let invite;
// The answer as the app holds it: the stored one, then whatever was sent last.
let stored = null;
// How the picker calls its two questions, for the lines that ask for them.
const asks = { slot: "il giorno", option: "il luogo" };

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

// A name in script is shrunk until it takes the lines it is given (data-fit)
// and no more: forty characters must still read as a name.
function fitNames() {
  for (const el of document.querySelectorAll("[data-fit]")) {
    if (el.getClientRects().length === 0) continue;
    el.style.fontSize = "";
    const lines = Number(el.dataset.fit);
    let size = parseFloat(getComputedStyle(el).fontSize);
    const tooTall = () => el.offsetHeight > lines * parseFloat(getComputedStyle(el).lineHeight) + 2;
    while (size > 26 && (tooTall() || el.scrollWidth > el.clientWidth)) {
      size -= 2;
      el.style.fontSize = `${size}px`;
    }
  }
}

function show(id) {
  for (const screen of document.querySelectorAll("[data-screen]")) {
    screen.hidden = screen.id !== id;
  }
  $("main").hidden = false;
  fitNames();
  window.scrollTo(0, 0);
  // Focus the new heading, so keyboard and screen reader users follow along.
  document.querySelector(`#${id} [tabindex="-1"]`)?.focus({ preventScroll: true });
}

// --- Dates ---

// "Venerdì 4 dicembre, ore 20:30, cena", with whichever parts the slot has.
function slotText(slot) {
  const date = new Date(`${slot.date}T12:00:00`);
  const day = new Intl.DateTimeFormat(invite.locale, { weekday: "long", day: "numeric", month: "long" }).format(date);
  const parts = [day.charAt(0).toUpperCase() + day.slice(1), slot.time && `ore ${slot.time}`, slot.label];
  return parts.filter(Boolean).join(", ");
}

function countdown(slot) {
  const [year, month, day] = slot.date.split("-").map(Number);
  const now = new Date();
  const days = Math.round(
    (Date.UTC(year, month - 1, day) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000,
  );
  if (days < 0) return "";
  if (days === 0) return "È oggi";
  return days === 1 ? "Manca 1 giorno" : `Mancano ${days} giorni`;
}

// --- The card ---

function row(name, value, title, details) {
  const label = make("label", "row");
  const input = make("input");
  input.type = "radio";
  input.name = name;
  input.value = value;
  const ring = make("span", "ring");
  ring.setAttribute("aria-hidden", "true");
  const text = make("span", "text", title);
  for (const detail of details) {
    if (detail) text.append(make("small", "", detail));
  }
  label.append(input, ring, text);
  return label;
}

// One question (the day, the place): the listed choices, and a line for a
// proposal when the invite allows one. With nothing listed the proposal is
// the whole question, and it is optional.
function buildQuestion(name, fieldset, rows, allowCustom, ownTitle, hint) {
  const box = fieldset.querySelector(".rows");
  box.append(...rows);
  if (allowCustom) {
    const field = make("input", "custom");
    field.type = "text";
    field.id = `${name}-custom`;
    field.maxLength = 200;
    field.placeholder = rows.length ? hint : `${hint} (facoltativo)`;
    field.setAttribute("aria-label", `La tua proposta: ${hint}`);
    if (rows.length === 0) {
      box.append(field);
    } else {
      const own = row(name, "custom", ownTitle, []);
      own.querySelector(".text").append(field);
      // Its line opens when the row is chosen (style.css): go straight to it.
      own.querySelector("input[type=radio]").addEventListener("change", () => field.focus());
      box.append(own);
    }
  }
  fieldset.hidden = rows.length === 0 && !allowCustom;
}

function buildCard() {
  buildQuestion(
    "slot",
    $("#slots"),
    invite.slots.map((slot) => row("slot", slot.id, slotText(slot), [])),
    invite.allow_custom_slot,
    "Un'altra data",
    "Quando ti andrebbe?",
  );
  // "Il luogo" only when every choice is a place: an option can be something to do.
  const places = invite.options.length > 0 && invite.options.every((option) => option.kind === "place");
  asks.option = places ? "il luogo" : "il programma";
  $("#options-legend").textContent = places ? "Il luogo" : "Il programma";
  buildQuestion(
    "option",
    $("#options"),
    invite.options.map((option) => row("option", option.id, option.title, [option.note, option.address])),
    invite.allow_custom_option,
    "Un'altra idea",
    "Cosa ti andrebbe?",
  );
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

// Puts a stored answer back on the card, for "Modifica la risposta".
function prefill(name, id, custom) {
  const field = $(`#${name}-custom`);
  const radio = document.querySelector(`input[name=${name}][value="${id || "custom"}"]`);
  if (id && radio) radio.checked = true;
  if (!id && custom && field) {
    field.value = custom;
    if (radio) radio.checked = true;
  }
}

// "Con piacere".
function onAccept(event) {
  event.preventDefault();
  const slot = picked("slot");
  const option = picked("option");
  // A yes picks one of the listed choices, or writes a proposal in their place.
  const lacks = (answer) => answer.asked && !answer.id && !answer.custom;
  if (lacks(slot) || lacks(option)) {
    const blank = (lacks(slot) && slot.own) || (lacks(option) && option.own);
    const missing = [lacks(slot) && asks.slot, lacks(option) && asks.option].filter(Boolean).join(" e ");
    $("#card-error").textContent = blank ? "Scrivi la tua proposta, per favore." : `Scegli ${missing}, per favore.`;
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
    $("#card-error"),
  );
}

// "Forse, scrivimi" leads to a page for a few lines, which is where it is sent.
function onMaybe() {
  const note = $("#unsure-note");
  if (!note.value) note.value = $("#note").value;
  show("unsure");
}

function onMaybeSent(event) {
  event.preventDefault();
  send(
    {
      answer: "maybe",
      slot_id: null,
      custom_slot: null,
      option_id: null,
      custom_option: null,
      note: $("#unsure-note").value.trim() || null,
    },
    $("#unsure-error"),
  );
}

// "Purtroppo no": said at once, and it can be changed afterwards.
function onDecline() {
  send(
    { answer: "no", slot_id: null, custom_slot: null, option_id: null, custom_option: null, note: null },
    $("#card-error"),
  );
}

// --- Sending, and how it ends ---

async function send(payload, errorBox) {
  // One answer at a time: the buttons wait for the server.
  const buttons = document.querySelectorAll("main button");
  for (const button of buttons) button.disabled = true;
  errorBox.textContent = "";
  try {
    await usciamo.answer({ ...payload, no_attempts: 0 });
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
  if (stored.answer === "maybe") {
    fillText("[data-note]", stored.note ? `“${stored.note}”` : "");
    show("noted");
    return;
  }
  const slot = invite.slots.find((one) => one.id === stored.slot_id);
  const option = invite.options.find((one) => one.id === stored.option_id);
  // Saying "see you then" would be untrue while the proposal waits.
  const screen = $(stored.pending ? "#proposed" : "#done");
  fillText("[data-when]", (slot ? slotText(slot) : stored.custom_slot) || "", screen);
  fillText("[data-what]", (option ? option.title : stored.custom_option) || "", screen);
  $("#countdown").textContent = slot ? countdown(slot) : "";
  show(screen.id);
}

function changeAnswer() {
  prefill("slot", stored.slot_id, stored.custom_slot);
  prefill("option", stored.option_id, stored.custom_option);
  if (stored.answer === "maybe") $("#unsure-note").value = stored.note || "";
  else $("#note").value = stored.note || "";
  show("card");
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
  // The creator's own words are signed; the card's own line already names them.
  $("#message").textContent = invite.message || `${invite.sender} sarebbe felice di passare del tempo con te.`;
  $("#signed").hidden = !invite.message;
  buildCard();

  $("#open").addEventListener("click", () => show("card"));
  $("#rsvp").addEventListener("submit", onAccept);
  $("#maybe").addEventListener("click", onMaybe);
  $("#decline").addEventListener("click", onDecline);
  $("#unsure-form").addEventListener("submit", onMaybeSent);
  $("#back-to-card").addEventListener("click", () => show("card"));
  for (const button of document.querySelectorAll("[data-change]")) {
    button.addEventListener("click", changeAnswer);
  }
  // The names were measured with the fallback font if ours was late.
  document.fonts.ready.then(fitNames);
  window.addEventListener("resize", fitNames);

  // Someone coming back finds the answer they gave, and can change it.
  stored = invite.previous_answer;
  if (stored) showEnding();
  else show("envelope");
}

main();
