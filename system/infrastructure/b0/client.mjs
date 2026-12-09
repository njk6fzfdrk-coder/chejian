// This client runs inside the API container and uses the same HTTP routes as a browser.
const [method, route] = process.argv.slice(2)
const chunks = []
for await (const part of process.stdin) chunks.push(part)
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
