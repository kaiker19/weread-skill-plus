import useBackfill from '../useBackfill'
import { Link } from 'react-router-dom'
import { RefreshCw } from 'lucide-react'
import { api } from '../api'

/* 书架「X 本」同一行的轻提示：只做「读后总结」这一件价值即时可见的事。
   概念抽取是知识图谱的内部步骤，不在书架暴露（等图谱页就地触发）。 */
export default function BatchGenerate() {
  const { caps, pending, job, start, starting, error, retry } = useBackfill('summaries')
  const stop = () => api.backfillStop().catch(e => alert(e.message))

  if (error) return <button onClick={retry} className="text-sm text-clay-ink">{error} · 重试</button>
  if (!caps || caps.readonly) return null
  if (starting) return <span className="text-sm text-ink-soft">正在启动…</span>

  if (job?.running) {
    // 书架只管「读后总结」这件事
    if (job.kind === 'summaries') {
      return (
        <span className="flex items-center gap-2 text-xs text-ink-soft">
          <RefreshCw className="w-3 h-3 animate-spin text-clay" />
          生成读后总结 {job.done}/{job.total}
          <button onClick={stop} className="text-rose-500 hover:text-rose-600">停止</button>
        </span>
      )
    }
    // 别的任务（探索在抽概念）占着批量通道：明确告知，别让用户以为总结已抽完
    return (
      <span className="flex items-center gap-2 text-xs text-ink-faint">
        <RefreshCw className="w-3 h-3 animate-spin" />
        正在「探索」抽取概念（{job.done}/{job.total}）…完成后可生成读后总结
      </span>
    )
  }

  if (!pending?.finished) return null

  // 没配 LLM：有待生成才引导去设置；没有就不打扰
  if (!caps.llm) {
    return pending.summaries > 0 ? (
      <Link to="/settings" className="text-xs text-clay hover:text-clay-ink">
        配置 AI 可自动生成 {pending.summaries} 本读后总结 · 去设置
      </Link>
    ) : null
  }

  // 有待生成 → 只显示「生成（N）」；全部已生成 → 才显示「重抽全部」（换模型重来），二者不并存
  return pending.summaries > 0 ? (
    <span className="flex flex-wrap items-center gap-2">
      {job?.kind === 'summaries' && job.fail > 0 &&
        <span role="status" className="text-xs text-ink-soft">{job.fail} 本生成失败，请检查模型后重试</span>}
      <button onClick={() => start()} className="text-sm text-clay-ink font-medium">
        生成读后总结（{pending.summaries}）
      </button>
    </span>
  ) : (
    <button onClick={() => {
      if (window.confirm('重新生成将替换全部读后总结，包括手写总结。独立笔记会保留。继续？')) start(true)
    }} title="换模型后重新生成全部读后总结（覆盖已有）"
      className="text-xs text-ink-faint hover:text-clay">
      重新生成全部读后总结
    </button>
  )
}
