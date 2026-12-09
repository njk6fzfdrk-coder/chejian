import { cp, mkdtemp, mkdir, readFile, rm } from 'node:fs/promises'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const work = await mkdtemp(join(tmpdir(), 'b0-lock-'))
const ext = join(work, 'sample')
function npm(args) {
  const r = spawnSync('npm', [...args, '--offline', '--package-lock-only', '--ignore-scripts', '--no-audit', '--no-fund'],
    { cwd: ext, env: { PATH: process.env.PATH, HOME: work }, encoding: 'utf8' })
  if (r.status !== 0) throw new Error(r.stderr || 'npm failed')
}
try {
  await cp('tests/b0/extensions/sample-synthetic', ext, { recursive: true })
  await mkdir(join(ext, 'vendor'))
  await cp('tests/b0/fixtures/local-dependency', join(ext, 'vendor/leaf'), { recursive: true })
  npm(['install'])
  const before = join(work, 'before.json'), lock = join(ext, 'package-lock.json')
  await cp(lock, before)
  npm(['install', '--save-exact', './vendor/leaf'])
  const result = spawnSync('diff', ['-u', before, lock], { encoding: 'utf8' })
  if (result.status !== 1) throw new Error('expected a lockfile change')
  const locked = JSON.parse(await readFile(lock, 'utf8'))
  if (!locked.packages['node_modules/synthetic-leaf'] || !locked.packages['vendor/leaf'])
    throw new Error('local dependency missing from lock')
  console.log(JSON.stringify({ npm_rc: 0, diff_rc: result.status, lock_diff: result.stdout }))
} finally { await rm(work, { recursive: true, force: true }) }
