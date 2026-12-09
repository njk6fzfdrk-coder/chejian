import type { NextApiRequest, NextApiResponse } from 'next'
import { getJob, health, pool, readFileBytes, submit, writeFileBytes } from '../../../../infrastructure/b0/store.mjs'

export const config = { api: { bodyParser: false, responseLimit: false } }
class InputError extends Error {}
async function body(req: NextApiRequest, limit: number) {
  const parts: Buffer[] = []
  let size = 0
  for await (const part of req) {
    size += part.length
    if (size > limit) throw new InputError('body too large')
    parts.push(Buffer.from(part))
  }
  return Buffer.concat(parts)
}
async function object(req: NextApiRequest) {
  let value
  try { value = JSON.parse((await body(req, 128 * 1024)).toString('utf8')) }
  catch { throw new InputError('invalid JSON object') }
  if (!value || Array.isArray(value) || typeof value !== 'object') throw new InputError('expected object')
  return value
}

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  res.setHeader('Cache-Control', 'no-store')
  const parts = req.query.path
  if (!Array.isArray(parts) || parts.length > 2) return res.status(404).end()
  const [name, id] = parts
  try {
    if (req.method === 'GET' && name === 'health' && !id) return res.json(await health())
    if (req.method === 'POST' && !id) {
      if (name === 'files') return res.status(201).json(await writeFileBytes(await body(req, 8 * 1024 * 1024)))
      if (name === 'records') {
        const data = await object(req)
        const r = await pool.query('INSERT INTO b0.records(body) VALUES ($1::jsonb) RETURNING id', [JSON.stringify(data)])
        return res.status(201).json(r.rows[0])
      }
      if (name === 'jobs') {
        const { kind, key, nonce, sleep_s } = await object(req)
        if (!['echo','sleep','fail','effect_then_sleep'].includes(kind) ||
            typeof key !== 'string' || !key.length || Buffer.byteLength(key) > 512 ||
            typeof nonce !== 'string' || !/^[0-9a-f]{32}$/i.test(nonce) ||
            !Number.isInteger(sleep_s) || sleep_s < 0 || sleep_s > 110)
          throw new InputError('invalid probe parameters')
        const job_id = await submit({ kind, key, nonce, sleep_s })
        return res.status(201).json({ job_id })
      }
    }
    if (req.method === 'GET' && id) {
      if (name === 'files') {
        const data = await readFileBytes(id)
        if (data) { res.setHeader('Content-Type', 'application/octet-stream'); return res.send(data) }
      }
      if (/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) {
        if (name === 'records') {
          const r = await pool.query('SELECT body FROM b0.records WHERE id=$1', [id])
          if (r.rowCount) return res.json(r.rows[0].body)
        }
        if (name === 'jobs') {
          const job = await getJob(id)
          if (job) return res.json(job)
        }
      }
    }
    return res.status(404).json({ error: 'not found' })
  } catch (err) {
    if (err instanceof InputError) return res.status(400).json({ error: err.message })
    console.error('probe request failed', err instanceof Error ? err.name : 'error')
    return res.status(503).json({ error: 'storage or queue unavailable' })
  }
}
