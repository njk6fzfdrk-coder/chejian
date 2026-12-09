import { createHash } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'
import { newBoss, pool, queueName } from '../../infrastructure/b0/store.mjs'

const boss = newBoss({ migrate: false })
await boss.start()
await boss.work(queueName, { pollingIntervalSeconds: 1, includeMetadata: true }, async ([job]) => {
  const { kind, key, nonce, sleep_s } = job.data
  const value = createHash('sha256').update(nonce + ':' + key).digest('hex')
  const sleep = () => delay(sleep_s * 1000, undefined, { signal: job.signal })
  if (kind === 'sleep') await sleep()
  await pool.query(`INSERT INTO b0.side_effects(job_id, attempt, key, kind, value)
    VALUES($1,$2,$3,$4,$5) ON CONFLICT(job_id, attempt) DO NOTHING`,
    [job.id, job.retryCount + 1, key, kind, kind === 'fail' ? null : value])
  if (kind === 'fail') throw new Error('B0-synthetic-failure')
  if (kind === 'effect_then_sleep') await sleep()
  return { value }
})

const beat = () => pool.query(`INSERT INTO b0.worker_heartbeat(singleton,seen_at) VALUES(true,clock_timestamp())
  ON CONFLICT(singleton) DO UPDATE SET seen_at=EXCLUDED.seen_at`)
await beat()
const timer = setInterval(() => beat().catch(err => console.error('heartbeat', err.code || err.name)), 2000)
async function stop() {
  clearInterval(timer)
  await boss.stop({ graceful: true, timeout: 4000 })
  await pool.end()
}
process.once('SIGTERM', stop)
process.once('SIGINT', stop)
