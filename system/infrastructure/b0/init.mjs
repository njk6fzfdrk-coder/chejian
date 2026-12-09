import { readFile } from 'node:fs/promises'
import { newBoss, pool, queueName } from './store.mjs'

const boss = newBoss({ supervise: false })
try {
  await pool.query(await readFile(new URL('./schema.sql', import.meta.url), 'utf8'))
  await boss.start()
  await boss.createQueue(queueName, {
    retryLimit: 2, retryDelay: 2, retryBackoff: false,
    heartbeatSeconds: 12, expireInSeconds: 120, deleteAfterSeconds: 604800
  })
} finally {
  await boss.stop()
  await pool.end()
}
