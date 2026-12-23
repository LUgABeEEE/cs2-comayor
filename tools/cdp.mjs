// Minimal Gameface CDP client (no external deps; Node 22+ global WebSocket/fetch).
// Pattern borrowed from AIRI Mayor's docs/ops/scripts/2026-08-07-gameface-cdp
// (Apache-2.0), rewritten to use Node's built-in WebSocket.
//   node cdp.mjs list
//   node cdp.mjs eval <expression>
//   node cdp.mjs file <path-to-js-expression>
import fs from "node:fs"

const ENDPOINT = process.env.CDP_ENDPOINT || "http://127.0.0.1:9444"
const TIMEOUT_MS = Number(process.env.CDP_TIMEOUT_MS || 15000)
const [, , cmd, arg] = process.argv

function getJson(url) {
  return new Promise((resolve, reject) => {
    const req = (globalThis.fetch ? null : null)
    fetch(url).then(r => r.json()).then(resolve, reject)
  })
}

if (cmd === "list" || !cmd) {
  try {
    const pages = await getJson(`${ENDPOINT}/json/list`)
    console.log(JSON.stringify(pages, null, 2))
  } catch (e) {
    console.error("CDP discovery failed:", e.cause?.message || e.message)
    process.exit(2)
  }
  process.exit(0)
}

let expression
if (cmd === "file" && arg) {
  expression = fs.readFileSync(arg, "utf8")
} else if (cmd === "eval" && arg) {
  expression = arg
} else {
  console.error("usage: node cdp.mjs list | eval <expr> | file <path>")
  process.exit(1)
}

let pages
try {
  pages = await getJson(`${ENDPOINT}/json/list`)
} catch (e) {
  console.error("CDP discovery failed (is the game running with -uiDeveloperMode?):", e.cause?.message || e.message)
  process.exit(2)
}
const page = pages.find(p => p.webSocketDebuggerUrl) || pages[0]
if (!page?.webSocketDebuggerUrl) {
  console.error("No Gameface page with webSocketDebuggerUrl on", ENDPOINT, JSON.stringify(pages).slice(0, 400))
  process.exit(2)
}

const ws = new WebSocket(page.webSocketDebuggerUrl)
const pending = new Map()
let nextId = 0
const timer = setTimeout(() => { console.error("TIMEOUT"); try { ws.close() } catch {} ; process.exit(3) }, TIMEOUT_MS)

ws.addEventListener("message", (ev) => {
  let msg
  try { msg = JSON.parse(String(ev.data)) } catch { return }
  const p = pending.get(msg.id)
  if (!p) return
  pending.delete(msg.id)
  p.resolve(msg)
})
ws.addEventListener("error", (ev) => {
  console.error("WebSocket error:", ev.message || ev.error || "unknown")
  process.exit(4)
})
await new Promise((resolve, reject) => {
  ws.addEventListener("open", resolve, { once: true })
  ws.addEventListener("error", reject, { once: true })
})

function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nextId
    const t = setTimeout(() => { pending.delete(id); reject(new Error(`timeout ${method}`)) }, TIMEOUT_MS)
    pending.set(id, { resolve: (m) => { clearTimeout(t); resolve(m) } })
    ws.send(JSON.stringify({ id, method, params }))
  })
}

try {
  const msg = await send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
    silent: true,
  })
  clearTimeout(timer)
  const r = msg.result
  if (msg.error) {
    console.error("CDP error:", JSON.stringify(msg.error))
    process.exit(5)
  }
  if (r?.exceptionDetails) {
    console.error("JS exception:", JSON.stringify(r.exceptionDetails, null, 2).slice(0, 2000))
    process.exit(6)
  }
  const v = r?.result?.value
  console.log(typeof v === "string" ? v : JSON.stringify(v, null, 2))
} catch (e) {
  console.error("eval failed:", e.message)
  process.exit(7)
} finally {
  try { ws.close(1000) } catch {}
  setTimeout(() => process.exit(0), 150)
}
