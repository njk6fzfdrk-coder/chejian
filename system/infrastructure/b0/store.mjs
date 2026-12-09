import { createHash, randomUUID } from 'node:crypto'
import { open, readFile, rename, unlink } from 'node:fs/promises'
import path from 'node:path'
import { Pool } from 'pg'
import { PgBoss } from 'pg-boss'

export const queueName = 'b0-probe'
const connectionString = process.env.DATABASE_URL
export const pool = new Pool({ connectionString, max: 4, connectionTimeoutMillis: 2500, query_timeout: 4000 })
pool.on('error', err => console.error('postgres', err.code || err.name))
export const fileRoot = '/b0-files'

export function newBoss(options = {}) {
  const boss = new PgBoss({
    connectionString, max: 4, schedule: false, superviseIntervalSeconds: 2,
    maintenanceIntervalSeconds: 3, monitorIntervalSeconds: 3, ...options
  })
  boss.on('error', err => console.error('queue', err.code || err.message))
  return boss
}

let sender
export async function submit(data) {
  if (!sender) {
    sender = newBoss({ supervise: false, migrate: false }).start().catch(err => {
      sender = undefined
      throw err
    })
  }
  return (await sender).send(queueName, data)
}

export async function health() {
  const result = { db: { ok: false }, queue: { ok: false }, worker: { ok: false, last_seen: null } }
  try {
    await pool.query('SELECT 1')
    result.db.ok = true
    const q = await pool.query('SELECT 1 FROM pgboss.queue WHERE name = $1', [queueName])
    result.queue.ok = q.rowCount === 1
    const beat = await pool.query(`SELECT seen_at, seen_at > clock_timestamp() - interval '15 seconds' AS alive
      FROM b0.worker_heartbeat WHERE singleton`)
    if (beat.rows.length) {
      const row = beat.rows[0]
      result.worker = { ok: row.alive, last_seen: row.seen_at.toISOString() }
    }
  } catch (err) {
    console.error('health', err.code || err.name)
  }
  return result
}

const jobColumns = `id, data->>'key' AS key, CASE WHEN state='created' THEN 'pending' ELSE state::text END AS state,
  CASE WHEN started_on IS NULL THEN 0 ELSE retry_count + 1 END AS attempts,
  CASE WHEN state='completed' THEN output END AS output,
  CASE WHEN state IN ('retry','failed') THEN output->>'message' END AS error`

export async function getJob(id) {
  const result = await pool.query(`SELECT ${jobColumns} FROM pgboss.job WHERE name=$1 AND id=$2`, [queueName, id])
  return result.rows[0]
}

export async function recentJobs() {
  const result = await pool.query(`SELECT ${jobColumns} FROM pgboss.job WHERE name=$1
    ORDER BY created_on DESC, id DESC LIMIT 100`, [queueName])
  return result.rows
}

export async function writeFileBytes(bytes) {
  const ref = createHash('sha256').update(bytes).digest('hex')
  const temp = path.join(fileRoot, '.pending-' + randomUUID())
  const file = await open(temp, 'wx', 0o600)
  try {
    try {
      await file.writeFile(bytes)
      await file.sync()
    } finally { await file.close() }
    await rename(temp, path.join(fileRoot, ref))
    const dir = await open(fileRoot, 'r')
    try { await dir.sync() } finally { await dir.close() }
    return { ref, sha256: ref }
  } finally {
    await unlink(temp).catch(err => { if (err.code !== 'ENOENT') throw err })
  }
}

export async function readFileBytes(ref) {
  if (!/^[a-f0-9]{64}$/.test(ref)) return null
  try { return await readFile(path.join(fileRoot, ref)) }
  catch (err) { if (err.code === 'ENOENT') return null; throw err }
}
