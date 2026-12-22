"use strict";
const app = document.getElementById("app"), statusBox = document.getElementById("status");
const state = { key: sessionStorage.getItem("taskmesh-key"), me: null, jobs: [], id: null, view: "job", job: null, drawn: "" };
let timer, statusTimer;

// ---- small helpers. Text always goes in as text nodes, never as HTML.
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && typeof v !== "string") el[k] = v;
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}
function s(tag, props = {}, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
function say(text) {
  statusBox.textContent = text;
  clearTimeout(statusTimer);
  statusTimer = setTimeout(() => { statusBox.textContent = ""; }, 6000);
}
async function api(path, body, raw) {
  let res;
  try {
    res = await fetch(path, {
      method: body ? "POST" : "GET",
      headers: { Authorization: `Bearer ${state.key}`, ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body),
    });
  } catch { throw new Error("The server cannot be reached. Check that it is running."); }
  if (res.ok) return raw ? res.blob() : res.json();
  if (res.status === 401 && state.me) signOut();
  const detail = (await res.json().catch(() => ({}))).detail;
  throw new Error(Array.isArray(detail)
    ? detail.map((d) => `${d.loc.slice(1).join(" ")}: ${d.msg}`).join(". ") : detail || `The server answered ${res.status}`);
}
const act = (fn) => async (event) => {
  event.preventDefault();
  const button = event.submitter || event.currentTarget;
  button.disabled = true;
  try { await fn(event); } catch (e) { say(e.message); } finally { button.disabled = false; }
};
const field = (text, control, hint) => h("label", {}, text, hint && h("small", {}, hint), control);
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

// ---- sign in
function signOut() {
  sessionStorage.removeItem("taskmesh-key");
  Object.assign(state, { key: null, me: null, jobs: [], id: null, job: null, drawn: "" });
  clearTimeout(timer);
  signIn();
}
function signIn() {
  const key = h("input", { type: "password", autocomplete: "off", required: true, id: "key" });
  app.replaceChildren(h("form", { class: "signin", onsubmit: act(async () => {
    state.key = key.value.trim();
    state.me = await api("/api/me");
    sessionStorage.setItem("taskmesh-key", state.key);
    start();
  }) }, h("h1", {}, "TaskMesh"), h("p", { class: "soft" }, "Agents build, checks decide, people approve."),
  field("Access key", key, "The server owner has this in the .env file."), h("div", {}, h("button", { class: "primary" }, "Sign in"))));
  key.focus();
}

// ---- frame
const jobsNav = h("nav", { class: "jobs", "aria-label": "Jobs" }), main = h("main"), wallet = h("span", { class: "num" });
function start() {
  app.replaceChildren(
    h("header", { class: "bar" }, h("strong", {}, "TaskMesh"),
      h("span", { class: "soft models" }, `Builder ${short(state.me.builder)}, tester ${short(state.me.tester)}`),
      h("div", { class: "end" }, wallet, h("span", {}, state.me.name), h("button", { class: "quiet", onclick: signOut }, "Sign out"))),
    h("div", { class: "shell" }, jobsNav, main));
  refresh();
}
const short = (model) => model.split("/").pop().split(":")[0].replace(/-GGUF$/i, "");

async function refresh() {
  clearTimeout(timer);
  try {
    state.jobs = await api("/api/jobs");
    if (state.me?.role === "client") {
      state.me = await api("/api/me");
      wallet.textContent = `${state.me.balance.toLocaleString()} credits`;
    }
    if (!state.id && state.view === "job" && state.jobs.length) {
      state.id = (state.jobs.find((j) => j.status === "active" && j.needs_human) || state.jobs[0]).id;
    }
    drawJobs();
    if (state.view === "job") {
      if (state.id) {
        const wanted = state.id, job = await api(`/api/jobs/${wanted}`);
        if (wanted === state.id && state.view === "job") { state.job = job; drawJob(); }
      } else if (state.drawn !== "empty") {
        state.drawn = "empty";
        main.replaceChildren(h("section", {}, h("h1", {}, "No jobs yet"),
          h("p", { class: "soft" }, "Describe one or more functions. TaskMesh writes the tests, asks for approval, builds the code and checks it."),
          h("div", {}, h("button", { class: "primary", onclick: newJob }, "Create a job"))));
      }
    }
  } catch (e) { if (state.me) say(e.message); }
  if (state.me) timer = setTimeout(refresh, document.hidden ? 15000 : 2000);
}
function jobState(j) {
  if (j.status === "released") return ["Released", ""];
  if (j.status === "cancelled") return ["Cancelled", ""];
  if (j.needs_human) return [state.me.role === "admin" ? "Needs you" : "In review", "human"];
  return j.running ? [`Working, ${j.done} of ${j.steps} steps`, "run"] : [`Queued, ${j.done} of ${j.steps} steps`, ""];
}
function drawJobs() {
  const focused = document.activeElement?.dataset?.job;
  jobsNav.replaceChildren(h("button", { class: "primary", onclick: newJob }, "New job"),
    h("ul", {}, state.jobs.map((j) => {
      const [text, cls] = jobState(j);
      return h("li", {}, h("button", { "data-job": j.id, "aria-current": String(state.view === "job" && j.id === state.id), onclick: () => open(j.id) },
        h("span", { class: "title" }, j.title), h("span", { class: `state ${cls}` }, text)));
    })));
  if (focused) jobsNav.querySelector(`[data-job="${focused}"]`)?.focus();
}
function open(id) { Object.assign(state, { id, view: "job", drawn: "" }); refresh(); }

// ---- one job
const parts = {};
function drawJob() {
  const job = state.job, admin = state.me.role === "admin";
  if (state.drawn !== job.id) {
    state.drawn = job.id;
    for (const name of ["head", "decisions", "graph", "credits", "modules", "log"]) parts[name] = { el: h("section"), last: null };
    main.replaceChildren(...Object.values(parts).map((p) => p.el));
  }
  // Redraw a part only when its data changed, so typing and scrolling are never interrupted.
  const put = (name, data, draw) => {
    const now = JSON.stringify(data);
    if (parts[name].last !== now) { parts[name].last = now; parts[name].el.replaceChildren(...[draw()].flat().filter(Boolean)); }
    parts[name].el.hidden = !parts[name].el.childElementCount;
  };
  put("head", [job.status, job.artifact_sha256], () => head(job, admin));
  const open_ = admin && job.status === "active" ? job.nodes.filter((n) => ["waiting", "blocked"].includes(n.status)) : [];
  put("decisions", open_.map((n) => [n.id, n.status, n.reason, n.started, n.attempt]), () => open_.map((n) => decision(job, n)));
  put("graph", job.nodes.map((n) => [n.id, n.status, n.attempt, n.spent]), () => [h("h2", {}, "Steps"), graph(job)]);
  put("credits", [job.credits, job.budget], () => credits(job));
  put("modules", job.nodes.map((n) => [n.result, n.status === "running" && n.kind]), () => [h("h2", {}, "Functions"), ...job.modules.map((m) => moduleView(job, m))]);
  put("log", job.events.length && job.events[0], () => [h("h2", {}, "History"), h("ol", { class: "log" }, job.events.map((e) =>
    h("li", {}, h("span", { class: "soft num" }, clock(e.ts)), h("span", {}, e.actor.replace("human:", "")), h("span", {}, e.node ? `${label(e.node)}: ${e.message}` : e.message))))]);
}
function head(job, admin) {
  const download = act(async () => {
    const url = URL.createObjectURL(await api(`/api/jobs/${job.id}/artifact`, null, true));
    h("a", { href: url, download: `taskmesh-${job.id}.zip` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const stop = h("button", { onclick: act(async () => {
    if (stop.dataset.sure !== "yes") {
      stop.dataset.sure = "yes"; stop.textContent = "Yes, cancel this job";
      setTimeout(() => { stop.dataset.sure = ""; stop.textContent = "Cancel job"; }, 5000);
      return;
    }
    await api(`/api/jobs/${job.id}/cancel`, {}); refresh();
  }) }, "Cancel job");
  return h("div", { class: "head" },
    h("div", {}, h("h1", {}, job.title), h("p", { class: "soft" }, `For ${job.client}, submitted ${new Date(job.created * 1000).toLocaleString()}`)),
    h("div", { class: "row" },
      job.artifact_sha256 && (admin || job.status === "released") && h("button", { class: job.status === "released" ? "primary" : "", onclick: download }, "Download package"),
      job.status === "active" && stop));
}
const TITLES = {
  "gate:scope": ["Are these the right tests?", "The builder must pass exactly these. Fix anything wrong now: a wrong expected answer here becomes a wrong requirement."],
  "gate:review": ["Is this code ready?", "Every test passed. Read the code, and look at any planted bug the tests missed."],
  "gate:release": ["Release this to the client?", "The client can download the package as soon as you approve."],
};
function decision(job, node) {
  const gate = node.status === "waiting";
  const [title, text] = gate ? TITLES[node.id] : [`${label(node.id)} is stuck`, node.reason || "This step needs a decision."];
  const note = h("textarea", { rows: 2, maxlength: "2000" });
  const extra = h("input", { type: "number", min: "0", value: "0", inputmode: "numeric" });
  const tests = node.id === "gate:scope" ? job.modules.map((m) => caseEditor(m, job.nodes.find((n) => n.id === `tests:${m.name}`).result.cases)) : [];
  const send = (action) => act(async () => {
    const body = { action, note: note.value };
    if (action === "approve" && tests.length) body.cases = Object.fromEntries(tests.map((t) => [t.name, t.read()]));
    if (action === "retry") body.credits = Number(extra.value) || 0;
    await api(`/api/jobs/${job.id}/steps/${encodeURIComponent(node.id)}/decision`, body);
    say({ approve: "Approved", send_back: "Sent back", retry: "Trying again" }[action]);
    refresh();
  });
  return h("section", { class: "decision", "aria-label": title }, h("h2", {}, title), h("p", {}, text), ...tests.map((t) => t.el),
    !gate && node.feedback && h("pre", {}, node.feedback),
    field(gate ? "Note" : "Advice for the agent", note, gate ? "Needed when you send work back." : "Optional. It is added to the agent's instructions."),
    !gate && h("div", { class: "credits" }, field("Extra credits", extra, `Taken from ${job.client}'s balance.`)),
    h("div", { class: "row" }, gate
      ? [h("button", { class: "primary", onclick: send("approve") }, { "gate:scope": "Approve tests", "gate:review": "Approve code", "gate:release": "Release to client" }[node.id]),
        h("button", { onclick: send("send_back") }, "Send back")]
      : h("button", { class: "primary", onclick: send("retry") }, "Try again")));
}
function caseEditor(module, cases) {
  const body = h("tbody");
  const add = (c = { call: `${module.name}()`, expect: "", raises: "" }) => {
    const input = (key, name) => h("input", { value: c[key], "aria-label": name, "data-k": key, spellcheck: "false" });
    const row = h("tr", {}, h("td", {}, input("call", "Call")), h("td", {}, input("expect", "Returns")), h("td", {}, input("raises", "Or raises")),
      h("td", {}, h("button", { class: "quiet", type: "button", "aria-label": `Remove test ${c.call}`, onclick: () => row.remove() }, "Remove")));
    body.append(row);
  };
  cases.forEach(add);
  return {
    name: module.name,
    read: () => [...body.rows].map((r) => Object.fromEntries([...r.querySelectorAll("input")].map((i) => [i.dataset.k, i.value]))),
    el: h("div", { class: "module" }, h("h3", { class: "mono" }, module.signature), h("p", {}, module.description),
      h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Call", "Returns", "Or raises", ""].map((t) => h("th", {}, t)))), body)),
      h("div", {}, h("button", { type: "button", onclick: () => add() }, "Add a test"))),
  };
}
function moduleView(job, m) {
  const get = (kind) => job.nodes.find((n) => n.id === `${kind}:${m.name}`);
  const tests = get("tests").result, build = get("build").result, check = get("check").result, missed = check?.bugs?.missed || [];
  const rows = check?.cases?.length ? check.cases : (tests?.cases || []).map((c) => ({ call: c.call, want: c.raises || c.expect, hidden: c.hidden }));
  return h("article", { class: "module" }, h("h3", { class: "mono" }, m.signature), h("p", {}, m.description),
    m.depends_on.length > 0 && h("p", { class: "soft" }, `Uses ${m.depends_on.join(", ")}`),
    rows.length > 0 && h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Test", "Expected", "Got", "Seen by builder"].map((t) => h("th", {}, t)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, h("code", {}, r.call)), h("td", {}, h("code", {}, r.want)),
        h("td", { class: r.ok === false ? "bad" : "" }, r.got == null ? "Not run" : h("code", {}, r.ok ? r.got : `${r.got} (failed)`)), h("td", {}, r.hidden ? "No" : "Yes")))))),
    check?.problems?.length > 0 && h("pre", { class: "bad" }, check.problems.join("\n")),
    check?.bugs && h("p", {}, check.bugs.caught == null ? `Planted-bug test did not finish: ${check.bugs.note}`
      : `The tests caught ${check.bugs.caught} of ${check.bugs.planted} planted bugs.`,
    missed.length > 0 && ` Missed: ${missed.map((b) => `line ${b.line} (${b.change})`).join(", ")}.`),
    build && h("pre", {}, h("code", {}, build.code)));
}
function credits(job) {
  const { spent, steps, reserve, pool } = job.credits, returned = job.budget - spent - steps - reserve - pool;
  const meter = h("div", { class: "meter", role: "img", "aria-label": `${spent} of ${job.budget} credits spent` });
  for (const [name, value] of [["spent", spent], ["steps", steps], ["reserve", reserve]]) {
    const bar = h("div", { class: name });
    bar.style.width = `${(100 * value) / job.budget}%`;
    meter.append(bar);
  }
  const item = (cls, text, value) => h("span", { class: "num" }, h("i", { class: cls }), `${text} ${value.toLocaleString()}`);
  return [h("h2", {}, "Credits"), h("div", { class: "meter-wrap" }, meter), h("div", { class: "legend meter-legend" }, item("spent", "Spent", spent),
    item("steps", "Set aside for steps", steps), item("reserve", "Reserve", reserve), item("pool", "Pool", pool), returned > 0 && item("", "Returned to client", returned),
    h("span", { class: "num soft" }, `Total ${job.budget.toLocaleString()}`))];
}

// ---- graph: one column per dependency level
const VERB = { tests: "Write tests", build: "Build", check: "Check" };
const GATE = { "gate:scope": "Approve tests", "gate:review": "Review code", "gate:release": "Release", package: "Package" };
const label = (id) => GATE[id] || `${VERB[id.split(":")[0]]} ${id.split(":")[1]}`;
const WORD = { pending: "Not started", running: "Working", waiting: "Needs a person", blocked: "Stuck", done: "Done", cancelled: "Cancelled" };
function graph(job) {
  const W = 164, H = 52, GX = 28, GY = 18, P = 20, depth = {}, columns = [], at = {};
  const level = (n) => (depth[n.id] ??= n.deps.length ? 1 + Math.max(...n.deps.map((d) => level(job.nodes.find((x) => x.id === d)))) : 0);
  for (const n of job.nodes) (columns[level(n)] ??= []).push(n);
  const tallest = Math.max(...columns.map((c) => c.length)), height = P * 2 + tallest * (H + GY) - GY, width = P * 2 + columns.length * (W + GX) - GX;
  columns.forEach((c, x) => c.forEach((n, y) => { at[n.id] = { x: P + x * (W + GX), y: (height - (c.length * (H + GY) - GY)) / 2 + y * (H + GY) }; }));
  const svg = s("svg", { width, height, role: "img", "aria-label": `Job graph. ${job.nodes.map((n) => `${label(n.id)}: ${WORD[n.status]}`).join(". ")}` });
  for (const n of job.nodes) for (const d of n.deps) {
    const a = at[d], b = at[n.id], x1 = a.x + W, y1 = a.y + H / 2, y2 = b.y + H / 2, m = b.x - GX / 2;
    svg.append(s("path", { class: `edge ${job.nodes.find((x) => x.id === d).status}`, d: `M${x1} ${y1}H${m}V${y2}H${b.x}` }));
  }
  for (const n of job.nodes) {
    const { x, y } = at[n.id], name = label(n.id);
    const sub = WORD[n.status] + (n.attempt && n.status !== "blocked" ? `, try ${n.attempt + 1}` : "") + (n.spent ? `, ${n.spent} cr` : "");
    svg.append(s("g", { class: `node ${n.status}`, transform: `translate(${x} ${y})` }, s("title", {}, `${name}: ${sub}`), s("rect", { width: W, height: H, rx: 6 }),
      s("text", { class: "name", x: 12, y: 22 }, name.length > 21 ? `${name.slice(0, 20)}…` : name), s("text", { class: "sub", x: 12, y: 40 }, sub)));
  }
  const box = h("div", { class: "graph", tabindex: "0", "aria-label": "Job graph, scrollable" }, svg);
  const active = job.nodes.find((n) => ["waiting", "blocked", "running"].includes(n.status)) || job.nodes.findLast((n) => n.status === "done");
  if (active) requestAnimationFrame(() => { box.scrollLeft = at[active.id].x + W / 2 - box.clientWidth / 2; });
  return box;
}

// ---- new job
async function newJob() {
  Object.assign(state, { view: "new", drawn: "" });
  drawJobs();
  const admin = state.me.role === "admin", list = h("div", { class: "row" }), sets = [];
  const title = h("input", { required: true, minlength: "3", maxlength: "120" }), budget = h("input", { type: "number", min: "60", value: "200", required: true });
  const client = h("input", { required: true, pattern: "[a-z0-9][a-z0-9-]{0,39}", list: "clients" }), known = h("datalist", { id: "clients" });
  const add = () => {
    const signature = h("input", { required: true, class: "mono", placeholder: "slugify(text: str) -> str", spellcheck: "false" });
    const description = h("textarea", { required: true, minlength: "10", maxlength: "4000", rows: 4 }), uses = h("input", { class: "mono", spellcheck: "false" });
    const set = h("fieldset", {}, h("legend", {}, "Function"), field("Signature", signature, "Name, inputs and output, as in Python."),
      field("What it must do", description, "Give the rules, the edge cases and when it should raise an error."),
      field("Uses", uses, "Optional. Names of other functions in this job, separated by commas."),
      sets.length > 0 && h("div", {}, h("button", { type: "button", onclick: () => { set.remove(); sets.splice(sets.indexOf(entry), 1); } }, "Remove function")));
    const entry = { read: () => ({ signature: signature.value, description: description.value, depends_on: uses.value.split(",").map((x) => x.trim()).filter(Boolean) }) };
    sets.push(entry);
    list.append(set);
  };
  list.className = "sheet-list";
  main.replaceChildren(h("form", { class: "sheet", onsubmit: act(async () => {
    const body = { title: title.value, budget: Number(budget.value), modules: sets.map((x) => x.read()) };
    if (admin) body.client = client.value;
    open((await api("/api/jobs", body)).id);
  }) }, h("h1", {}, "New job"), field("Title", title), h("div", { class: "two" }, admin && field("Client", client, "Whose credits pay for this."), known,
    field("Budget in credits", budget, "At least 60 per function. Unused credits come back.")), list,
  h("div", { class: "row" }, h("button", { type: "button", onclick: add }, "Add another function"), h("button", { class: "primary" }, "Start job"))),
  admin && creditForm());
  add();
  title.focus();
  if (admin) known.append(...(await api("/api/clients").catch(() => [])).map((c) => h("option", { value: c.name }, `${c.balance} credits`)));
}
function creditForm() {
  const name = h("input", { required: true, pattern: "[a-z0-9][a-z0-9-]{0,39}", list: "clients" }), amount = h("input", { type: "number", min: "1", required: true });
  return h("form", { class: "sheet", onsubmit: act(async () => {
    const { balance } = await api(`/api/clients/${encodeURIComponent(name.value)}/credits`, { amount: Number(amount.value) });
    say(`${name.value} now has ${balance.toLocaleString()} credits`);
    amount.value = "";
  }) }, h("h2", {}, "Add credits"), h("div", { class: "two" }, field("Client", name), field("Credits", amount)), h("div", {}, h("button", {}, "Add credits")));
}

if (state.key) api("/api/me").then((me) => { state.me = me; start(); }).catch((e) => { signOut(); say(e.message); }); else signIn();
