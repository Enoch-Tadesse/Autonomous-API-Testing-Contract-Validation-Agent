const $ = (id) => document.getElementById(id);
const all = (selector) => [...document.querySelectorAll(selector)];

/** Build an element. Text is always set as text, never as HTML, because it can come from an API or a model. */
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const small = matchMedia("(max-width: 940px)");
const tiles = new Map(); // test ID -> {node, test, state}
let config;
let mode; // "demo" or "custom", once one of those pages has been open
let run = null; // {id, mode, queue, source, findings, timer, fast}
let custom = null; // the contract somebody loaded: {text, name, preview, chosen: Set}

const INTRO = {
  demo: ["Hide a bug. See if the agent catches it.", "Each tile is a test the agent worked out from the API's contract."],
  custom: ["Test your own API against its contract", "Add an OpenAPI file, and the tests the agent would run appear here. Nothing is sent to your API until you start."],
};

function say(headline, subline) {
  $("headline").textContent = headline;
  $("subline").textContent = subline;
}

// ---------- Tiles ----------

function tileLabel(test) {
  const { field, value, query, category, objective } = test;
  if (field) {
    const sent = field in query ? query[field] : value;
    if (sent === null || sent === undefined) return field in query ? `${field} empty` : `no ${field}`;
    if (sent === "invalid_string_val") return `${field} as text`;
    return `${field} ${sent}`.replace(" -", " −");
  }
  if (category === "pagination") return `results page ${query.page}`;
  if (category === "auth") return objective.includes("missing") ? "no token" : "wrong token";
  return { normal: "normal request", schema: "response shape" }[category] ?? category;
}

function tileState(test) {
  if (test.outcome === "pass") return "pass";
  if (test.outcome === "fail" || test.outcome === "defect") return "fail";
  if (test.outcome === "inconclusive") return test.attempts ? "unsure" : "skipped";
  return test.status === "in_progress" ? "running" : "";
}

const STATE_NAMES = {
  "": "Not run yet", running: "Running", pass: "Passed", fail: "Broke the contract", unsure: "No verdict", skipped: "Skipped",
};

const endpointList = () => (mode === "demo" ? config.demo.endpoints : custom?.preview.endpoints ?? []);
const summaryOf = (endpoint) => endpointList().find((entry) => entry.name === endpoint)?.summary;

function groupFor(endpoint) {
  let group = document.querySelector(`[data-endpoint="${CSS.escape(endpoint)}"]`);
  if (!group) {
    group = el("div", { className: "tiles" });
    group.dataset.endpoint = endpoint;
    const summary = summaryOf(endpoint);
    $("wall").append(el("section", { className: "group" },
      el("h2", {}, summary ?? "", el("code", {}, endpoint)), group));
  }
  return group;
}

function drawTest(test) {
  let tile = tiles.get(test.id);
  if (!tile) {
    const node = el("button", { type: "button" });
    node.addEventListener("click", () => showTest(tiles.get(test.id).test));
    groupFor(test.endpoint).append(node);
    tile = { node };
    tiles.set(test.id, tile);
  }
  const state = tileState(test);
  const label = tileLabel(test);
  tile.test = test;
  tile.state = state;
  tile.node.textContent = `${test.follow_up ? "+ " : ""}${label}`;
  tile.node.className = `tile ${state}`;
  tile.node.setAttribute("aria-label", `${label}: ${STATE_NAMES[state]}${test.follow_up ? ", added by the agent" : ""}`);
}

/** The tests of the next run. The server numbers them in this same order. */
function plannedTests() {
  if (mode === "demo") return config.demo.tests;
  if (!custom) return [];
  return custom.preview.tests
    .filter((test) => custom.chosen.has(test.endpoint))
    .map((test, index) => ({ ...test, id: `t_${String(index + 1).padStart(3, "0")}` }));
}

function resetWall() {
  tiles.clear();
  $("wall").replaceChildren();
  plannedTests().forEach(drawTest);
  $("legend").hidden = !tiles.size;
  $("tally").hidden = true;
  $("tests").hidden = false;
}

function countStates() {
  const counts = { "": 0, running: 0, pass: 0, fail: 0, unsure: 0, skipped: 0 };
  for (const { state } of tiles.values()) counts[state] += 1;
  return counts;
}

// ---------- Dialog ----------

function openDialog(title, ...content) {
  $("dialog-title").textContent = title;
  $("dialog-download").hidden = true;
  $("dialog").classList.remove("wide");
  $("dialog-body").replaceChildren(...content);
  if (!$("dialog").open) $("dialog").showModal();
  $("dialog").scrollTop = 0;
}

function showTest(test) {
  const state = tileState(test);
  const parts = [el("p", {}, `${STATE_NAMES[state]}. ${test.endpoint}`)];
  if (test.follow_up) parts.push(el("p", {}, "The agent added this test itself after an earlier result looked wrong."));
  if (test.note) parts.push(el("p", {}, test.note));
  if (test.request) {
    const query = new URLSearchParams(Object.entries(test.request.query ?? {}).map(([k, v]) => [k, v ?? ""])).toString();
    parts.push(el("h3", {}, "Request"), el("pre", {}, `${test.request.method} ${test.request.url}${query && `?${query}`}`));
    if (test.checks?.length) {
      parts.push(el("h3", {}, "Checks"), el("ul", { className: "checks" }, ...test.checks.map((check) =>
        el("li", { className: check.passed ? "" : "bad" }, `${check.passed ? "Passed" : "Failed"}: ${check.detail}`))));
    }
    parts.push(el("h3", {}, `Response ${test.response.status ?? "(none)"}`),
      el("pre", {}, JSON.stringify(test.response.body, null, 2) ?? ""));
  } else if (state === "") {
    parts.push(el("p", {}, "Its request and response will be here after the inspection."));
  }
  openDialog(tileLabel(test), ...parts);
}

async function showText(title, url) {
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error();
    openDialog(title, el("pre", {}, await response.text()));
  } catch {
    openDialog(title, el("p", {}, "This couldn't be loaded. Check your connection and try again."));
  }
}

/** Turn **bold** and `code` into elements. */
function inline(text) {
  return text.split(/(\*\*.+?\*\*|`[^`]+`)/).filter(Boolean).map((part) => {
    if (part.startsWith("**") && part.length > 4) return el("b", {}, ...inline(part.slice(2, -2)));
    if (part.startsWith("`") && part.length > 2) return el("code", {}, part.slice(1, -1));
    return part;
  });
}

const FOLDED = ["Tests without a verdict", "Coverage", "Run details", "Evidence", "Verified so far", "Unresolved blockers and untested objectives"];

/** Show the Markdown that the agent's report uses. Everything becomes text nodes, so nothing in it can run. */
function renderReport(markdown) {
  const page = el("article", { className: "report" });
  let target = page;
  const lines = markdown.split("\n");
  const take = (matches) => { // consecutive lines from the current one on
    const taken = [];
    while (lines.length && matches(lines[0])) taken.push(lines.shift());
    return taken;
  };
  while (lines.length) {
    const line = lines[0];
    const heading = line.match(/^(#{1,3}) (.*)/);
    if (heading) {
      lines.shift();
      if (heading[1] === "#") continue; // the dialog already has a title
      if (heading[1] === "###") {
        target.append(el("h4", {}, ...inline(heading[2])));
      } else if (FOLDED.includes(heading[2])) {
        target = el("details", {}, el("summary", {}, heading[2]));
        page.append(target);
      } else {
        target = el("section", {}, el("h3", {}, heading[2]));
        page.append(target);
      }
    } else if (line.startsWith("```")) {
      lines.shift();
      const code = take((next) => !next.startsWith("```"));
      lines.shift();
      target.append(command(code.join("\n")));
    } else if (line.startsWith("- ")) {
      target.append(el("ul", {}, ...take((next) => next.startsWith("- ")).map((item) => el("li", {}, ...inline(item.slice(2))))));
    } else if (line.startsWith("|")) {
      const [head, , ...body] = take((next) => next.startsWith("|")).map((row) => row.split("|").slice(1, -1).map((cell) => cell.trim()));
      const cells = (row, tag) => el("tr", {}, ...row.map((cell) => el(tag, {}, ...inline(cell))));
      target.append(el("div", { className: "scroll" }, el("table", {},
        el("thead", {}, cells(head, "th")), el("tbody", {}, ...body.map((row) => cells(row, "td"))))));
    } else if (line.trim()) {
      const text = take((next) => next.trim() && !/^(#|- |\||```)/.test(next));
      target.append(el("p", {}, ...inline((text.length ? text : [lines.shift()]).join(" "))));
    } else lines.shift();
  }
  return page;
}

async function showReport(id) {
  const url = `/runs/${id}/report`;
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error();
    openDialog("Report", renderReport(await response.text()));
    $("dialog").classList.add("wide");
    $("dialog-download").href = url;
    $("dialog-download").download = `api-test-report-${id}.md`;
    $("dialog-download").hidden = false;
  } catch {
    openDialog("Report", el("p", {}, "The report couldn't be loaded. Check your connection and try again."));
  }
}

// ---------- Errors ----------

function clearErrors() {
  all(".error").forEach((node) => { node.hidden = true; });
  all("[aria-invalid]").forEach((node) => node.removeAttribute("aria-invalid"));
}

function showError(field, message) {
  const node = document.querySelector(`[data-error="${field}"]`) ?? document.querySelector('[data-error="start"]');
  node.textContent = message;
  node.hidden = false;
  const input = $(field);
  if (input?.matches("input")) {
    input.setAttribute("aria-invalid", "true");
    input.focus({ preventScroll: true });
  }
  node.scrollIntoView({ block: "nearest" });
}

/** POST JSON. Throws {field, message}, where field says which input the problem is about. */
async function post(url, body, headers = {}) {
  let response;
  try {
    response = await fetch(url, {
      method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body),
    });
  } catch {
    throw { field: "start", message: "The server didn't answer. Check your connection and try again." };
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw data.detail?.message ? data.detail : { field: "start", message: "Something went wrong. Try again." };
  }
  return data;
}

// ---------- Your API ----------

function customOptions() {
  const examples = Object.fromEntries(all("#examples input").map((input) => [input.name, input.value]));
  return { contract: custom.text, examples, allow_mutating: $("mutating").checked };
}

async function loadContract(text, name) {
  clearErrors();
  if (text.length > config.max_bytes) {
    showError("contract", "This file is too large. The limit is 2 MB.");
    return;
  }
  $("drop-title").textContent = "Reading the contract…";
  try {
    const preview = await post("/web/contract", { contract: text, has_token: Boolean($("token").value) });
    custom = { text, name, preview, chosen: new Set() };
    $("mutating").checked = false;
    $("address").value = preview.address;
    $("examples").replaceChildren();
    let total = 0; // choose as many endpoints as fit in one run
    for (const endpoint of preview.endpoints) {
      if (endpoint.tests && total + endpoint.tests <= config.max_tests) {
        total += endpoint.tests;
        custom.chosen.add(endpoint.name);
      }
    }
    showCustom();
  } catch (problem) {
    showError("contract", problem.message);
  }
  drawDrop();
  tour.refresh();
}

function drawDrop() {
  $("drop").classList.toggle("loaded", Boolean(custom));
  $("drop-title").textContent = custom ? custom.preview.title : "Choose an OpenAPI file";
  $("drop-text").textContent = custom
    ? `${plural(custom.preview.endpoints.length, "endpoint")}. Choose another file to replace it.`
    : "or drop it here. JSON or YAML, version 3, up to 2 MB.";
}

let refreshTimer;
/** Tokens, examples and writing methods change which tests can run. */
function refreshPreview() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    const current = custom;
    if (!current || run) return;
    try {
      const preview = await post("/web/contract", { ...customOptions(), has_token: Boolean($("token").value) });
      if (current !== custom || run) return;
      const before = new Set(custom.preview.endpoints.filter((entry) => entry.tests).map((entry) => entry.name));
      custom.preview = preview;
      let total = chosenTests();
      for (const { name, tests } of preview.endpoints) {
        if (!tests) custom.chosen.delete(name);
        else if (!before.has(name) && !custom.chosen.has(name) && total + tests <= config.max_tests) {
          custom.chosen.add(name); // it has just become testable
          total += tests;
        }
      }
      showCustom();
    } catch (problem) {
      showError(problem.field, problem.message);
    }
  }, 350);
}

function chosenTests() {
  return custom.preview.endpoints.reduce((sum, entry) => sum + (custom.chosen.has(entry.name) ? entry.tests : 0), 0);
}

function showCustom() {
  const loaded = Boolean(custom) && mode === "custom";
  $("custom-details").hidden = !loaded;
  if (!loaded) return;
  const { preview, chosen } = custom;
  $("endpoints").replaceChildren(...preview.endpoints.map((endpoint) => {
    const box = el("input", { type: "checkbox", checked: chosen.has(endpoint.name), disabled: !endpoint.tests });
    box.addEventListener("change", () => {
      if (box.checked) chosen.add(endpoint.name); else chosen.delete(endpoint.name);
      afterChoice();
    });
    const why = endpoint.mutating && !$("mutating").checked ? "changes data" : "needs a token";
    return el("label", { className: `endpoint ${endpoint.tests ? "" : "off"}` }, box,
      el("span", {}, endpoint.name), el("em", {}, endpoint.tests ? plural(endpoint.tests, "test") : why));
  }));
  $("step-token").hidden = !preview.needs_token;
  $("mutating-row").hidden = config.public || !preview.endpoints.some((endpoint) => endpoint.mutating);
  afterChoice();
}

function afterChoice() {
  const total = chosenTests();
  $("test-count").textContent = `${total} of up to ${config.max_tests} tests`;
  $("test-count").classList.toggle("over", total > config.max_tests);
  document.querySelector('[data-error="endpoints"]').hidden = true;

  // Ask only for values that the chosen endpoints need, and keep what was typed
  const wanted = custom.preview.missing_examples.filter(({ endpoints }) => endpoints.some((name) => custom.chosen.has(name)));
  const names = new Set(wanted.map(({ name }) => name));
  all("#examples .example").forEach((row) => { if (!names.has(row.dataset.name)) row.remove(); });
  for (const { name, endpoints } of wanted) {
    if (all("#examples .example").some((row) => row.dataset.name === name)) continue;
    const row = el("label", { className: "example", title: endpoints.join("\n") }, el("span", {}, name),
      el("input", { name, spellcheck: false, maxLength: 200 }));
    row.dataset.name = name;
    $("examples").append(row);
  }
  $("step-examples").hidden = !wanted.length;
  if (!run) {
    resetWall();
    $("result").hidden = true;
    say(custom.preview.title, `${plural(total, "test")} for ${plural(custom.chosen.size, "endpoint")}. Nothing is sent to your API until you start.`);
  }
}

// ---------- A run ----------

function describe(step) {
  switch (step.decision) {
    case "execute_task": return "The tests are in order. Running the next one.";
    case "validate_execution": return "Got an answer. Checking it against the contract.";
    case "next_task": return "Verdict reached. On to the next test.";
    case "retry_adjusted_args": return "Something was off. Repeating the test to rule out a fluke.";
    case "replan": return "Suspicious. Adding tests around that value.";
    case "complete_synthesis":
    case "plan_complete": return "All tests are done. Writing the report.";
    case "synthesize_report": return "The report is ready.";
    case "budget_exhausted": return "Out of time. Reporting what is known so far.";
    default: return step.reason;
  }
}

const handlers = {
  step(message) {
    const tile = tiles.get(message.test);
    const text = describe(message);
    say(tile && message.node !== "synthesizer" ? tileLabel(tile.test) : "Writing the report", text);
    $("log").append(el("li", {}, tile ? `${tileLabel(tile.test)}: ${text}` : text));
    $("log").scrollTop = $("log").scrollHeight;
    const counts = countStates();
    const total = tiles.size - counts.skipped;
    const finished = counts.pass + counts.fail + counts.unsure;
    $("bar").max = total;
    $("bar").value = finished;
    $("count").textContent = `${finished} of ${total}`;
  },
  test: drawTest,
  finding: (message) => run.findings.set(message.id, message),
  done: (message) => finish(message),
};

function play() {
  if (!run) return;
  let shownStep = false;
  while (run?.queue.length && (run.fast || !shownStep)) {
    const message = run.queue.shift();
    handlers[message.type](message);
    shownStep ||= message.type === "step";
  }
  // Slow enough to follow, and quicker when the agent is far ahead of the page
  if (run) run.timer = setTimeout(play, run.queue.length > 150 ? 45 : 110);
}

function setRunning(running) {
  all(".modes a").forEach((link) => link.setAttribute("aria-disabled", String(running && link.pathname !== PATHS[mode])));
  $("start").hidden = running;
  $("stop").hidden = !running;
  $("stop").disabled = false;
  $("skip").hidden = false;
  $("progress").hidden = !running;
  all(".setup input, .setup .link").forEach((node) => {
    if (running) { node.dataset.was = node.disabled ? "1" : ""; node.disabled = true; } else if (node.dataset.was !== undefined) {
      node.disabled = node.dataset.was === "1";
      delete node.dataset.was;
    }
  });
}

async function start() {
  clearErrors();
  const key = $("key").value.trim();
  let request;
  if (mode === "demo") {
    request = ["/web/runs/demo", { bugs: all("#bugs input:checked").map((input) => input.value) }];
  } else {
    if (!custom) return showError("contract", "Add your OpenAPI file first.");
    if (!$("address").value.trim()) return showError("address", "Enter the address where the API is running.");
    if (!custom.chosen.size) return showError("endpoints", "Choose at least one endpoint.");
    if (chosenTests() > config.max_tests) return showError("endpoints", `Choose fewer endpoints. One inspection can run ${config.max_tests} tests.`);
    if (!$("permitted").checked) return showError("permitted", "Confirm that you're allowed to test this API.");
    request = ["/web/runs/custom", {
      ...customOptions(), address: $("address").value.trim(), endpoints: [...custom.chosen],
      token: $("token").value.trim() || null, permitted: true,
    }];
  }
  if (!key) {
    showError("key", "The agent needs your Gemini key now. Add it to start.");
    return tour.problem("key");
  }
  if (!/^[\x21-\x7e]+$/.test(key)) return showError("key", "That doesn't look like a Gemini API key. Copy it again.");

  $("start").disabled = true;
  $("start").textContent = "Checking…";
  try {
    const { run_id } = await post(...request, { "X-Gemini-Key": key });
    follow(run_id);
  } catch (problem) {
    showError(problem.field, problem.message);
    tour.problem(problem.field);
  } finally {
    $("start").disabled = false;
    $("start").textContent = "Start the inspection";
  }
}

function follow(id) {
  resetWall();
  $("log").replaceChildren();
  $("result").hidden = true;
  $("bar").value = 0;
  $("count").textContent = "";
  say("Planning", "Asking Gemini which tests to run first.");
  const source = new EventSource(`/web/runs/${id}/events`);
  const current = { id, mode, source, queue: [], findings: new Map(), fast: false };
  run = current;
  source.onmessage = (event) => {
    const message = JSON.parse(event.data);
    current.queue.push(message);
    if (message.type === "done") source.close();
  };
  source.onerror = () => { // the browser reconnects by itself unless the server refused
    if (source.readyState === EventSource.CLOSED && !current.queue.some((m) => m.type === "done")) {
      current.queue.push({ type: "done", status: "lost", llm: {} });
    }
  };
  setRunning(true);
  if (small.matches) $("stage").scrollIntoView();
  else $("stage").scrollTop = 0;
  tour.runStarted();
  play();
}

// ---------- The result ----------

function headline(message, findings, counts) {
  if (message.status === "lost") return "The connection was lost. Start the inspection again.";
  if (message.stop_reason === "cancelled") return "You stopped the inspection.";
  if (message.status === "failed") return "The inspection failed before it could finish. Start it again.";
  if (run.mode === "custom") {
    if (findings.length) return `The agent found ${plural(findings.length, "problem")}.`;
    return counts.pass ? "The agent found no problems." : "The API gave no answers the agent could judge.";
  }
  const hidden = message.score.length;
  const found = message.score.filter((entry) => entry.result).length;
  if (!hidden) return findings.length ? "You hid no bugs, but the agent reported something." : "You hid no bugs, and the agent raised no false alarm.";
  if (found === hidden) return `You hid ${plural(hidden, "bug")}. The agent found ${hidden === 1 ? "it" : hidden === 2 ? "both" : "them all"}.`;
  return `You hid ${plural(hidden, "bug")}. The agent found ${found || "none"}.`;
}

function command(text) {
  const pre = el("pre", {}, text);
  const copy = el("button", { type: "button", className: "link" }, "Copy");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      copy.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren(pre);
      copy.textContent = "Selected";
    }
    setTimeout(() => { copy.textContent = "Copy"; }, 1600);
  });
  return el("div", { className: "command" }, pre, copy);
}

function findingRow({ title, endpoint, tag, rows, repro = [] }) {
  const heading = el("h3", {}, title, ...(endpoint ? [el("code", {}, endpoint)] : []));
  return el("li", { className: tag === "Not found" ? "missed" : "" }, el("details", {},
    el("summary", {}, heading, ...(tag ? [el("span", { className: "tag" }, tag)] : [])),
    el("div", { className: "finding" },
      el("dl", {}, ...rows.flatMap(([term, text]) => [el("dt", {}, term), el("dd", {}, text)])),
      ...(repro.length ? [el("p", {}, "Run this to see it yourself:"), command(repro.join("\n"))] : []))));
}

function resultRows(score, findings) {
  const tagOf = (status) => (status === "suspected" ? "Suspected" : "");
  const seeded = (score ?? []).map(({ bug, result }) => {
    const { title, contract } = config.demo.bugs.find((entry) => entry.id === bug);
    const finding = findings.find((entry) => entry.bug === bug);
    return result && finding
      ? { title, tag: tagOf(result), rows: [["Contract", contract], ["What happened", finding.actual]], repro: finding.repro }
      : { title, tag: "Not found", rows: [["Contract", contract], ["What happened", "The agent's tests didn't notice this one."]] };
  });
  const others = findings.filter((finding) => !finding.bug).map((finding) => ({
    title: finding.title, endpoint: finding.endpoint, tag: tagOf(finding.status), repro: finding.repro,
    rows: [["Contract", finding.expected], ["What happened", finding.actual]],
  }));
  return [...seeded, ...others];
}

/** One line under the headline: how much was tested, and what the numbers leave open. */
function resultLine(counts, rows) {
  const ran = counts.pass + counts.fail + counts.unsure;
  const waiting = counts[""] + counts.running;
  return [
    rows ? `${plural(ran, "test")} ran. Select a ${run.mode === "demo" ? "bug" : "problem"} to see what happened.`
      : counts.unsure ? `${plural(ran, "test")} ran.` : `${plural(ran, "test")} ran, and all of them passed.`,
    counts.unsure && `${counts.unsure} gave no clear answer.`,
    waiting && `${waiting} didn't get a turn.`,
  ].filter(Boolean).join(" ");
}

function showTests(visible) {
  $("tests").hidden = !visible;
  const toggle = $("toggle-tests");
  if (!toggle) return;
  toggle.setAttribute("aria-expanded", String(visible));
  toggle.textContent = visible ? "Hide the tests" : `Show all ${tiles.size} tests`;
}

function finish(message) {
  clearTimeout(run.timer);
  const finished = run;
  const findings = [...run.findings.values()].filter((finding) => finding.status !== "inconclusive")
    .sort((a, b) => a.status.localeCompare(b.status));
  const ended = !["lost", "failed"].includes(message.status);
  const counts = countStates();
  const rows = ended ? resultRows(message.score, findings) : [];
  const { calls = 0, failures = 0, problem } = message.llm ?? {};

  say(headline(message, findings, counts), ended ? resultLine(counts, rows.length) : "");
  $("tally").textContent = [
    `${counts.pass} passed`, counts.fail && `${counts.fail} broke the contract`, counts.unsure && `${counts.unsure} gave no verdict`,
    counts.skipped && `${counts.skipped} skipped`,
  ].filter(Boolean).join(", ") + `. Select a tile to see its request and response.${calls ? ` Gemini was called ${plural(calls, "time")}.` : ""}`;
  $("tally").hidden = !ended;

  const parts = [];
  if (rows.length) parts.push(el("ul", { className: "findings" }, ...rows.map(findingRow)));
  if (failures) {
    parts.push(el("p", { className: "hint" },
      `${problem} ${failures} of ${calls} Gemini calls failed, and the agent carried on with its fixed checks.`));
  }
  if (ended) {
    const report = el("button", { type: "button", className: "secondary" }, "Read the report");
    report.addEventListener("click", () => showReport(finished.id));
    const toggle = el("button", { type: "button", className: "link", id: "toggle-tests" });
    toggle.setAttribute("aria-controls", "tests");
    toggle.addEventListener("click", () => showTests($("tests").hidden));
    parts.push(el("div", { className: "after" }, report, toggle));
  }
  $("result").replaceChildren(...parts);
  $("result").hidden = !parts.length;
  showTests(!ended);
  run = null;
  setRunning(false);
  if (!small.matches) $("stage").scrollTop = 0;
  else $("status").scrollIntoView();
  $("headline").focus({ preventScroll: true });
  tour.runFinished(ended);
}

// ---------- Tour ----------

const keyLink = () => el("a", { href: "https://aistudio.google.com/apikey", target: "_blank", rel: "noopener" }, "Get a free one");
const hasKey = () => $("key").value.trim().length >= 20;

const KEY_STEP = {
  target: "step-key", title: "Add your Gemini key", focus: "key", ready: hasKey, later: true,
  text: () => ["The agent thinks with Google's Gemini, using your key. ", keyLink(), ", or add it when you start."],
};
const START_STEP = {
  target: "start", title: () => (hasKey() ? "Start the inspection" : "Start whenever you're ready"), next: "Got it",
  text: () => [hasKey() ? "Press the pink button and watch the tiles." : "Add your key, press the pink button and watch the tiles. The tour picks up from there."],
};
const WATCH_STEP = {
  target: "wall", side: "left", title: "Now watch", next: "Keep watching", id: "watch",
  text: ["Tiles brighten when the API keeps its contract and glow pink when it doesn't. A + marks an extra test the agent added to dig deeper."],
};
const RESULT_STEP = {
  target: "result", side: "left", title: "Here is what it found", next: "Finish", id: "result",
  text: ["Select a row to see what went wrong, with a command that proves it. The report has the full story."],
};
const TOURS = {
  demo: [
    { target: "step-bugs", title: "Hide a bug", text: ["Pick one or more. The agent isn't told which."], ready: () => all("#bugs input:checked").length },
    KEY_STEP, START_STEP, WATCH_STEP, RESULT_STEP,
  ],
  custom: [
    { target: "step-contract", title: "Add your contract", text: ["Any OpenAPI 3 file works. The agent turns it into tests you can look through before anything runs."], ready: () => custom },
    { target: "step-address", title: "Point to the running API", text: ["This is where the requests go. The agent only reads data unless you allow more."], ready: () => $("address").value.trim(), focus: "address" },
    KEY_STEP, START_STEP, WATCH_STEP, RESULT_STEP,
  ],
};

const tour = {
  index: -1, // the step on screen, or -1
  active: false, // stays true while the tour waits for the visitor or for a run
  steps: [],

  begin() {
    this.steps = TOURS[mode];
    this.active = true;
    this.show(run ? this.find("watch") : 0);
  },

  find(id) { return this.steps.findIndex((step) => step.id === id); },

  show(index) {
    const opening = this.index < 0;
    const step = this.steps[index];
    this.index = index;
    const fill = () => {
      if (this.index !== index) return;
      $("coach-title").textContent = typeof step.title === "function" ? step.title() : step.title;
      $("coach-text").replaceChildren(...(typeof step.text === "function" ? step.text() : step.text));
      $("coach-next").textContent = step.next ?? "Next";
      $("coach-later").hidden = !step.later;
      $("coach-close").hidden = step.id === "result";
      $("coach-body").classList.remove("swap");
      this.refresh();
      this.place();
    };
    $("coach-progress").replaceChildren(...this.steps.map((_, i) =>
      el("i", { className: i < index ? "past" : i === index ? "now" : "" })));
    $(step.target).scrollIntoView({ block: small.matches ? "start" : "nearest" });
    if (opening) {
      document.body.classList.add("instant"); // appear in place instead of flying in from the corner
      fill();
      requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.remove("instant")));
    } else {
      $("coach-body").classList.add("swap");
      this.place();
      setTimeout(fill, 160);
    }
    $("coach").inert = false;
    document.body.classList.add("touring");
    $(step.focus ?? "coach").focus({ preventScroll: true });
  },

  refresh() {
    if (this.index < 0) return;
    const { ready } = this.steps[this.index];
    $("coach-next").disabled = Boolean(ready && !ready());
    if (this.steps[this.index].later) $("coach-later").hidden = hasKey();
  },

  place() {
    if (this.index < 0) return;
    const { target, side } = this.steps[this.index];
    const r = $(target).getBoundingClientRect();
    const pad = 10;
    const top = Math.max(r.top - pad, 6);
    const bottom = Math.min(r.bottom + pad, innerHeight - 6);
    const spot = $("spot").style;
    spot.transform = `translate(${Math.max(r.left - pad, 4)}px, ${top}px)`;
    spot.width = `${Math.min(r.width + pad * 2, innerWidth - 8)}px`;
    spot.height = `${Math.max(bottom - top, 0)}px`;
    const { offsetWidth: w, offsetHeight: h } = $("coach");
    let x = side === "left" ? r.left - w - 28 : r.right + 28;
    let y = Math.min(Math.max(top, 14), innerHeight - h - 14);
    if (small.matches) { x = 12; y = innerHeight - h - 12; }
    $("coach").style.transform = `translate(${Math.max(x, 12)}px, ${y}px)`;
  },

  hide() {
    this.index = -1;
    $("coach").inert = true;
    document.body.classList.remove("touring");
  },

  end() {
    this.active = false;
    this.hide();
  },

  next() {
    const step = this.steps[this.index];
    if (step === START_STEP) {
      this.hide(); // comes back when a run starts
      $(hasKey() ? "start" : "key").focus();
    } else if (step.id === "watch") this.hide(); // comes back with the result
    else if (step.id === "result") this.end();
    else this.show(this.index + 1);
  },

  problem(field) {
    const index = this.steps.findIndex((step) => step.target === `step-${field}`);
    if (!this.active || this.index < 0) return;
    if (index >= 0) this.show(index); else this.hide();
  },
  runStarted() { if (this.active) this.show(this.find("watch")); },
  runFinished(ended) {
    if (!this.active) return;
    if (ended && $("result").childElementCount) this.show(this.find("result")); else this.end();
  },
};

// ---------- Welcome ----------

function buildBoard() {
  const columns = small.matches ? 11 : 17;
  const rows = 7;
  const bug = columns * 3 + Math.floor(columns * 0.62);
  $("board").replaceChildren(...Array.from({ length: columns * rows }, (_, index) => {
    const cell = el("i", { className: index === bug ? "bug-cell" : "" });
    const x = index % columns;
    const y = Math.floor(index / columns);
    cell.style.animationDelay = `${250 + x * 75 + ((y * 37 + x * 13) % 5) * 45}ms`;
    return cell;
  }));
}

function openWelcome() {
  if ($("welcome").open) return;
  buildBoard();
  $("welcome").showModal();
}

function leaveWelcome() {
  if (!$("welcome").open) return Promise.resolve();
  $("welcome").classList.add("leaving");
  return new Promise((resolve) => {
    setTimeout(() => {
      $("welcome").classList.remove("leaving");
      if (location.pathname !== "/") $("welcome").close(); // somebody can go back while it fades
      resolve();
    }, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 420);
  });
}

// ---------- Pages ----------

const PATHS = { demo: "/demo", custom: "/live" };
const TITLES = { "/": "API Testing Agent", "/demo": "Demo | API Testing Agent", "/live": "Your API | API Testing Agent" };
let ready; // resolves to whether the page's settings could be loaded

/** Show the page that the address names. A run in progress keeps its page, and the landing can cover it. */
async function showPage() {
  if (run && location.pathname !== "/") history.replaceState(null, "", PATHS[run.mode]);
  const path = location.pathname;
  document.title = TITLES[path];
  if ($("dialog").open) $("dialog").close();
  if (path === "/") {
    tour.end();
    openWelcome();
    return;
  }
  const next = path === PATHS.custom ? "custom" : "demo";
  if (await ready && next !== mode && path === location.pathname) setMode(next);
  await leaveWelcome();
}

async function goTo(path, withTour = false) {
  if (path !== location.pathname) history.pushState(null, "", path);
  await showPage();
  if (withTour && await ready && location.pathname !== "/") tour.begin();
}

function followLink(event) {
  const link = event.target.closest("a[data-page]");
  if (!link || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (link.getAttribute("aria-disabled") !== "true") goTo(link.pathname, "tour" in link.dataset);
}

// ---------- Setup ----------

function setMode(next) {
  if (run) return;
  mode = next;
  tour.end();
  clearErrors();
  all(".modes a").forEach((link) => {
    if (link.pathname === PATHS[mode]) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  all("[data-panel]").forEach((panel) => { panel.hidden = panel.dataset.panel !== mode; });
  $("result").hidden = true;
  say(...INTRO[mode]);
  showCustom(); // replaces the introduction if a contract is loaded
  resetWall();
}

function pasteContract() {
  const text = el("textarea", { spellcheck: false, placeholder: "openapi: 3.0.3" });
  text.setAttribute("aria-label", "OpenAPI text");
  const use = el("button", { type: "button", className: "primary" }, "Use this contract");
  use.addEventListener("click", () => {
    if (!text.value.trim()) return text.focus();
    $("dialog").close();
    loadContract(text.value, "pasted");
  });
  openDialog("Paste your OpenAPI contract", text, use);
  text.focus();
}

async function readFile(file) {
  if (!file) return;
  if (file.size > config.max_bytes) showError("contract", "This file is too large. The limit is 2 MB.");
  else await loadContract(await file.text(), file.name);
}

async function loadSettings() {
  try {
    const response = await fetch("/web/config");
    if (!response.ok) throw new Error();
    config = await response.json();
  } catch {
    say("The page couldn't be loaded", "Reload it to try again.");
    $("start").disabled = true;
    return false;
  }
  $("reviews").textContent = config.reviews;
  $("bugs").append(...config.demo.bugs.map((bug) => el("label", { className: "bug" },
    el("input", { type: "checkbox", value: bug.id }), el("span", {}, el("b", {}, bug.title), el("small", {}, bug.contract)))));
  return true;
}

function init() {
  $("setup").addEventListener("submit", (event) => { event.preventDefault(); if (!run && !$("start").disabled) start(); });
  $("setup").addEventListener("input", (event) => {
    event.target.removeAttribute("aria-invalid");
    const field = event.target.closest(".field, fieldset, #custom-details")?.querySelector(".error");
    if (field) field.hidden = true;
    tour.refresh();
  });
  for (const id of ["token", "mutating", "examples"]) $(id).addEventListener("change", refreshPreview);

  $("file").addEventListener("change", async () => { await readFile($("file").files[0]); $("file").value = ""; });
  for (const type of ["dragover", "dragleave", "drop"]) {
    $("drop").addEventListener(type, (event) => {
      event.preventDefault();
      $("drop").classList.toggle("over", type === "dragover");
      if (type === "drop" && !run) readFile(event.dataTransfer.files[0]);
    });
  }
  $("open-paste").addEventListener("click", pasteContract);
  $("open-contract").addEventListener("click", () => showText("The restaurant API's contract", "/web/demo-contract"));

  $("stop").addEventListener("click", async () => {
    $("stop").disabled = true;
    run.fast = true;
    // 409 means that it has just finished by itself, which the page is about to show anyway
    await fetch(`/runs/${run.id}`, { method: "DELETE" }).catch(() => { $("stop").disabled = false; });
  });
  $("skip").addEventListener("click", () => { run.fast = true; $("skip").hidden = true; });
  $("dialog-close").addEventListener("click", () => $("dialog").close());
  $("dialog").addEventListener("click", (event) => { if (event.target === $("dialog")) $("dialog").close(); });

  $("open-tour").addEventListener("click", () => tour.begin());
  document.addEventListener("click", followLink);
  addEventListener("popstate", showPage);
  $("welcome").addEventListener("cancel", (event) => { event.preventDefault(); goTo(PATHS[mode] ?? "/demo"); });
  $("coach-next").addEventListener("click", () => tour.next());
  $("coach-later").addEventListener("click", () => { $("key").value = ""; tour.show(tour.index + 1); });
  $("coach-close").addEventListener("click", () => tour.end());
  addEventListener("keydown", (event) => { if (event.key === "Escape" && tour.index >= 0 && !$("dialog").open) tour.end(); });
  for (const type of ["resize", "scroll"]) addEventListener(type, () => tour.place(), { passive: true, capture: true });

  ready = loadSettings();
  document.fonts.ready.then(showPage).then(() => document.body.classList.add("ready"));
}

init();
