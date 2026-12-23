// Set the CS2 gameplay camera and grab a screenshot before the controller drifts.
// Spams /camera/set while the screenshot request is in flight.
//   node camshot.mjs <outfile> <x> <z> <angleX> <angleY> <zoom> [view] [width]
const [, , out, x, z, angleX, angleY, zoom, view, widthArg] = process.argv
if (!out) { console.error("usage: node camshot.mjs out x z angleX angleY zoom [view] [width]"); process.exit(1) }
const width = widthArg || "1600"
const setUrl = `http://127.0.0.1:8642/camera/set?x=${x}&z=${z}&angleX=${angleX}&angleY=${angleY}&zoom=${zoom}`
let shotUrl = `http://127.0.0.1:8642/screenshot?width=${width}`
if (view && view !== "normal" && view !== "none") shotUrl += `&view=${encodeURIComponent(view)}`
else shotUrl += `&clean=true`
let running = true
let count = 0
async function spam() {
  while (running) {
    try { await fetch(setUrl, { method: "POST" }); count++ } catch {}
    await new Promise(r => setTimeout(r, 15))
  }
}
const loop = spam()
await new Promise(r => setTimeout(r, 250))
const res = await fetch(shotUrl)
if (!res.ok) { console.error("screenshot HTTP", res.status, await res.text().catch(() => "")); running = false; await loop; process.exit(2) }
const buf = Buffer.from(await res.arrayBuffer())
running = false
await loop
const fs = await import("node:fs")
fs.writeFileSync(out, buf)
console.log(JSON.stringify({ out, bytes: buf.length, sets: count }))
