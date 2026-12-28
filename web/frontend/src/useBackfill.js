import { useEffect, useState } from 'react'
import { api } from './api'

// 书架与图谱共用一个批量任务。空闲时不轮询，启动后即使任务瞬间完成也会查一次结果。
export default function useBackfill(kind) {
  const [caps, setCaps] = useState(null)
  const [pending, setPending] = useState(null)
  const [job, setJob] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [starting, setStarting] = useState(false)
  const [completed, setCompleted] = useState(0)

  useEffect(() => {
    let cancelled = false
    let timer
    const check = async () => {
      try {
        const c = await api.capabilities()
        if (cancelled) return
        setCaps(c)
        if (c.readonly) return
        let watching = attempt > 0
        const tick = async () => {
          try {
            const status = await api.backfillStatus()
            if (cancelled) return
            setJob(status)
            if (status.running) {
              watching = true
              timer = setTimeout(tick, 1500)
              return
            }
            if (watching && status.kind === kind) setCompleted(n => n + 1)
            const counts = await api.backfillPending()
            if (!cancelled) setPending(counts)
          } catch {
            if (!cancelled) setError('暂时无法读取任务状态')
          }
        }
        await tick()
      } catch {
        if (!cancelled) setError('暂时无法读取模型配置')
      }
    }
    check()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [kind, attempt])

  const retry = () => { setError(''); setAttempt(n => n + 1) }
  const start = async (force = false) => {
    setStarting(true)
    try {
      await api.backfillStart(kind, force)
      setJob({ running: true, kind, done: 0, total: 0 })
      retry()
    } catch (e) {
      setError(e.message)
    } finally {
      setStarting(false)
    }
  }
  return { caps, pending, job, start, starting, completed, error, retry }
}
