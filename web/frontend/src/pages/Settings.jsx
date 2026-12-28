import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, CheckCircle, XCircle } from 'lucide-react'
import { api } from '../api'

const FORMATS = [
  { key: 'openai',    label: 'OpenAI 兼容（DeepSeek/智谱/通义/Kimi/Ollama…）' },
  { key: 'anthropic', label: 'Anthropic（Claude）' },
]

const PLACEHOLDER = {
  openai:    'https://api.deepseek.com/v1',   // 填到 /v1 即可，后端自动补全为 chat/completions
  anthropic: 'https://api.anthropic.com/v1/messages',
}

const MODEL_PLACEHOLDER = {
  openai:    'deepseek-v4-flash',
  anthropic: 'claude-sonnet-4-5',
}

export default function Settings() {
  const [cfg, setCfg]   = useState({ endpoint: '', api_key: '', model: '', format: 'openai' })
  const [saved, setSaved] = useState(null)
  const [version, setVersion] = useState('')
  const [loadFailed, setLoadFailed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState(null)

  // 微信读书 Key：仅单机版有 /api/settings/apikey；dev/agent 下 GET 404 → 不显示该区块
  const [wrAvail, setWrAvail]   = useState(false)
  const [wrCfg, setWrCfg]       = useState(false)
  const [wrKey, setWrKey]       = useState('')
  const [wrSaving, setWrSaving] = useState(false)
  const [wrResult, setWrResult] = useState(null)

  useEffect(() => {
    api.capabilities().then(c => setVersion(c.version || '')).catch(() => {})
    api.getLlmSettings().then(s => {
      setSaved(s)
      setCfg(c => ({ ...c, endpoint: s.endpoint, model: s.model, format: s.format || 'openai' }))
    }).catch(() => setLoadFailed(true))
    api.apikeyStatus().then(r => { setWrAvail(true); setWrCfg(!!r.configured) }).catch(() => setWrAvail(false))
  }, [])

  const saveWeread = () => {
    setWrSaving(true); setWrResult(null)
    api.saveApikey(wrKey.trim())
      .then(() => { setWrResult({ ok: true }); setWrCfg(true); setWrKey('') })
      .catch(e => setWrResult({ ok: false, error: e.message || '保存失败' }))
      .finally(() => setWrSaving(false))
  }

  const update = (changes) => {
    setResult(null)
    setCfg({ ...cfg, ...changes })
  }
  const save = () => {
    setSaving(true); setResult(null)
    const next = { ...cfg, endpoint: cfg.endpoint.trim(), model: cfg.model.trim(), api_key: cfg.api_key.trim() }
    api.saveLlmSettings(next)
      .then(r => {
        setResult(r)
        if (!r.ok) return
        const clean = { ...next, api_key: '' }
        setSaved({ ...clean, configured: true, has_key: r.has_key })
        setCfg(clean)
        setLoadFailed(false)
      })
      .catch(e => setResult({ ok: false, error: e.message }))
      .finally(() => setSaving(false))
  }

  const sameService = saved && cfg.format === saved.format &&
    cfg.endpoint.trim().replace(/\/+$/, '') === (saved.endpoint || '').trim().replace(/\/+$/, '')
  const reuseKey = sameService && saved.has_key
  const dirty = saved && (!sameService || cfg.model.trim() !== saved.model || !!cfg.api_key)
  // 免 Key 规则由后端统一校验。
  const field = 'w-full px-3 py-2 text-sm border border-line rounded-lg bg-surface focus:outline-none focus:ring-2 focus:ring-clay/30'

  return (
    <div className="px-6 md:px-10 py-10 max-w-xl mx-auto">
      <Link to="/" className="inline-flex items-center gap-1.5 text-xs text-ink-soft hover:text-ink mb-6">
        <ArrowLeft className="w-3.5 h-3.5" /> 返回
      </Link>
      <h1 className="text-2xl font-semibold tracking-tight text-ink">设置 {version && <span className="text-xs font-normal text-ink-soft">v{version}</span>}</h1>
      <p className="text-xs text-ink-soft mt-1.5 mb-6">
        书架同步需要微信读书 Key。写笔记无需配置模型。生成总结或图谱时，相关阅读内容会发给所选的模型服务。
      </p>

      {wrAvail && (
        <>
          <h2 className="text-sm font-medium text-ink mb-3">微信读书 API Key</h2>
          <div className="bg-surface rounded-2xl border border-line shadow-card p-6 space-y-4 mb-8">
            <div className="flex items-center gap-2 text-sm">
              <span className="text-ink-soft">当前状态：</span>
              {wrCfg
                ? <span className="text-emerald-600 flex items-center gap-1"><CheckCircle className="w-4 h-4" />已配置</span>
                : <span className="text-ink-soft">未配置</span>}
            </div>
            <div>
              <label className="block text-xs text-ink-soft mb-1" htmlFor="weread-key">
                新的 Key {wrCfg && <span className="text-ink-soft">（换了微信读书 Key 时在此更新）</span>}
              </label>
              <input className={field} id="weread-key" type="password" placeholder="wrk-..."
                value={wrKey} onChange={e => setWrKey(e.target.value)} />
              <p className="text-[11px] text-ink-soft mt-1.5 leading-relaxed">
                在 <a href="https://weread.qq.com/r/weread-skills" target="_blank" rel="noreferrer" className="text-clay hover:text-clay-ink">weread-skills 页面</a> 获取，粘贴后保存会自动校验有效性。
              </p>
            </div>
            <button onClick={saveWeread} disabled={wrSaving || !wrKey.trim()}
              className="px-4 py-2 text-sm bg-clay-grad text-white rounded-lg shadow-sm hover:opacity-95 disabled:opacity-40 transition-opacity">
              {wrSaving ? '保存并校验中…' : '保存并校验'}
            </button>
            {wrResult && (
              <div className={`text-sm flex items-start gap-2 ${wrResult.ok ? 'text-emerald-600' : 'text-rose-600'}`}>
                {wrResult.ok ? <CheckCircle className="w-4 h-4 mt-0.5" /> : <XCircle className="w-4 h-4 mt-0.5" />}
                {wrResult.ok ? 'Key 已更新并校验通过' : `校验失败：${wrResult.error}`}
              </div>
            )}
          </div>
        </>
      )}

      <h2 className="text-sm font-medium text-ink mb-3">LLM 配置</h2>
      <div className="bg-surface rounded-2xl border border-line shadow-card p-6 space-y-4">
        <div className="flex items-center gap-2 text-sm">
          <span className="text-ink-soft">当前状态：</span>
          {loadFailed ? <span role="alert">配置读取失败，请重新进入设置</span>
            : !saved ? '读取中…' : saved.configured
            ? <span className="text-emerald-700 flex items-center gap-1 break-all"><CheckCircle className="w-4 h-4" />已配置 · {saved.model}</span>
            : <span className="text-ink-soft">未配置</span>}
        </div>

        {dirty && <p className="text-xs text-ink-soft">修改尚未生效，测试通过后才会保存。</p>}
        <fieldset disabled={saving} className="space-y-4">
          <div>
            <label htmlFor="format" className="block text-xs text-ink-soft mb-1">服务商格式</label>
            <select id="format" value={cfg.format} onChange={e => update({ format: e.target.value, api_key: '' })} className={field}>
              {FORMATS.map(f => <option key={f.key} value={f.key}>{f.label}</option>)}
            </select>
          </div>

          <div>
            <label className="block text-xs text-ink-soft mb-1" htmlFor="endpoint">Endpoint</label>
            <input className={field} id="endpoint" placeholder={PLACEHOLDER[cfg.format]}
              value={cfg.endpoint} onChange={e => update({ endpoint: e.target.value, api_key: '' })} />
            {cfg.format === 'openai' && (
              <p className="text-[11px] text-ink-soft mt-1.5 leading-relaxed">
                填到 <code className="text-ink-soft">/v1</code> 即可（如 https://api.deepseek.com/v1），会自动补全。
                <br />没有 Key？国内最省事：
                <a href="https://platform.deepseek.com/sign_in" target="_blank" rel="noreferrer" className="text-clay hover:text-clay-ink">DeepSeek 获取</a>
                <span className="mx-1.5 text-line">·</span>
                <a href="https://platform.kimi.com/" target="_blank" rel="noreferrer" className="text-clay hover:text-clay-ink">Kimi 获取</a>
                <span className="ml-2 text-ink-soft/70">文档</span>
                <a href="https://api-docs.deepseek.com/zh-cn/" target="_blank" rel="noreferrer" className="text-ink-soft hover:text-clay ml-1">DeepSeek</a>
                <a href="https://platform.kimi.com/docs/api/overview" target="_blank" rel="noreferrer" className="text-ink-soft hover:text-clay ml-1.5">Kimi</a>
              </p>
            )}
          </div>

          <div>
            <label className="block text-xs text-ink-soft mb-1" htmlFor="model">模型</label>
            <input className={field} id="model" placeholder={MODEL_PLACEHOLDER[cfg.format]}
              value={cfg.model} onChange={e => update({ model: e.target.value })} />
          </div>

          <div>
            <label htmlFor="model-key" className="block text-xs text-ink-soft mb-1">
              API Key {reuseKey ? '（留空沿用当前服务的 Key）' : cfg.format === 'openai' ? '（本机 Ollama 等可留空）' : '（必填）'}
            </label>
            <input id="model-key" className={field} type="password" placeholder="sk-..."
              value={cfg.api_key} onChange={e => update({ api_key: e.target.value })} />
            {saved?.has_key && !sameService && <p className="mt-2 text-xs text-ink-soft">更换地址或格式后不会沿用原 Key。</p>}
          </div>
        </fieldset>

        <button onClick={save} disabled={saving || !cfg.endpoint.trim() || !cfg.model.trim()}
          className="px-4 py-2 text-sm bg-clay-grad text-white rounded-lg shadow-sm hover:opacity-95 disabled:opacity-40 transition-opacity">
          {saving ? '保存并测试中…' : '保存并测试连接'}
        </button>

        {result && (
          <div role="status" className={`text-sm flex items-start gap-2 ${result.ok ? 'text-emerald-600' : 'text-rose-600'}`}>
            {result.ok ? <CheckCircle className="w-4 h-4 mt-0.5" /> : <XCircle className="w-4 h-4 mt-0.5" />}
            {result.ok ? `连接成功，模型回复：${result.sample}` : `连接失败：${result.error}`}
          </div>
        )}
      </div>

      <p className="text-xs text-ink-soft mt-4 leading-relaxed">
        非 OpenAI 模型也能用——看的是接口格式，不是模型品牌。国内 DeepSeek/智谱/通义/Kimi 等都提供 OpenAI 兼容端点，选「OpenAI 兼容」、填它们各自的 endpoint 与模型名即可。
      </p>
    </div>
  )
}
