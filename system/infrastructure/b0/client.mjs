// This client runs inside the API container and uses the same HTTP routes as a browser.
const [method, route, sizeText] = process.argv.slice(2)
const size = Number(sizeText)
const chunks = []
let received = 0
if (method === 'POST' && size > 0) {
  for await (const part of process.stdin) {
    chunks.push(part)
    received += part.length
    if (received >= size) break
  }
}
if (received !== size) throw new Error('incomplete HTTP request body')
const url = new URL(route, 'http://127.0.0.1:3000')
if (url.origin !== 'http://127.0.0.1:3000') throw new Error('local requests only')
const response = await fetch(url, {
  method, redirect: 'error', signal: AbortSignal.timeout(8000),
  body: method === 'POST' ? Buffer.concat(chunks) : undefined
})
if (!response.ok) {
  console.error('HTTP', response.status, route, (await response.text()).slice(0, 160))
  process.exitCode = 1
} else {
  process.stdout.write(Buffer.from(await response.arrayBuffer()))
}
