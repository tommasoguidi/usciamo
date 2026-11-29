// The starter: the smallest complete flow (question, pick, answer). Copy it with
// `usciamo-admin templates new <slug>` and make it yours. The rules every
// template follows are in templates/README.md.

// One line of this copy follows the recipient's gender, so the manifest sets
// gendered_copy and the line also has a neutral form for when none is given.
const SURE = { f: "Sicura?", m: "Sicuro?" };

function noLabels() {
  return ["No", SURE[invite.recipient_gender] ?? "Davvero?", "Pensaci bene", "Ultima occasione"];
}

let invite;
let noAttempts = 0;

function $(selector) {
  return document.querySelector(selector);
}

function show(id) {
  for (const screen of document.querySelectorAll("[data-screen]")) {
    screen.hidden = screen.id !== id;
  }
  $("main").hidden = false;
  // Focus the new heading, so keyboard and screen reader users follow along.
  document.querySelector(`#${id} [tabindex="-1"]`)?.focus();
}

function fillText(selector, text) {
  // Always textContent: names and notes come from people, never trust them as HTML.
  for (const el of document.querySelectorAll(selector)) el.textContent = text;
}

function slotText(slot) {
  const date = new Date(`${slot.date}T12:00:00`);
  const day = new Intl.DateTimeFormat(invite.locale, {
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(date);
  return [day, slot.time, slot.label].filter(Boolean).join(", ");
}

function choice(name, value, title, detail) {
  const label = document.createElement("label");
  label.className = "choice";
  const input = document.createElement("input");
  input.type = "radio";
  input.name = name;
  input.value = value;
  const text = document.createElement("span");
  text.textContent = title;
  if (detail) {
    const small = document.createElement("small");
    small.textContent = detail;
    text.append(small);
  }
  label.append(input, text);
  return label;
}

function customChoice(name, placeholder) {
  const wrap = choice(name, "custom", "Propongo io");
  const input = document.createElement("input");
  input.type = "text";
  input.className = "custom";
  input.id = `${name}-custom`;
  input.maxLength = 200;
  input.placeholder = placeholder;
  input.setAttribute("aria-label", placeholder);
  // Writing a proposal is choosing it: a tap on the field does not reach the
  // radio it sits next to.
  const radio = wrap.querySelector("input[type=radio]");
  input.addEventListener("focus", () => {
    radio.checked = true;
  });
  wrap.querySelector("span").append(input);
  return wrap;
}

function buildPicker() {
  const slots = $("#slots");
  for (const slot of invite.slots) slots.append(choice("slot", slot.id, slotText(slot)));
  if (invite.allow_custom_slot) slots.append(customChoice("slot", "quando ti va?"));
  slots.hidden = slots.querySelectorAll("input[type=radio]").length === 0;

  const options = $("#options");
  for (const option of invite.options) {
    options.append(choice("option", option.id, option.title, option.note || option.address));
  }
  if (invite.allow_custom_option) options.append(customChoice("option", "cosa ti va?"));
  options.hidden = options.querySelectorAll("input[type=radio]").length === 0;
}

// Reads one radio group: a listed id, a custom text, or nothing picked.
function picked(name) {
  const radio = document.querySelector(`input[name=${name}]:checked`);
  if (!radio) return { id: null, custom: null };
  if (radio.value !== "custom") return { id: radio.value, custom: null };
  const custom = $(`#${name}-custom`).value.trim();
  return { id: null, custom: custom || null };
}

// The screen an answer ends on. A yes with a proposal of the recipient's own
// waits for the sender to agree: saying "it's a date" would be untrue.
function endingOf(answer, pending) {
  if (answer === "no") return "declined";
  return pending ? "proposed" : "done";
}

async function send(payload) {
  // One answer at a time: the buttons wait for the server.
  const buttons = document.querySelectorAll("button");
  for (const button of buttons) button.disabled = true;
  try {
    await usciamo.answer({ ...payload, no_attempts: noAttempts });
    show(endingOf(payload.answer, Boolean(payload.custom_slot || payload.custom_option)));
  } catch {
    const message = "Non è partita, riprova tra un attimo.";
    $("#pick-error").textContent = message;
    $("#ask-error").textContent = message;
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

function onNo() {
  const gag = invite.no_gag;
  // The gag always ends: after `limit` dodges the No works (a template rule).
  if (gag.enabled && noAttempts < gag.limit) {
    noAttempts += 1;
    usciamo.track("no_attempt");
    document.documentElement.style.setProperty("--n", noAttempts);
    const labels = noLabels();
    $("#no").textContent =
      noAttempts >= gag.limit ? "No, davvero" : labels[Math.min(noAttempts, labels.length - 1)];
    return;
  }
  send({ answer: "no", slot_id: null, custom_slot: null, option_id: null, custom_option: null, note: null });
}

function onSubmit(event) {
  event.preventDefault();
  const slot = picked("slot");
  const option = picked("option");
  // A yes takes one of the listed choices, or a proposal. When the invite
  // lists none, proposing is welcome but not required.
  const needSlot = invite.slots.length > 0 && !slot.id && !slot.custom;
  const needOption = invite.options.length > 0 && !option.id && !option.custom;
  if (needSlot || needOption) {
    $("#pick-error").textContent = "Scegli un quando e un cosa.";
    return;
  }
  $("#pick-error").textContent = "";
  send({
    answer: "yes",
    slot_id: slot.id,
    custom_slot: slot.custom,
    option_id: option.id,
    custom_option: option.custom,
    note: $("#note").value.trim() || null,
  });
}

async function main() {
  try {
    invite = await usciamo.ready();
  } catch {
    // No invite behind this address, or no connection: say so, not an empty card.
    show("unavailable");
    return;
  }
  fillText("[data-recipient]", invite.recipient);
  fillText("[data-sender]", invite.sender);
  $("#message").textContent = invite.message || "";
  buildPicker();
  $("#yes").addEventListener("click", () => show("pick"));
  $("#no").addEventListener("click", onNo);
  $("#pick-form").addEventListener("submit", onSubmit);
  for (const button of document.querySelectorAll("[data-change]")) {
    button.addEventListener("click", () => show("ask"));
  }
  // Someone coming back finds the answer they gave, and can change it.
  const previous = invite.previous_answer;
  show(previous ? endingOf(previous.answer, previous.pending) : "ask");
}

main();
