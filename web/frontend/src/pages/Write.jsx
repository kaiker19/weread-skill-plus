import { useState, useEffect, useRef } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Bookmark, MessageSquare, CornerDownLeft, Copy, NotebookPen, PenLine, BookOpen } from 'lucide-react'
import { api, fmtDate } from '../api'

/* 写作台：边写边浮现你过去的划线/批注（语义检索，零 LLM）。
   右栏随当前段落实时更新；点一条即在光标处插入为引用。 */

// 检索探针：光标所在段落，但只取最近一段（≤140字、从最近句末起），
// 避免长段落超出向量模型上下文、语义被稀释导致检索漂移
function probeText(text, caret) {
  const para = text.slice(0, caret).split(/\n\s*\n/).pop().trim()
  if (para.length <= 140) return para
  const tail = para.slice(-140)
  const m = tail.search(/[。！？.!?；;]\s*/)
  return (m >= 0 ? tail.slice(m + 1) : tail).trim()
}

function SurfaceCard({ item, onInsert }) {
  const isReview = item.source_type === 'review'
  const isNote = item.source_type === 'note'
  const pct = item.similarity != null ? Math.round(item.similarity * 100) : null
  return (
    <button onClick={() => onInsert(item)}
      className="group w-full text-left bg-surface rounded-xl border border-line shadow-card px-3.5 py-3 hover:border-clay/50 hover:shadow-sm transition">
      <p className="reading text-[13px] text-ink leading-[1.75] line-clamp-4">{item.content}</p>
      <div className="flex items-center gap-2 mt-2">
        <span className={`inline-flex items-center gap-1 text-[10.5px] px-1.5 py-0.5 rounded whitespace-nowrap shrink-0 ${
          isReview ? 'bg-amber-50 text-amber-600' : 'bg-clay-soft text-clay-ink'}`}>
          {isReview ? <MessageSquare className="w-2.5 h-2.5 shrink-0" /> : <Bookmark className="w-2.5 h-2.5 shrink-0" />}
          {isNote ? '笔记' : isReview ? '批注' : '划线'}
        </span>
        <span className="text-[10.5px] text-ink-soft truncate min-w-0">《{item.book_title}》</span>
        {pct != null && <span className="ml-auto text-[10.5px] text-ink-soft">{pct}%</span>}
        <span className="text-[10.5px] text-clay opacity-0 group-hover:opacity-100 inline-flex items-center gap-0.5">
          <CornerDownLeft className="w-2.5 h-2.5" /> 插入
        </span>
      </div>
    </button>
  )
}

export default function Write() {
  const [params] = useSearchParams()
  const bookId = params.get('book') || ''
  return <Writer key={bookId} bookId={bookId} />
}

function Writer({ bookId }) {
  const draftKey = bookId ? `writeDraft:${bookId}` : 'writeDraft'
  const [value, setValue] = useState(() => localStorage.getItem(draftKey) || '')
  const [book, setBook] = useState(null)
  const [notes, setNotes] = useState([])
  const [notesError, setNotesError] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState('')
  const [notice, setNotice] = useState('')
  const [draftError, setDraftError] = useState(false)
  const [probe, setProbe]   = useState('')
  const [debounced, setDebounced] = useState('')
  const [surfaced, setSurfaced]   = useState([])
  const [loading, setLoading]     = useState(false)
  const taRef = useRef(null)

  const refreshNotes = () => api.notes(bookId)
    .then(items => { setNotes(items); setNotesError(false) })
    .catch(() => setNotesError(true))

  useEffect(() => {
    refreshNotes()
    if (bookId) api.book(bookId).then(r => setBook(r.book)).catch(() => setNotice('无法读取书籍，请返回书架重试。'))
  }, [bookId])

  useEffect(() => {
    try { localStorage.setItem(draftKey, value); setDraftError(false) }
    catch { setDraftError(true) }
  }, [value, draftKey])

  const save = async () => {
    setSaving(true)
    try {
      await api.saveNote(bookId || null, value)
      setSaved(value)
      setNotice('已新建笔记，原有笔记和总结均保留。')
      refreshNotes()
    } catch (e) {
      setNotice('保存失败，' + e.message)
    } finally { setSaving(false) }
  }

  const copy = async (withPrompt) => {
    const prompt = `请把这段${book ? '关于《' + book.title + '》的' : ''}读后感整理成一条适合发社媒的短文。保留我的口吻、细节和判断。不编造原文或个人经历，没有划线也直接用草稿。只返回可复制的正文，不保存、不发布。`
    try {
      await navigator.clipboard.writeText(withPrompt ? prompt + '\n\n' + value.trim() : value.trim())
      setNotice(withPrompt ? '已复制草稿和整理要求，粘贴到常用的 AI 对话中即可。' : '已复制正文。')
    } catch { setNotice('无法访问剪贴板，请选中正文手动复制。') }
  }

  const onChange = (e) => {
    setNotice('')
    setValue(e.target.value)
    setProbe(probeText(e.target.value, e.target.selectionStart))
  }
  // 光标移动（不改字）也更新探针
  const onCaret = (e) => setProbe(probeText(value, e.target.selectionStart))

  useEffect(() => {
    const t = setTimeout(() => setDebounced(probe.length >= 6 ? probe : ''), 650)
    return () => clearTimeout(t)
  }, [probe])

  useEffect(() => {
    let cancelled = false
    if (!debounced) { setSurfaced([]); setLoading(false); return }
    setLoading(true)
    api.explore(debounced, 8)
      .then(r => {
        if (!cancelled) setSurfaced((r.highlights || []).filter(h => h.similarity == null || h.similarity >= 0.55))
      })
      .catch(() => { if (!cancelled) setSurfaced([]) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [debounced])

  const insert = (item) => {
    const ta = taRef.current
    const pos = ta ? ta.selectionStart : value.length
    const before = value.slice(0, pos)
    const after  = value.slice(pos)
    const pad = before && !before.endsWith('\n') ? '\n' : ''
    const source = item.source_type === 'note' ? '我的笔记' : item.source_type === 'review' ? '我的批注' : '摘自'
    const snippet = `${pad}\n> ${item.content}\n> ${source}《${item.book_title}》\n\n`
    const next = before + snippet + after
    setNotice('')
    setValue(next)
    requestAnimationFrame(() => {
      if (!ta) return
      const c = (before + snippet).length
      ta.focus(); ta.setSelectionRange(c, c)
    })
  }

  const words = value.replace(/\s/g, '').length
  const button = 'inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-sm disabled:opacity-50'
  return (
    <div className="mx-auto max-w-6xl px-5 md:px-10 py-9">
      <header className="mb-6 flex items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">写作台</h1>
          <p className="mt-2 text-sm text-ink-soft">先写自己的想法。需要时，再翻一翻以前的笔记和划线。</p>
        </div>
        <Link to={bookId ? '/write' : '/books'} className="shrink-0 text-sm text-clay-ink">
          {bookId ? '全部笔记' : '从书架选书'}
        </Link>
      </header>
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_285px] gap-6">
        <div className="min-w-0">
          <section className="rounded-2xl border border-line bg-surface shadow-card">
            <div className="flex flex-wrap items-center gap-2 border-b border-line mx-5 py-4 text-sm text-ink-soft">
              {bookId ? <><BookOpen className="w-4 h-4 text-clay-ink" />
                <Link to={`/books/${encodeURIComponent(bookId)}`} className="text-clay-ink">{book?.title || '返回这本书'}</Link></>
                : <><PenLine className="w-4 h-4" /> 随笔</>}
              <span className="ml-auto text-xs">{words} 字 · {draftError ? '草稿未缓存' : '草稿保存在此浏览器'}</span>
            </div>
            <textarea ref={taRef} value={value} onChange={onChange} onClick={onCaret} onKeyUp={onCaret}
              aria-label="读书笔记" placeholder="合上书，你最想跟朋友聊哪一点？"
              className="reading block w-full min-h-[310px] h-[42vh] px-6 py-5 leading-8 resize-y focus:outline-none focus:ring-2 focus:ring-inset focus:ring-clay/40" />
            <div className="mx-5 py-4 border-t border-line flex flex-wrap items-center gap-2">
              <button onClick={save} disabled={!words || saving || saved === value || (!!bookId && !book)}
                className={`${button} bg-clay-ink text-white hover:brightness-95`}>
                <NotebookPen className="w-4 h-4" /> {saving ? '保存中…' : value && saved === value ? '已保存' : '存为新笔记'}
              </button>
              <button onClick={() => copy(false)} disabled={!words} className={`${button} text-ink-soft hover:bg-paper`}>
                <Copy className="w-4 h-4" /> 复制正文
              </button>
              <button className={`${button} ml-auto text-ink-soft hover:bg-paper`} disabled={!words || saving}
                onClick={() => {
                  if (value !== saved && !window.confirm('当前草稿尚未存为笔记，确定清空？')) return
                  setValue(''); setProbe(''); setNotice(''); setSaved(''); taRef.current?.focus()
                }}>新草稿</button>
            </div>
          </section>
          <p role="status" className="my-3 text-sm text-ink-soft">{notice}</p>
          <section className="rounded-2xl border border-line bg-surface p-5">
            <h2 className="font-medium">{bookId ? '这本书的笔记' : '最近的笔记'}</h2>
            {notesError ? <button onClick={refreshNotes} className="mt-3 text-sm text-clay-ink">笔记加载失败 · 重试</button>
              : !notes.length && <p className="text-sm text-ink-soft mt-2">保存后可以在这里回看，也会在本地生成 Markdown 文件。</p>}
            {notes.map(n => (
              <details key={n.note_id} className="group mt-3 border-t border-line pt-3">
                <summary className="cursor-pointer text-sm break-words">
                  {n.title}
                  <span className="block mt-1 text-xs text-ink-soft">{fmtDate(n.updated_at)} {n.book_title}</span>
                </summary>
                <p className="reading my-3 whitespace-pre-wrap break-words leading-7">{n.content}</p>
                <button className="text-sm text-clay-ink" onClick={() => {
                  if (words && value !== saved && !window.confirm('替换尚未存为笔记的草稿？')) return
                  setValue(n.content); setNotice('已载入草稿，修改后可另存为新笔记。')
                  setProbe(''); setSaved(n.content); taRef.current?.focus()
                }}>载入草稿</button>
              </details>
            ))}
          </section>
        </div>
        <aside className="min-w-0 space-y-6">
          <section className="bg-clay-soft p-5 rounded-2xl">
            <h2 className="font-medium text-ink">整理成社媒短文</h2>
            <p className="text-sm text-ink-soft mt-2 leading-6">复制草稿和写作要求，粘贴到装有微信读书 Skill 的 AI 对话里。没有划线也能用。</p>
            <button className={`${button} mt-4 bg-surface text-clay-ink border border-clay/20 hover:border-clay`}
              disabled={!words || (!!bookId && !book)} onClick={() => copy(true)}>
              <Copy className="w-4 h-4" /> 复制给 Skill
            </button>
            <p className="mt-2 text-xs text-ink-soft">只复制到剪贴板，不会自动发布。</p>
          </section>
          <section>
            <h2 className="font-medium">相关素材</h2>
            <p className="text-sm text-ink-soft mt-2 mb-3 leading-6">
              {loading ? '正在查找…' : !debounced ? '写下几句话，相关的笔记、批注和划线会出现在这里。'
                : surfaced.length ? '点选一段，插入到光标处。' : '没有找到相近的内容，可以直接用自己的话写。'}
            </p>
            <div className="space-y-2.5 max-h-[50vh] overflow-y-auto">
              {surfaced.map((item, i) => <SurfaceCard key={i} item={item} onInsert={insert} />)}
            </div>
          </section>
        </aside>
      </div>
    </div>
  )
}
