import Head from 'next/head'
import { health, recentJobs } from '../../../infrastructure/b0/store.mjs'

type Job = { id: string; key: string; state: string; attempts: number }
type Status = Awaited<ReturnType<typeof health>>
type Props = { status: Status; jobs: Job[]; readable: boolean; time: string }
const labels: Record<string, string> = { pending: '排队中', active: '执行中', retry: '待重试', completed: '已完成', failed: '已失败', cancelled: '已取消' }

export async function getServerSideProps() {
  const status = await health()
  let jobs: Job[] = [], readable = false
  if (status.queue.ok) {
    try { jobs = await recentJobs(); readable = true } catch { /* Render the service state during recovery. */ }
  }
  return { props: { status, jobs, readable, time: new Date().toISOString() } }
}

export default function StatusPage({ status, jobs, readable, time }: Props) {
  return <main><Head><title>B0 运行状态</title><meta name="viewport" content="width=device-width, initial-scale=1" /></Head>
    <header><h1>B0 运行状态</h1><p>采样时间 <time>{time}</time></p></header>
    <section aria-label="服务状态"><span>数据库 <b>{status.db.ok ? '在线' : '离线'}</b></span>
      <span>队列 <b>{status.queue.ok ? '就绪' : '不可用'}</b></span>
      <span data-b0-worker-state={status.worker.ok ? 'up' : 'down'}>后台任务进程 <b>{status.worker.ok ? '在线' : '离线'}</b></span></section>
    <h2>最近的模拟任务</h2>
    {jobs.length ? <table><thead><tr><th>任务标识</th><th>状态</th><th>尝试次数</th></tr></thead>
      <tbody>{jobs.map(job => <tr key={job.id} data-b0-job-key={job.key} data-b0-job-state={job.state}>
        <td>{job.key}</td><td>{labels[job.state] || job.state}</td><td>{job.attempts}</td></tr>)}</tbody></table>
      : <p>{readable ? '尚无模拟任务。' : '当前无法读取任务。'}</p>}
    <style>{'body{margin:0;background:#f7f8f5;color:#20352e;font-family:system-ui,sans-serif}main{max-width:54rem;margin:6vh auto;padding:0 1.3rem 3rem}h1{font-size:2rem}p,time{color:#485a51}section{display:flex;flex-wrap:wrap;gap:1.5rem;padding:1rem 0;border-block:1px solid #b8c7bb}b{color:#294d3d}table{border-collapse:collapse;width:100%;text-align:left}td,th{padding:.65rem .4rem;border-bottom:1px solid #cbd3cd;overflow-wrap:anywhere}h2{font-size:1.2rem;margin-top:2rem}time,td{font-variant-numeric:tabular-nums}'}</style>
  </main>
}
