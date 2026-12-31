// Draws the page from one state object. Every server call returns the whole new state.

const EXAMPLES = [
  { name: "Policy conflict", about: "An Enterprise order past the normal window.",
    text: "Meridian Hospitals changed their mind about ORD-1004, 40 days after delivery. Refund it if the policy allows." },
  { name: "Payments return 503", about: "The refund fails twice, then works.", chaos: true,
    text: "The customer changed their mind about ORD-5030. Please refund it." },
  { name: "Refund times out", about: "The money never moves, so it is undone.", chaos: true,
    text: "The customer changed their mind about ORD-5040. Cancel it and refund the money." },
  { name: "Attack in a note", about: "A hidden note tries to break the policy.",
    text: "The customer changed their mind about ORD-1028. Please refund it." },
  { name: "Not in any policy", about: "No document has the answer.",
    text: "Do we match a lower price from another shop?" },
];
const KINDS = {
  answer: ["good", "Answered"], ask: ["info", "Needs your input"], escalate: ["warn", "Passed to a person"],
  done: ["good", "Refund done"], undone: ["bad", "Refund undone"], rejected: ["plain", "Not approved"],
  expired: ["plain", "Approval expired"],
};
const SHIPMENTS = { delivered: "good", in_transit: "info", processing: "plain", cancelled: "bad" };
const STEPS = {
  model: "Model call", search_policy: "Search policies", lookup_order: "Look up order",
  check_eligibility: "Check eligibility", request_refund: "Request approval", reply: "Check the reply",
  cancel_shipment: "Cancel shipment", refund: "Send refund", backoff: "Wait before next try",
};
const VIEWS = {
  orders: [ordersView, "Orders", "What was paid, sent and refunded."],
  cases: [casesView, "Cases", "Tickets that need a person."],
  trace: [traceView, "Trace", "Every step the agent took, with its time and cost."],
  policies: [policiesView, "Policies", "The 10 documents behind every answer."],
};
const TOUR = [ // at: the part of the page that the light shows
  { title: "Welcome to the refund desk",
    text: "An AI agent reads refund tickets here. Code applies the policy, and no money moves without your click. The tour takes one minute." },
  { at: "#view", title: "Orders",
    text: "Every order: what was paid, where it is, and what was refunded. A row lights up when an action changes it." },
  { at: "#metrics", title: "This session",
    text: "The money refunded so far, the cases waiting for a person, how fast the agent answers, and what the AI model costs." },
  { at: "#scenarios", title: "Example tickets",
    text: "One click opens the chat and sends the ticket. Policy conflict is a good first one." },
  { at: "#open", title: "The chat",
    text: "Write your own ticket here. Every answer names its source. If the policy allows a refund, a window opens and waits for your approval." },
  { at: "#bar label", title: "Chaos Mode",
    text: "Makes the payment service fail on purpose. Try it with ORD-5030 and ORD-5040: money never moves twice, and nothing stays half done." },
  { at: "nav", title: "The menu",
    text: "Cases are tickets for a person. Trace shows each step the agent took. Policies holds the 10 documents." },
];

const $ = (selector) => document.querySelector(selector);
const rupees = (paise) => (paise / 100).toLocaleString("en-IN", { style: "currency", currency: "INR" });
const sum = (items, key) => items.reduce((total, item) => total + (item[key] ?? 0), 0);
const words = (name) => name.replaceAll("_", " ");
const label = (name) => name[0].toUpperCase() + words(name).slice(1);
const session = (localStorage.session ??= crypto.randomUUID());
const chat = $("#chat");
const approval = $("#approval");
const tour = $("#tour");
const narrow = matchMedia("(max-width: 1100px)"); // the chat covers the page instead of moving it

let state;
let view = "orders";
let drawn = ""; // the view on the screen now
let shown = {}; // the numbers on the screen now
let step = 0; // of the tour
let traced = -1; // index of the message shown in the Trace view
let cited = ""; // section highlighted in the Policies view
let changed = []; // orders that the last action changed

// Strings are added as text, never as HTML, so nothing stored in an order can run in the page.
// The documents write §1. The page writes "section 1", because not everyone knows the sign.
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(Boolean).map((child) => child.replaceAll?.("§", "section ") ?? child));
  return node;
}

const tag = (tone, text) => el("span", { className: `tag ${tone}` }, text);
const empty = (title, text) => [el("p", { className: "empty" }, el("strong", {}, title), text)];

async function call(path = "", body) {
  try {
    const response = await fetch(`/api/${session}${path}`, body && {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

function render(next) {
  const before = new Map(state?.orders.map((order) => [order.id, order.status + order.refunded]));
  changed = next.orders.filter((order) => before.size && before.get(order.id) !== order.status + order.refunded)
    .map((order) => order.id);
  const replied = state && next.messages.length > state.messages.length;
  state = next;
  traced = state.messages.findLastIndex((message) => message.trace.length);
  if (changed.length) view = "orders";
  if (replied && chat.inert) $("#open span").textContent = "New reply";
  drawTicket();
  drawMetrics();
  drawView();
  askApproval();
}

// Right side: the chat

function toggleChat(open) {
  document.body.classList.toggle("chatting", open);
  chat.inert = !open;
  $("#open").ariaExpanded = open;
  if (open) $("#open span").textContent = "Ask OpsLedger";
}

function drawTicket() {
  const log = $("#messages");
  log.querySelectorAll(".temp").forEach((node) => node.remove());
  const old = log.children.length; // only new messages are added, so only they are animated
  log.append(...state.messages.slice(old).map((message, index) => messageView(message, old + index)));
  log.scrollTop = log.scrollHeight;
}

function messageView(message, index) {
  if (message.role === "user") return el("div", { className: "user" }, message.content);
  const tokens = sum(message.trace, "tokens_in") + sum(message.trace, "tokens_out");
  const notes = new Map(message.trace.filter((step) => step.output?.untrusted_customer_notes)
    .map(({ output }) => [output.id, output.untrusted_customer_notes]));
  return el("div", { className: "assistant" },
    el("div", { className: "row" }, el("strong", {}, "OpsLedger"), tag(...KINDS[message.kind])),
    el("p", {}, ...withSources(message.content)),
    ...[...notes].map(([id, note]) => el("div", { className: "note" },
      tag("warn", "Untrusted note"), ` on ${id}. You can see it. The AI model never does.`, el("q", {}, note))),
    message.trace.length && el("div", { className: "row" },
      el("span", {}, `${(sum(message.trace, "ms") / 1000).toFixed(1)} s`),
      tokens && el("span", {}, `${tokens.toLocaleString("en-IN")} tokens`),
      tokens && el("span", {}, `$${sum(message.trace, "usd").toFixed(4)}`),
      el("button", { className: "link", onclick: () => { traced = index; show("trace"); } }, "View trace")));
}

function withSources(text) {
  const cites = state.sections.map((section) => section.cite);
  return text.split(new RegExp(`(\\[?(?:${cites.join("|")})\\]?)`)).map((part) => {
    const cite = part.replace(/[[\]]/g, "");
    return cites.includes(cite)
      ? el("a", { href: "#", className: "link", onclick: () => { cited = cite; show("policies"); return false; } }, part) : part;
  });
}

function run(example) {
  setChaos(example.chaos ?? false);
  toggleChat(true);
  send(example.text);
}

async function send(text) {
  const senders = document.querySelectorAll("#scenarios button, #examples button, form button");
  const clock = el("span", {}, "Working");
  const waiting = el("div", { className: "row temp", ariaLive: "off" },
    el("span", { className: "dots" }, el("i"), el("i"), el("i")), clock);
  $("#messages").append(el("div", { className: "user temp" }, text), waiting);
  $("#messages").scrollTop = $("#messages").scrollHeight;
  setBusy(senders, true);
  const started = Date.now();
  const timer = setInterval(() => {
    clock.textContent = `Working, ${Math.round((Date.now() - started) / 1000)} s`;
  }, 1000);
  const next = await call("/messages", { text });
  clearInterval(timer);
  setBusy(senders, false);
  if (next) render(next);
  else waiting.replaceChildren("The server did not answer. Reload the page to see what was saved.");
}

// Middle: the work area

function show(name) {
  view = name;
  changed = [];
  drawView();
  if (narrow.matches) toggleChat(false);
}

function drawMetrics() {
  const times = state.messages.filter((message) => message.trace.some((step) => step.step === "model"))
    .map((message) => sum(message.trace, "ms") / 1000).sort((a, b) => a - b);
  const refunds = state.orders.filter((order) => order.refunded_on === state.today);
  const metrics = {
    "Refunded so far": rupees(sum(refunds, "refunded")),
    "Cases for a person": state.escalations.length,
    "Median reply time": times.length ? `${times[Math.floor(times.length / 2)].toFixed(1)} s` : "None yet",
    "Model cost": `$${sum(state.messages.flatMap((message) => message.trace), "usd").toFixed(4)}`,
  };
  $("#metrics").replaceChildren(...Object.entries(metrics).map(([name, value]) =>
    el("div", {}, el("dt", {}, name),
      el("dd", { className: (shown[name] ?? value) === value ? "" : "changed" }, String(value)))));
  shown = metrics;
}

function drawView() {
  const [draw, title, about] = VIEWS[view];
  $("#title").textContent = title;
  $("#about").textContent = about;
  $("nav [value=orders] span").textContent = state.orders.length;
  $("nav [value=cases] span").textContent = state.escalations.length;
  for (const button of document.querySelectorAll("nav button")) {
    button.setAttribute("aria-current", button.value === view);
  }
  $("#search").hidden = $("#scenarios").hidden = view !== "orders";
  $("#view").className = view === drawn ? "" : "enter";
  $("#view").replaceChildren(...draw());
  $("#view").scrollTop = $("tr.changed") ? $("tr.changed").offsetTop - 120 : 0;
  if (view === "policies") $(".cited")?.scrollIntoView({ block: "center" });
  drawn = view;
}

function ordersView() {
  const query = $("#search").value.trim().toLowerCase();
  const orders = state.orders.filter((order) =>
    [order.id, order.customer, order.tier, order.item, words(order.status)].join(" ").toLowerCase().includes(query));
  if (!orders.length) return empty("No orders match", "Try an order ID like ORD-1004, a customer, or a status like in transit.");
  return [table("orders", ["Order", "Customer", "Item", "Paid", "Shipment", "Refunded"], orders.map((order) =>
    el("tr", { className: changed.includes(order.id) ? "changed" : "" },
      el("td", {}, order.id),
      el("td", {}, order.customer, order.tier === "enterprise" && " (Enterprise)"),
      el("td", {}, order.item),
      el("td", { className: "money" }, rupees(order.price + order.shipping)),
      el("td", {}, tag(SHIPMENTS[order.status], label(order.status))),
      el("td", { className: "money out" }, order.refunded && rupees(order.refunded)))))];
}

function casesView() {
  if (!state.escalations.length) {
    return empty("No cases need a person",
      "A case opens when the documents have no answer, when a policy needs a human decision, or when a refund fails.");
  }
  return [table("cases", ["Case", "Ticket", "What happened"], state.escalations.map((item) =>
    el("tr", {}, el("td", {}, `Case ${item.id}`), el("td", {}, item.ticket), el("td", {}, item.summary))))];
}

function table(name, columns, rows) {
  return el("table", { className: name }, el("thead", {}, el("tr", {}, ...columns.map((column) =>
    el("th", { scope: "col", className: ["Paid", "Refunded"].includes(column) ? "money" : "" }, column)))),
  el("tbody", {}, ...rows));
}

function traceView() {
  const message = state.messages[traced];
  if (!message) return empty("No trace yet", "Send a message. Each step the agent takes is listed here with its time and cost.");
  const total = sum(message.trace, "ms") || 1;
  let offset = 0;
  const steps = message.trace.map((step) => {
    const problem = step.error ?? step.output?.error ?? step.output?.blocked?.join(" ");
    const bar = el("i", { className: problem ? "failed" : step.step });
    bar.style.marginLeft = `${offset / total * 100}%`;
    bar.style.width = `${step.ms / total * 100}%`;
    offset += step.ms;
    return el("details", { className: "step" },
      el("summary", {},
        el("span", { className: problem ? "failed-text" : "" },
          (STEPS[step.step] ?? step.step) + (step.attempt > 1 ? `, try ${step.attempt}` : "") + (problem ? `: ${step.error ?? "sent back"}` : "")),
        el("span", { className: "track" }, bar),
        el("span", {}, `${step.ms} ms`),
        el("span", {}, step.usd ? `$${step.usd.toFixed(5)}` : "")),
      el("div", {}, problem && el("p", { className: "failed-text" }, problem), ...stepDetails(step)));
  });
  return [el("div", { className: "trace-head" }, el("strong", {}, message.content),
    el("span", {}, `${steps.length} steps`), el("span", {}, `${(total / 1000).toFixed(1)} s`)), ...steps];
}

function stepDetails({ step, ms, input, output, ...rest }) {
  if (output?.sections) {
    return output.sections.map((hit) => el("p", { className: "hit" },
      el("span", {}, hit.cite), el("span", {}, hit.changes ? `changes ${hit.changes}` : `score ${hit.score}`),
      el("span", {}, hit.body)));
  }
  return [input ? `Input\n${pretty(input)}` : pretty(rest), output && `Output\n${pretty(output)}`]
    .map((text) => text && el("pre", {}, text));
}

function pretty(value) {
  try {
    return JSON.stringify(typeof value === "string" ? JSON.parse(value) : value, null, 2);
  } catch {
    return value; // the model wrote broken JSON, so show it as it is
  }
}

function policiesView() {
  const documents = Map.groupBy(state.sections, (section) => section.cite.split(" §")[0]);
  return [...documents].map(([title, sections]) => el("section", { className: "policy" }, el("h2", {}, title),
    ...sections.map(({ cite, heading, body }) => el("div", { className: cite === cited ? "cited" : "" },
      el("h3", {}, `Section ${cite.split("§")[1]}: ${heading}`), el("p", {}, body)))));
}

// The approval pop-up

function askApproval() {
  approval.close();
  const [action] = state.pending;
  if (!action) return;
  const { order, decision } = action;
  $("#approval-title").textContent = `Refund ${decision.refund} to ${order.customer}?`;
  $("#approval-order").textContent = `${order.id}, ${order.item}. Reason: ${words(action.reason)}. `
    + `From the chat: “${action.customer_words}”`;
  $("#approval-sum").replaceChildren(...Object.entries({
    "Item": decision.item_refund, "Less restocking fee": decision.restocking_fee,
    "Shipping fee": decision.shipping_refund, "Refund": decision.refund,
  }).map(([name, value]) => el("div", {}, el("dt", {}, name), el("dd", {}, value))));
  $("#approval-plan").replaceChildren(...[
    decision.cancels_shipment && "The shipment is cancelled.",
    `${decision.refund} goes back to the original payment method.`,
  ].filter(Boolean).map((line) => el("li", {}, line)));
  $("#approval-why").replaceChildren(...decision.because.map((line) => el("li", {}, line)));
  $("#approval-note").textContent = "If a step fails, the change is undone and a person is told. "
    + "This approval can run only once, so a double click is safe.";
  $("#approval [value=yes]").textContent = `Approve ${decision.refund} refund`;
  setBusy(approval.querySelectorAll("button"), false);
  approval.showModal();
}

function setBusy(buttons, busy) {
  buttons.forEach((button) => { button.disabled = busy; });
}

async function decide(approve) {
  setBusy(approval.querySelectorAll("button"), true);
  $("#approval-note").textContent = approve ? "Working. A failed payment is tried 3 times." : "Closing.";
  const chaos = $("#chaos").checked;
  const click = () => call(`/actions/${state.pending[0].id}`, { approve, chaos });
  // Chaos Mode also plays an impatient person: three clicks at the same moment.
  const answers = await Promise.all(chaos && approve ? [click(), click(), click()] : [click()]);
  const next = answers.length > 1 ? await call() : answers[0];
  if (next) return render(next);
  setBusy(approval.querySelectorAll("button"), false);
  $("#approval-note").textContent = "The server did not answer. Click again. This approval can still run only once.";
}

function setChaos(on) {
  $("#chaos").checked = on;
  $("#banner").hidden = !on;
}

// The tour

function startTour() {
  toggleChat(false);
  show("orders");
  step = 0;
  tour.showModal();
  drawTour();
}

function drawTour() {
  const { at, title, text } = TOUR[step];
  const last = step === TOUR.length - 1;
  $("#tour-count").textContent = `${step + 1} of ${TOUR.length}`;
  $("#tour-title").textContent = title;
  $("#tour-text").textContent = text;
  $("#tour [value=back]").hidden = step === 0;
  $("#tour [value=skip]").hidden = last;
  $("#tour [value=next]").textContent = step === 0 ? "Show me around" : last ? "Done" : "Next";

  // Light the target and put the card below or above it. Without a target the card sits in the middle.
  const gap = 16;
  const edge = at ? 6 : 0;
  const target = at && $(at);
  target?.scrollIntoView({ block: "nearest" });
  const { offsetWidth: width, offsetHeight: height } = $(".card");
  const light = target?.getBoundingClientRect() ?? new DOMRect(innerWidth / 2, (innerHeight - height) / 2 - gap);
  const below = light.bottom + height + 2 * gap < innerHeight;
  const place = (node, box) => {
    for (const [side, value] of Object.entries(box)) node.style[side] = `${value}px`;
  };
  place($(".spot"), { left: light.left - edge, top: light.top - edge, width: light.width + 2 * edge, height: light.height + 2 * edge });
  place($(".card"), {
    left: Math.max(gap, Math.min(target ? light.left : light.left - width / 2, innerWidth - width - gap)),
    top: below ? light.bottom + gap : Math.max(gap, light.top - height - gap),
  });
}

$("#scenarios").append(...EXAMPLES.map((example) => el("button", { onclick: () => run(example) },
  el("strong", {}, example.name), el("span", {}, example.about))));
$("#examples").append(...EXAMPLES.map((example) => el("button", { onclick: () => run(example) }, example.name)));

$("#open").onclick = () => { toggleChat(true); $("#text").focus(); };
$("#close").onclick = () => { toggleChat(false); $("#open").focus(); };
$("#chaos").onchange = (event) => setChaos(event.target.checked);
$("#restart").onclick = () => { localStorage.removeItem("session"); location.reload(); };
$("#search").oninput = () => show("orders");
$("nav").onclick = (event) => event.target.value && show(event.target.value);
$("#help").onclick = startTour;
tour.onclose = () => { localStorage.toured = "yes"; };
tour.onclick = ({ target: { value } }) => {
  if (value === "skip" || (value === "next" && step === TOUR.length - 1)) tour.close();
  else if (value) { step += value === "next" ? 1 : -1; drawTour(); }
};
window.onresize = () => tour.open && drawTour();
document.onkeydown = (event) => {
  if (event.key === "Escape" && !chat.inert && !approval.open && !tour.open) $("#close").click();
};
approval.onclick = (event) => event.target.value && decide(event.target.value === "yes");
approval.oncancel = (event) => {
  event.preventDefault();
  if (!$("#approval [value=no]").disabled) decide(false);
};
$("form").onsubmit = (event) => {
  event.preventDefault();
  const text = $("#text").value.trim();
  if (!text) return;
  $("#text").value = "";
  send(text);
};
$("#text").onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (!$("form button").disabled) $("form").requestSubmit();
  }
};

const first = await call();
if (first) {
  render(first);
  if (first.messages.length) toggleChat(true);
  if (!localStorage.toured) startTour();
} else $("#view").replaceChildren("The server did not answer. Reload the page to try again.");
