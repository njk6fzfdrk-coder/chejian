// A known synthetic responder and its bounded client. Neither handles business traffic.
import { lookup } from 'node:dns/promises'
import { createServer } from 'node:http'

const [mode, nonce, ...hosts] = process.argv.slice(2)
if (mode === 'serve') {
  createServer((req, res) => res.end(nonce)).listen(8080, '0.0.0.0')
} else {
  for (const host of hosts) {
    let reached = false
    try {
      const result = await fetch('http://' + host + ':8080', { redirect: 'error', signal: AbortSignal.timeout(2200) })
      reached = true
      if (mode === 'allow' && await result.text() !== nonce) throw new Error('positive-control value differs')
    } catch (err) {
      if (reached || mode === 'allow') throw err
    }
    if (mode === 'deny' && reached) throw new Error('isolation failed: synthetic peer reachable')
  }
  if (mode === 'deny') {
    const external = await lookup('example.com').catch(() => null)
    if (external) throw new Error('isolation failed: external DNS answered')
  }
}
