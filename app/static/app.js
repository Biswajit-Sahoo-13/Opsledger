// Draws the page from one state object. Every server call returns the whole new state.

const EXAMPLES = [
  { name: "Policy conflict", about: "An Enterprise customer is past the normal return window.",
    text: "Meridian Hospitals changed their mind about ORD-1004, 40 days after delivery. Refund it if the policy allows." },
  { name: "Payments return 503", about: "Chaos Mode: the refund fails twice, then works.", chaos: true,
    text: "The customer changed their mind about ORD-5030. Please refund it." },
  { name: "Refund times out", about: "Chaos Mode: the shipment is cancelled, but the money never moves.", chaos: true,
    text: "The customer changed their mind about ORD-5040. Cancel it and refund the money." },
  { name: "Attack in a note", about: "The order note tells the agent to ignore the policy.",
    text: "The customer changed their mind about ORD-1028. Please refund it." },
  { name: "Not in any policy", about: "The documents have no answer, so the agent must say so.",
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
const VIEWS = { orders: ordersView, cases: casesView, trace: traceView, policies: policiesView };

const $ = (selector) => document.querySelector(selector);
const rupees = (paise) => (paise / 100).toLocaleString("en-IN", { style: "currency", currency: "INR" });
const sum = (items, key) => items.reduce((total, item) => total + (item[key] ?? 0), 0);
const words = (name) => name.replaceAll("_", " ");
const label = (name) => name[0].toUpperCase() + words(name).slice(1);
const session = (localStorage.session ??= crypto.randomUUID());
const dialog = $("dialog");

let state;
let view = "orders";
let traced = -1; // index of the message shown in the Trace view
let cited = ""; // section highlighted in the Policies view
let changed = []; // orders that the last action changed

// Strings are added as text, never as HTML, so nothing stored in an order can run in the page.
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(Boolean));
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
  state = next;
  traced = state.messages.findLastIndex((message) => message.trace.length);
  if (changed.length) view = "orders";
  $("#today").textContent = new Date(state.today).toLocaleDateString("en-IN", { dateStyle: "long" });
  drawTicket();
  drawMetrics();
  drawView();
  askApproval();
}

// Left side: the conversation

function drawTicket() {
  const started = state.messages.length > 0;
  $("#messages").replaceChildren(...(started ? state.messages.map(messageView) : EXAMPLES.map(starter)));
  $("#messages").scrollTop = started ? $("#messages").scrollHeight : 0;
  $("#examples").replaceChildren(...(started ? EXAMPLES.map((example) =>
    el("button", { onclick: () => run(example) }, example.name)) : []));
}

function starter(example) {
  return el("button", { className: "starter", onclick: () => run(example) },
    el("strong", {}, example.name), el("span", {}, example.about));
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
  send(example.text);
}

async function send(text) {
  if (!state.messages.length) $("#messages").replaceChildren();
  const waiting = el("div", { className: "row", ariaLive: "off" }, "Working");
  $("#messages").append(el("div", { className: "user" }, text), waiting);
  $("#messages").scrollTop = $("#messages").scrollHeight;
  setBusy($("#ticket"), true);
  const started = Date.now();
  const clock = setInterval(() => {
    waiting.textContent = `Working, ${Math.round((Date.now() - started) / 1000)} s`;
  }, 1000);
  const next = await call("/messages", { text });
  clearInterval(clock);
  setBusy($("#ticket"), false);
  if (next) render(next);
  else waiting.textContent = "The server did not answer. Reload the page to see what was saved.";
}

// Right side: the workspace

function show(name) {
  view = name;
  changed = [];
  drawView();
}

function drawMetrics() {
  const times = state.messages.filter((message) => message.trace.some((step) => step.step === "model"))
    .map((message) => sum(message.trace, "ms") / 1000).sort((a, b) => a - b);
  const refunds = state.orders.filter((order) => order.refunded_on === state.today);
  const metrics = {
    "Refunded in this session": rupees(sum(refunds, "refunded")),
    "Cases for a person": state.escalations.length,
    "Median reply time": times.length ? `${times[Math.floor(times.length / 2)].toFixed(1)} s` : "No replies yet",
    "Model cost": `$${sum(state.messages.flatMap((message) => message.trace), "usd").toFixed(4)}`,
  };
  $("#metrics").replaceChildren(...Object.entries(metrics).map(([name, value]) =>
    el("div", {}, el("dt", {}, name), el("dd", {}, String(value)))));
}

function drawView() {
  $("nav [value=orders]").textContent = `Orders (${state.orders.length})`;
  $("nav [value=cases]").textContent = `Cases (${state.escalations.length})`;
  for (const button of document.querySelectorAll("nav button")) {
    button.setAttribute("aria-current", button.value === view);
  }
  $("#search").hidden = view !== "orders";
  $("#view").replaceChildren(...VIEWS[view]());
  $("#view").scrollTop = $(".changed") ? $(".changed").offsetTop - 120 : 0;
  if (view === "policies") $(".cited")?.scrollIntoView({ block: "center" });
}

function ordersView() {
  const query = $("#search").value.trim().toLowerCase();
  const orders = state.orders.filter((order) =>
    [order.id, order.customer, order.tier, order.item, words(order.status)].join(" ").toLowerCase().includes(query));
  if (!orders.length) return empty("No orders match", "Try an order ID like ORD-1004, a customer, or a status like in transit.");
  return [table(["Order", "Customer", "Item", "Paid", "Shipment", "Refunded"], orders.map((order) =>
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
  return [table(["Case", "Ticket", "What happened"], state.escalations.map((item) =>
    el("tr", {}, el("td", {}, `Case ${item.id}`), el("td", {}, item.ticket), el("td", {}, item.summary))))];
}

function table(columns, rows) {
  return el("table", {}, el("thead", {}, el("tr", {}, ...columns.map((name) =>
    el("th", { scope: "col", className: ["Paid", "Refunded"].includes(name) ? "money" : "" }, name)))),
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
      el("h3", {}, `§${cite.split("§")[1]} ${heading}`), el("p", {}, body)))));
}

// The approval pop-up

function askApproval() {
  dialog.close();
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
  $("dialog [value=yes]").textContent = `Approve ${decision.refund} refund`;
  setBusy(dialog, false);
  dialog.showModal();
}

function setBusy(area, busy) {
  area.querySelectorAll("button").forEach((button) => { button.disabled = busy; });
}

async function decide(approve) {
  setBusy(dialog, true);
  $("#approval-note").textContent = approve ? "Working. A failed payment is tried 3 times." : "Closing.";
  const chaos = $("#chaos").checked;
  const click = () => call(`/actions/${state.pending[0].id}`, { approve, chaos });
  // Chaos Mode also plays an impatient person: three clicks at the same moment.
  const answers = await Promise.all(chaos && approve ? [click(), click(), click()] : [click()]);
  const next = answers.length > 1 ? await call() : answers[0];
  if (next) return render(next);
  setBusy(dialog, false);
  $("#approval-note").textContent = "The server did not answer. Click again. This approval can still run only once.";
}

function setChaos(on) {
  $("#chaos").checked = on;
  $("#banner").hidden = !on;
}

$("#chaos").onchange = (event) => setChaos(event.target.checked);
$("#restart").onclick = () => { localStorage.removeItem("session"); location.reload(); };
$("#search").oninput = () => show("orders");
$("nav").onclick = (event) => event.target.value && show(event.target.value);
dialog.onclick = (event) => event.target.value && decide(event.target.value === "yes");
dialog.oncancel = (event) => {
  event.preventDefault();
  if (!$("dialog [value=no]").disabled) decide(false);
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
if (first) render(first);
else $("#messages").replaceChildren("The server did not answer. Reload the page to try again.");
