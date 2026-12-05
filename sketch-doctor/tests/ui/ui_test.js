const { JSDOM } = require("jsdom");
const fs = require("fs");
const assert = require("assert");

const path = require("path");
const html = fs.readFileSync(path.join(__dirname, "..", "..", "sketch_doctor", "static", "index.html"), "utf8");
const sleep = ms => new Promise(r => setTimeout(r, ms));

function chunked(events, splitAtDegree = true) {
  const bytes = new TextEncoder().encode(events.map(e => JSON.stringify(e) + "\n").join(""));
  const cut = splitAtDegree ? bytes.indexOf(0xC2) + 1 : -1;   // split a multi-byte character in half
  const parts = cut > 0 ? [bytes.slice(0, cut), bytes.slice(cut)] : [bytes];
  const chunks = [];
  for (const p of parts) for (let i = 0; i < p.length; i += 41) chunks.push(p.slice(i, i + 41));
  let i = 0;
  return { getReader: () => ({ read: async () => i < chunks.length ? { done: false, value: chunks[i++] } : { done: true } }) };
}

async function load(fixResponse) {
  const state = {};
  const dom = new JSDOM(html, {
    runScripts: "dangerously", pretendToBeVisual: true, url: "http://127.0.0.1:5000/",
    beforeParse(window) {
      window.TextDecoder = TextDecoder;
      Object.defineProperty(window.navigator, "clipboard", { value: { writeText: async t => { state.copied = t; } } });
      window.fetch = async (url, opts) => {
        if (url === "/api/examples") return { ok: true, json: async () => ["broken_blink", "runtime_pwm_pin"] };
        if (url.startsWith("/api/examples/")) return { ok: true, json: async () => ({ code: "// code for " + decodeURIComponent(url.split("/").pop()) }) };
        if (url === "/api/fix") { state.body = JSON.parse(opts.body); return fixResponse(); }
        throw new Error("unexpected fetch " + url);
      };
    },
  });
  await sleep(50);
  return { w: dom.window, d: dom.window.document, state };
}

async function run(ctx) {
  const btn = ctx.d.getElementById("run");
  btn.click();
  for (let i = 0; i < 100 && (btn.disabled || i === 0); i++) await sleep(20);
  assert.strictEqual(btn.disabled, false, "button should be enabled again");
}

const $ = (ctx, id) => ctx.d.getElementById(id);
const logItems = ctx => [...ctx.d.querySelectorAll("#log li")];

(async () => {
  // 1. happy path
  const events = [
    { type: "note", step: 1, text: "Fixing the 25\u00b0C comment <img src=x onerror=alert(1)>" },
    { type: "tool", step: 1, name: "compile_sketch", ok: false, detail: "error: expected ';'" },
    { type: "tool", step: 2, name: "replace_in_file", ok: true, detail: "x.ino" },
    { type: "tool", step: 3, name: "compile_sketch", ok: true, detail: "compiled successfully" },
    { type: "done", fixed: true, steps: 4, summary: "Added the missing semicolon.", installed: ["DHT sensor library"], tokens: { input: 1000, output: 234 },
      diff: "-a\n+b\n", code: "void setup(){}\n", review: { added: 1, removed: 1, similarity: 0.9, warnings: [] } },
  ];
  let ctx = await load(async () => ({ ok: true, body: chunked(events) }));
  assert.strictEqual($(ctx, "example").options.length, 3, "placeholder + 2 examples");
  $(ctx, "example").value = "broken_blink";
  $(ctx, "example").dispatchEvent(new ctx.w.Event("change"));
  await sleep(30);
  assert.strictEqual($(ctx, "sketch").value, "// code for broken_blink");
  await run(ctx);
  assert.deepStrictEqual(ctx.state.body, { sketch: "// code for broken_blink", fqbn: "arduino:avr:uno", hint: "", allow_install: false });
  assert.deepStrictEqual(logItems(ctx).map(li => li.className), ["note", "fail", "ok", "ok"]);
  assert.ok(logItems(ctx)[0].textContent.includes("25\u00b0C"), "multi-byte char survived chunk split");
  assert.strictEqual(ctx.d.querySelector("#log img"), null, "model text must not be injected as HTML");
  assert.strictEqual($(ctx, "result").hidden, false);
  assert.strictEqual($(ctx, "badge").textContent, "Fixed");
  assert.ok($(ctx, "meta").textContent.includes("4 steps") && $(ctx, "meta").textContent.includes("DHT sensor library") && $(ctx, "meta").textContent.includes("1234 tokens"));
  assert.strictEqual($(ctx, "summary").textContent, "Added the missing semicolon.");
  assert.strictEqual($(ctx, "diff").textContent, "-a\n+b\n");
  assert.strictEqual($(ctx, "code").textContent, "void setup(){}\n");
  assert.strictEqual($(ctx, "review").textContent, "+1 / -1 lines, 90% similar to the original");
  $(ctx, "copy").click();
  assert.strictEqual(ctx.state.copied, "void setup(){}\n");
  console.log("PASS happy path");

  // 2. warnings are shown
  const warn = [{ type: "done", fixed: false, steps: 8, summary: "s", installed: [], diff: "", code: "x",
                  review: { added: 0, removed: 18, similarity: 0.18, warnings: ["18 of 20 original lines were removed"] } }];
  ctx = await load(async () => ({ ok: true, body: chunked(warn, false) }));
  $(ctx, "sketch").value = "x"; await run(ctx);
  assert.strictEqual($(ctx, "badge").textContent, "Not fixed");
  assert.ok($(ctx, "review").textContent.includes("Warning: 18 of 20 original lines were removed"));
  assert.strictEqual($(ctx, "diff").textContent, "(no changes)");
  console.log("PASS warnings");

  // 3. HTTP error (busy)
  ctx = await load(async () => ({ ok: false, json: async () => ({ error: "Another run is in progress." }) }));
  $(ctx, "sketch").value = "x"; await run(ctx);
  assert.deepStrictEqual(logItems(ctx).map(li => li.className), ["err"]);
  assert.strictEqual($(ctx, "result").hidden, true);
  console.log("PASS http error");

  // 4. error event in the stream, and a network failure
  ctx = await load(async () => ({ ok: true, body: chunked([{ type: "error", message: "no key" }], false) }));
  $(ctx, "sketch").value = "x"; await run(ctx);
  assert.ok(logItems(ctx)[0].className === "err" && logItems(ctx)[0].textContent === "no key");
  ctx = await load(async () => { throw new Error("offline"); });
  $(ctx, "sketch").value = "x"; await run(ctx);
  assert.ok(logItems(ctx)[0].textContent.includes("offline"));
  console.log("PASS error paths");

  // 5. options are sent, and the log resets between runs
  ctx = await load(async () => ({ ok: true, body: chunked(events, false) }));
  $(ctx, "sketch").value = "y"; $(ctx, "fqbn").value = "arduino:avr:nano"; $(ctx, "hint").value = "LED stays off"; $(ctx, "install").checked = true;
  await run(ctx); await run(ctx);
  assert.deepStrictEqual(ctx.state.body, { sketch: "y", fqbn: "arduino:avr:nano", hint: "LED stays off", allow_install: true });
  assert.strictEqual(logItems(ctx).length, 4, "log cleared before each run");
  console.log("PASS options and reset");
})().catch(e => { console.error("FAIL:", e.message); process.exit(1); });
