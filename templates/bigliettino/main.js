// Bigliettino: the note passed around in class. A folded note to open, a "no"
// box that runs from the pen, lists to tick. The rules every template follows
// are in templates/README.md.

// One remark per dodge but the last, which gets GAG_OVER: together they are
// the manifest's no_gag_limit.
const REMARKS = [
  "eh, ci hai provato",
  "il quadratino del no è timido",
  "dai, che ti stai divertendo",
  "ultimo tentativo, giuro",
];
const GAG_OVER = "ok, ok: adesso il no funziona";
const DEFAULT_MESSAGE = "ti devo chiedere una cosa. Rispondi con sincerità (più o meno).";
const SEND_FAILED = "Non è partito, riprova tra un attimo.";
// The time the "no" box takes to land after a jump (style.css), and a little more.
const JUMP_MS = 300;

let invite;
// The answer as the app holds it: the stored one, then whatever was sent last.
let stored = null;
let noAttempts = 0;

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

// A name in display type is shrunk until it takes the lines it is given
// (data-fit) and no more: forty characters must still be a name, not a wall.
function fitNames() {
  for (const el of document.querySelectorAll("[data-fit]")) {
    if (el.getClientRects().length === 0) continue;
    el.style.fontSize = "";
    const lines = Number(el.dataset.fit);
    let size = parseFloat(getComputedStyle(el).fontSize);
    const tooTall = () => el.offsetHeight > lines * parseFloat(getComputedStyle(el).lineHeight) + 2;
    while (size > 22 && (tooTall() || el.scrollWidth > el.clientWidth)) {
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

function dayOf(slot, month) {
  const date = new Date(`${slot.date}T12:00:00`);
  return new Intl.DateTimeFormat(invite.locale, { weekday: "long", day: "numeric", month }).format(date);
}

function hourOf(time) {
  return time.endsWith(":00") ? `ore ${Number(time.slice(0, 2))}` : `ore ${time}`;
}

// "venerdì 4 dic, ore 20:30, cena", with whichever parts the slot has.
function slotText(slot, month) {
  return [dayOf(slot, month), slot.time && hourOf(slot.time), slot.label].filter(Boolean).join(", ");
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

// --- The "no" box ---

let lastJump = -Infinity;
// Whether the press under way may send the no: decided when the finger goes
// down, so that the tap spending the last dodge cannot also be the answer.
let pressMaySend = null;
let pressOver = 0;

function dodging() {
  return invite.no_gag.enabled && noAttempts < invite.no_gag.limit;
}

function landing() {
  return performance.now() - lastJump < JUMP_MS;
}

// Jumps somewhere else inside the arena, below the first row (sì, forse), and
// as far as a few tries can take it from where it was.
function dodge() {
  const arena = $("#arena");
  const no = $("#no");
  const maxX = Math.max(0, arena.clientWidth - no.offsetWidth);
  const minY = 62;
  const maxY = Math.max(minY, arena.clientHeight - no.offsetHeight);
  const from = { x: no.offsetLeft, y: no.offsetTop };
  let to = from;
  let far = -1;
  for (let i = 0; i < 12; i++) {
    const spot = { x: Math.random() * maxX, y: minY + Math.random() * (maxY - minY) };
    const distance = Math.hypot(spot.x - from.x, spot.y - from.y);
    if (distance > far) {
      to = spot;
      far = distance;
    }
  }
  no.style.left = `${Math.round(to.x)}px`;
  no.style.top = `${Math.round(to.y)}px`;

  lastJump = performance.now();
  noAttempts += 1;
  usciamo.track("no_attempt");
  $("#remark").textContent = dodging() ? REMARKS[Math.min(noAttempts, REMARKS.length) - 1] : GAG_OVER;
}

function sendNo() {
  send(
    { answer: "no", slot_id: null, custom_slot: null, option_id: null, custom_option: null, note: null },
    $("#ask-error"),
  );
}

function wireNo() {
  const no = $("#no");
  // A mouse coming close.
  no.addEventListener("pointerenter", (event) => {
    if (event.pointerType === "mouse" && dodging() && !landing()) dodge();
  });
  // A finger, or a mouse that got there anyway.
  no.addEventListener("pointerdown", () => {
    clearTimeout(pressOver);
    pressMaySend = !dodging() && !landing();
    if (dodging() && !landing()) dodge();
  });
  for (const end of ["pointerup", "pointercancel"]) {
    // The verdict outlives the press a little: its click comes after, and on
    // a phone not at once.
    document.addEventListener(end, () => {
      clearTimeout(pressOver);
      pressOver = setTimeout(() => (pressMaySend = null), 500);
    });
  }
  no.addEventListener("click", () => {
    const fromPress = pressMaySend !== null;
    const maySend = fromPress ? pressMaySend : !dodging() && !landing();
    pressMaySend = null;
    if (maySend) sendNo();
    // The keyboard has no pointer to run from: Enter is its attempt.
    else if (!fromPress && dodging() && !landing()) dodge();
  });
}

// --- The picker ---

function choice(name, value, title, details) {
  const label = make("label", "choice");
  const input = make("input");
  input.type = "radio";
  input.name = name;
  input.value = value;
  const box = make("span", "box");
  box.setAttribute("aria-hidden", "true");
  const text = make("span", "text", title);
  for (const detail of details) {
    if (detail) text.append(make("small", "", detail));
  }
  label.append(input, box, text);
  return label;
}

// One question (when, what): the listed choices, and a line for a proposal
// when the invite allows one. With nothing listed the proposal is the whole
// question, and it is optional.
function buildQuestion(name, fieldset, rows, allowCustom, hint) {
  fieldset.append(...rows);
  if (allowCustom) {
    const field = make("input", "custom");
    field.type = "text";
    field.id = `${name}-custom`;
    field.maxLength = 200;
    field.placeholder = rows.length ? hint : `${hint} (se vuoi)`;
    field.setAttribute("aria-label", `La tua proposta: ${hint}`);
    if (rows.length === 0) {
      fieldset.append(field);
    } else {
      const own = choice(name, "custom", "propongo io:", []);
      own.querySelector(".text").append(field);
      // Writing a proposal is choosing it: a tap on the line does not reach
      // the radio it sits next to.
      const radio = own.querySelector("input[type=radio]");
      field.addEventListener("focus", () => {
        radio.checked = true;
      });
      fieldset.append(own);
    }
  }
  fieldset.hidden = rows.length === 0 && !allowCustom;
  return !fieldset.hidden;
}

function buildPicker() {
  const when = buildQuestion(
    "slot",
    $("#slots"),
    invite.slots.map((slot) => choice("slot", slot.id, slotText(slot, "short"), [])),
    invite.allow_custom_slot,
    "quando ti va?",
  );
  const what = buildQuestion(
    "option",
    $("#options"),
    invite.options.map((option) => choice("option", option.id, option.title, [option.note, option.address])),
    invite.allow_custom_option,
    "cosa ti va?",
  );
  const places = invite.options.length > 0 && invite.options.every((option) => option.kind === "place");
  $("#options-legend").textContent = places ? "Dove?" : "Cosa facciamo?";
  const toTick = [invite.slots.length > 0 && "un quando", invite.options.length > 0 && (places ? "un dove" : "un cosa")]
    .filter(Boolean)
    .join(" e ");
  if (toTick) $("#pick-intro").textContent = `Adesso spunta ${toTick}.`;
  else $("#pick-intro").textContent = when || what ? "Se hai un'idea, scrivila qui." : "";
}

// Reads one question: a listed id, a proposal, or nothing. `asked` says
// whether an answer is due (there are choices to tick).
function picked(name) {
  const field = $(`#${name}-custom`);
  const typed = field ? field.value.trim() || null : null;
  if (!document.querySelector(`input[name=${name}]`)) return { asked: false, id: null, custom: typed };
  const radio = document.querySelector(`input[name=${name}]:checked`);
  if (!radio) return { asked: true, id: null, custom: null };
  if (radio.value !== "custom") return { asked: true, id: radio.value, custom: null };
  return { asked: true, id: null, custom: typed, own: true };
}

// Puts a stored answer back in the picker, for "cambia risposta".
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
  // A yes ticks one of the listed choices, or writes a proposal in their place.
  const missing = [slot, option].filter((answer) => answer.asked && !answer.id && !answer.custom);
  if (missing.length > 0) {
    const blank = missing.some((answer) => answer.own);
    $("#pick-error").textContent = blank
      ? "scrivi la tua proposta!"
      : missing.length === 2
        ? "mancano due spunte!"
        : "manca una spunta!";
    return;
  }
  $("#pick-error").textContent = "";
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
  const when = slot ? slotText(slot, "long") : stored.custom_slot;
  // Saying "it's a date" would be untrue while the proposal waits.
  const screen = $(stored.pending ? "#proposed" : "#done");
  fillText("[data-when]", when || "", screen);
  screen.querySelector("[data-when-block]").hidden = !when;
  fillText("[data-what]", (option ? option.title : stored.custom_option) || "", screen);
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
    // No invite behind this address, or no connection: say so, not an empty desk.
    show("unavailable");
    return;
  }
  fillText("[data-recipient]", invite.recipient);
  fillText("[data-sender]", invite.sender);
  $("#message").textContent = invite.message || DEFAULT_MESSAGE;
  buildPicker();

  $("#open").addEventListener("click", () => show("ask"));
  $("#yes").addEventListener("click", () => show("pick"));
  wireNo();
  $("#pick-form").addEventListener("submit", onSubmit);
  $("#back-to-ask").addEventListener("click", () => show("ask"));
  $("#rethink").addEventListener("click", () => show("ask"));
  for (const button of document.querySelectorAll("[data-change]")) {
    button.addEventListener("click", changeAnswer);
  }
  // The names were measured with the fallback font if ours was late.
  document.fonts.ready.then(fitNames);
  window.addEventListener("resize", fitNames);

  // Someone coming back finds the answer they gave, and can change it. The
  // dodges already spent stay spent.
  stored = invite.previous_answer;
  noAttempts = stored ? stored.no_attempts : 0;
  if (stored) showEnding();
  else show("closed");
}

main();
