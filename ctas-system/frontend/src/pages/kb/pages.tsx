import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '../../api/client'
import { ACTION_NAME, SORTS, download, err, scopeBadge, terms, useKb } from './ctx'
import { Hl } from './views'
import StarCloud from './StarCloud'

function Head({ title, desc, pill }: { title: string; desc: ReactNode; pill?: ReactNode }) {
  return (
    <div className="page-head">
      <div><h1>{title}</h1><div className="desc">{desc}</div></div>
      {pill && <span className="pill"><span className="dot" />{pill}</span>}
    </div>
  )
}

function scopePill(meta: any) {
  if (!meta) return '加载中'
  if (meta.can_manage_public) return '你维护：公共知识库'
  if (meta.can_manage_dept) return `你维护：${meta.dept?.name || '本部门'}资料库`
  return '只读查看'
}

function ReadOnly() {
  return <div className="panel"><div className="hint inline">当前账号只能查看知识库：公共库（法规、理论文章、知识参考）由平台管理员维护，本部门资料由本部门业务账号维护。</div></div>
}

// ============================ 总览 ============================

export function Dash() {
  const kb = useKb()
  const nav = useNavigate()
  const [ov, setOv] = useState<any>(null)
  useEffect(() => { api.get('/kb/overview').then((r) => setOv(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const m = kb.meta
  const maxType = Math.max(1, ...(ov?.by_type || []).map((t: any) => t.count))
  const card = (n: ReactNode, l: string, tone: string, to?: string) => (
    <div className={`card ${tone}${to ? ' click' : ''}`} onClick={() => to && nav(to)}><div className="n">{n}</div><div className="l">{l}</div></div>
  )
  return (
    <div className="page">
      <Head title="总览" pill={scopePill(m)}
        desc="公共知识库（法规、理论文章、知识参考）全部门共用；本部门资料只有本部门可见。一个入口检索、阅读、治理。" />
      <div className="cards">
        {card(ov?.total ?? '—', '文档总数', 'b', '/kb/work')}
        {card(ov?.by_status?.['通过'] ?? '—', '质检通过', 'g', '/kb/work?status=%E9%80%9A%E8%BF%87')}
        {ov?.can_manage && card(ov.gap_docs, '待处理缺口（我维护的）', 'o', '/kb/govern?t=q')}
        {card(ov?.by_status?.['存疑'] ?? '—', '待识别（正文缺失）', 'o', '/kb/work?status=%E5%AD%98%E7%96%91')}
        {card(ov?.audit_count ?? '—', '操作记录', '', kb.canWrite ? '/kb/govern?t=a' : undefined)}
        {card(ov?.by_scope?.['公共'] ?? '—', '公共库', 'b', '/kb/work?scope=public')}
        {card(ov?.by_scope?.['本部门'] ?? '—', m?.dept ? `${m.dept.name}资料` : '本部门资料', 'g', '/kb/work?scope=dept')}
      </div>
      <StarCloud />
      <div className="two-col">
        <div className="panel">
          <h2><span className="bar-ic" />栏目分布</h2>
          {(ov?.by_type || []).map((t: any) => (
            <div key={t.key} className="type-bar" onClick={() => nav(`/kb/work?type=${encodeURIComponent(t.key)}`)}>
              <span className="k">{t.key}</span><span className="tb"><i style={{ width: `${(t.count / maxType) * 100}%` }} /></span><span className="v">{t.count}</span>
            </div>
          ))}
          {ov && !ov.by_type.length && <div className="empty">还没有文档</div>}
          {!!ov?.lines?.length && (
            <div className="topic-line" style={{ marginTop: 12 }}><b>条线：</b>
              {ov.lines.map((l: any) => <span key={l.key} className="tag" onClick={() => nav(`/kb/work?line=${encodeURIComponent(l.key)}`)}>{l.key} · {l.count}</span>)}
            </div>
          )}
        </div>
        <div className="panel">
          <h2><span className="bar-ic" />最近入库</h2>
          {(ov?.recent || []).map((r: any) => (
            <div key={r.id} className="recent-item" onClick={() => kb.push({ k: 'reader', id: r.id, list: ov.recent.map((x: any) => x.id) })}>
              <span className="mono">{r.code}</span><span className="rt">{r.title}</span><span className={scopeBadge(r.scope)}>{r.scope}</span><span className="mini">{r.created_at.slice(5, 10)}</span>
            </div>
          ))}
          {ov && !ov.recent.length && <div className="empty">暂无</div>}
        </div>
      </div>
      {kb.canWrite ? (
        <div className="panel">
          <h2><span className="bar-ic" />{m?.can_manage_public ? '管理员快捷操作' : '资料维护快捷操作'}</h2>
          <div className="row">
            <button className="btn" onClick={() => nav('/kb/import')}>⇪ 导入资料</button>
            <button className="btn ghost" onClick={() => nav('/kb/govern?t=q')}>对照原文补录{ov?.gap_docs ? `（${ov.gap_docs}）` : ''}</button>
            <button className="btn ghost" onClick={() => nav('/kb/govern?t=t')}>标签治理</button>
            <button className="btn ghost" onClick={() => nav('/kb/govern?t=d')}>重复检测</button>
            <button className="btn ghost" onClick={() => nav('/kb/settings')}>数据导出 / 重建索引</button>
          </div>
          <div className="mini">治理范围：{m?.can_manage_public ? '公共知识库（全部门可见）' : `「${m?.dept?.name || '本部门'}」资料库（仅本部门可见）`}。数据不全的条目显式标为待补录，请对照原文补录，不以猜测补齐。</div>
        </div>
      ) : <ReadOnly />}
    </div>
  )
}

// ============================ 知识库工作台 ============================

const FKEYS = ['q', 'type', 'status', 'tag', 'scope', 'line', 'sort'] as const
type F = Record<(typeof FKEYS)[number], string>

export function Work() {
  const kb = useKb()
  const nav = useNavigate()
  const loc = useLocation()
  const f: F = useMemo(() => {
    const s = new URLSearchParams(loc.search)
    return Object.fromEntries(FKEYS.map((k) => [k, s.get(k) || (k === 'sort' ? 'date_desc' : '')])) as F
  }, [loc.search])
  const [inp, setInp] = useState<F>(f)
  useEffect(() => setInp(f), [f])
  const [pg, setPg] = useState({ key: loc.search, page: 1 })
  const page = pg.key === loc.search ? pg.page : 1
  const [size, setSize] = useState(20)
  const [data, setData] = useState<any>(null)
  const [hot, setHot] = useState<any>(null)
  const [sel, setSel] = useState<number[]>([])
  const logNext = useRef(false)
  const apply = (n: F) => {
    const p = new URLSearchParams()
    FKEYS.forEach((k) => { if (n[k] && !(k === 'sort' && n[k] === 'date_desc')) p.set(k, n[k]) })
    const qs = p.toString()
    nav(`/kb/work${qs ? `?${qs}` : ''}`)
  }
  useEffect(() => {
    const log = logNext.current
    logNext.current = false
    api.get('/kb/docs', { params: { ...f, page, size, log_search: log } }).then((r) => setData(r.data)).catch((e) => kb.toast(err(e), 'err'))
  }, [f, page, size, kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { api.get('/kb/hot').then((r) => setHot(r.data)).catch(() => undefined) }, [kb.tick])
  const words = terms(f.q)
  const items: any[] = data?.items || []
  const ids = items.map((x) => x.id)
  const pages = Math.max(1, Math.ceil((data?.total || 0) / size))
  const allOn = items.length > 0 && items.every((x) => sel.includes(x.id))
  const toggleAll = () => setSel(allOn ? sel.filter((i) => !ids.includes(i)) : Array.from(new Set([...sel, ...ids])))
  const selectAll = async () => {
    try { const r = await api.get('/kb/docs', { params: { ...f, ids_only: true } }); setSel(r.data.ids); kb.toast(`已勾选全部 ${r.data.ids.length} 篇（跨页）`) } catch (e) { kb.toast(err(e), 'err') }
  }
  const pass = async () => {
    try { const r = await api.post('/kb/batch', { ids: sel, action: 'pass', tags: [] }); kb.toast(`标记通过：${r.data.done} 篇${r.data.skipped.length ? `，跳过 ${r.data.skipped.length} 篇` : ''}`, 'ok'); kb.bump() } catch (e) { kb.toast(err(e), 'err') }
  }
  const m = kb.meta
  const setSel0 = () => setSel([])
  const open = (id: number) => kb.push({ k: 'reader', id, kw: f.q, origin: f.q ? { type: '检索', name: f.q } : undefined, list: ids })
  return (
    <div className="page">
      <Head title="知识库工作台" pill={scopePill(m)}
        desc="检索即筛选：关键字同时匹配标题、正文、编号和标签，空格分隔的多个词须同时满足；点击标题阅读原文并高亮命中处。" />
      <div className="panel hot-panel">
        <div className="hot-head">
          <h2><span className="bar-ic" />使用热度榜</h2>
          <span className="mini">按检索次数与阅读次数统计 · 点击直接检索或打开原文</span>
        </div>
        <div className="hot-grid">
          <div className="hot-col">
            <h3>高频搜索 TOP15</h3>
            <div className="hot-list">
              {(hot?.searches || []).map((s: any, i: number) => (
                <div key={s.term} className="hot-item" onClick={() => apply({ ...f, q: s.term })}>
                  <span className="hot-rank">{i + 1}</span><span className="hot-label">{s.term}</span><span className="hot-num"><b>{s.count}</b> 次</span>
                </div>
              ))}
              {hot && !hot.searches.length && <div className="mini">还没有检索记录</div>}
            </div>
          </div>
          <div className="hot-col">
            <h3>热门文档 TOP20</h3>
            <div className="hot-list">
              {(hot?.docs || []).map((d: any, i: number) => (
                <div key={d.id} className="hot-item" onClick={() => kb.push({ k: 'reader', id: d.id, list: hot.docs.map((x: any) => x.id) })}>
                  <span className="hot-rank">{i + 1}</span><span className="hot-label"><span className="mono">{d.code}</span> {d.title}</span><span className="hot-num"><b>{d.count}</b> 次阅读</span>
                </div>
              ))}
              {hot && !hot.docs.length && <div className="mini">还没有阅读记录</div>}
            </div>
          </div>
        </div>
      </div>
      <div className="panel">
        <div className="row">
          <input style={{ flex: '1 1 260px', minWidth: 220 }} value={inp.q} placeholder="检索标题 / 正文 / 编号 / 标签（空格分隔多个词）"
            onChange={(e) => setInp({ ...inp, q: e.target.value })}
            onKeyDown={(e) => { if (e.key === 'Enter') { logNext.current = !!inp.q.trim(); apply({ ...inp, q: inp.q.trim() }) } }} />
          <select value={inp.type} onChange={(e) => apply({ ...inp, type: e.target.value })}>
            <option value="">全部类型</option>{(m?.types || []).map((t: string) => <option key={t}>{t}</option>)}
          </select>
          <select value={inp.status} onChange={(e) => apply({ ...inp, status: e.target.value })}>
            <option value="">全部状态</option><option>通过</option><option>存疑</option>
          </select>
          <select value={inp.tag} onChange={(e) => apply({ ...inp, tag: e.target.value })} style={{ maxWidth: 180 }}>
            <option value="">全部标签</option>{(m?.tags || []).map((t: any) => <option key={t.tag} value={t.tag}>{t.tag}（{t.count}）</option>)}
          </select>
          <select value={inp.scope} onChange={(e) => apply({ ...inp, scope: e.target.value })}>
            <option value="">全部归属</option><option value="public">公共库</option><option value="dept">本部门</option>
          </select>
          <select value={inp.sort} onChange={(e) => apply({ ...inp, sort: e.target.value })}>
            {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </select>
          <button className="btn" onClick={() => { logNext.current = !!inp.q.trim(); apply({ ...inp, q: inp.q.trim() }) }}>查询</button>
          <button className="btn ghost" onClick={() => nav('/kb/work')}>重置</button>
        </div>
        {(f.line || (f.tag && !(m?.tags || []).some((t: any) => t.tag === f.tag))) && (
          <div className="row mini">其他筛选：{f.line && <span className="tag" onClick={() => apply({ ...f, line: '' })}>条线：{f.line} ×</span>}
            {f.tag && <span className="tag" onClick={() => apply({ ...f, tag: '' })}>标签：{f.tag} ×</span>}</div>
        )}
        {kb.canWrite && sel.length > 0 && (
          <div className="bar">
            <span className="sel">已选 {sel.length} 篇</span>
            <button className="btn sm ghost" onClick={selectAll}>全选全部筛选结果（{data?.total ?? 0}）</button>
            <button className="btn sm" onClick={() => kb.push({ k: 'batchTag', action: 'add_tags', ids: sel, done: setSel0 })}>批量加标签</button>
            <button className="btn sm" onClick={() => kb.push({ k: 'batchTag', action: 'remove_tags', ids: sel, done: setSel0 })}>批量移除标签</button>
            <button className="btn sm" onClick={pass}>标记为通过</button>
            <button className="btn sm danger" onClick={() => kb.push({ k: 'del', ids: sel, done: setSel0 })}>批量删除</button>
            <button className="btn sm ghost" onClick={setSel0}>取消选择</button>
          </div>
        )}
        <div style={{ overflowX: 'auto' }}>
          <table>
            <thead>
              <tr>
                {kb.canWrite && <th style={{ width: 34 }}><input type="checkbox" className="chk" checked={allOn} onChange={toggleAll} title="勾选本页" /></th>}
                <th>编号</th><th style={{ minWidth: 200 }}>标题</th><th>类型 / 条线</th>
                <th>日期</th><th>状态</th><th style={{ minWidth: 110 }}>标签</th><th>操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((d) => (
                <tr key={d.id}>
                  {kb.canWrite && <td><input type="checkbox" className="chk" checked={sel.includes(d.id)} onChange={() => setSel(sel.includes(d.id) ? sel.filter((x) => x !== d.id) : [...sel, d.id])} /></td>}
                  <td className="mono"><Hl text={d.code} words={words} /><div><span className={scopeBadge(d.scope)}>{d.scope === '公共' ? '公共库' : '本部门'}</span></div></td>
                  <td>
                    <span className="title-link" onClick={() => open(d.id)}><Hl text={d.title} words={words} /></span>
                    {d.snippet && <div className="snip"><Hl text={d.snippet} words={words} /></div>}
                    <div className="mini clip" title={d.source}>{d.chars} 字{d.views ? ` · 阅读 ${d.views}` : ''}{d.source ? ` · ${d.source}` : ''}</div>
                  </td>
                  <td className="nw">{d.doc_type}<div className="mini">{d.line || '—'}</div></td>
                  <td className="nw">{d.issue_date || <span className="badge warn">待补录</span>}</td>
                  <td className="nw"><span className={`badge ${d.status === '存疑' ? 'warn' : 'ok'}`}>{d.status}</span></td>
                  <td>{(d.tags || []).slice(0, 3).map((t: string) => (
                    <span key={t} className={`tag${d.manual.includes(t) ? ' manual' : ''}`} onClick={() => kb.push({ k: 'tag', tag: t })}>{t}</span>
                  ))}{d.tags.length > 3 && <span className="mini">+{d.tags.length - 3}</span>}</td>
                  <td className="ops">
                    {d.writable ? (
                      <>
                        <button className="btn sm ghost" onClick={() => kb.push({ k: 'tags', id: d.id })}>标签</button>{' '}
                        <button className="btn sm ghost" onClick={() => kb.push({ k: 'detail', id: d.id })}>详情</button>{' '}
                        {!d.mirror && <button className="btn sm ghost-danger" onClick={() => kb.push({ k: 'del', ids: [d.id], done: () => setSel(sel.filter((x) => x !== d.id)) })}>删</button>}
                      </>
                    ) : <button className="btn sm ghost" onClick={() => kb.push({ k: 'detail', id: d.id })}>详情</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {data && !items.length && <div className="empty">没有符合条件的文档{f.q ? '，换个关键字试试' : ''}</div>}
          {!data && <div className="empty">加载中……</div>}
        </div>
        <div className="pager">
          <span>共 {data?.total ?? 0} 篇 · 第 {page} / {pages} 页</span>
          <select value={size} onChange={(e) => { setSize(Number(e.target.value)); setPg({ key: loc.search, page: 1 }) }}>
            {[20, 50, 100].map((n) => <option key={n} value={n}>{n} 条/页</option>)}
          </select>
          <button className="btn sm ghost" disabled={page <= 1} onClick={() => setPg({ key: loc.search, page: page - 1 })}>‹ 上一页</button>
          <button className="btn sm ghost" disabled={page >= pages} onClick={() => setPg({ key: loc.search, page: page + 1 })}>下一页 ›</button>
        </div>
      </div>
    </div>
  )
}

// ============================ 导入整理 ============================

interface LogRow { k: number; type: 'ok' | 'warn' | 'err'; text: ReactNode; id?: number }

export function Import() {
  const kb = useKb()
  const m = kb.meta
  const pub = !!m?.can_manage_public
  const [files, setFiles] = useState<File[]>([])
  const [manual, setManual] = useState(false)
  const [docType, setDocType] = useState('法规')
  const [cat, setCat] = useState('')
  const [line, setLine] = useState('')
  const [source, setSource] = useState('')
  const [drag, setDrag] = useState(false)
  const [busy, setBusy] = useState<{ done: number; total: number } | null>(null)
  const [log, setLog] = useState<LogRow[]>([])
  const [pend, setPend] = useState<{ items: any[]; opts: any } | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const dirRef = useRef<HTMLInputElement>(null)
  const seq = useRef(0)
  useEffect(() => { dirRef.current?.setAttribute('webkitdirectory', ''); dirRef.current?.setAttribute('directory', '') }, [m])
  useEffect(() => { if (m && !cat) setCat((m.dept_categories || []).includes('其他') ? '其他' : (m.dept_categories || [])[0] || '') }, [m, cat])
  const exts: string[] = (m?.exts || []).map((x: string) => x.toLowerCase())
  const okExt = (n: string) => exts.some((x) => n.toLowerCase().endsWith(x))
  const max = m?.max_files || 50
  const addLog = useCallback((rows: Omit<LogRow, 'k'>[]) => setLog((l) => [...rows.map((r) => ({ ...r, k: ++seq.current })), ...l].slice(0, 400)), [])
  const opts = () => ({ doc_type: pub && manual ? docType : 'auto', line: pub ? line : cat, source })
  const showDups = (items: any[], o: any) => kb.push({
    k: 'dups', items, opts: o,
    done: (r: any) => {
      setPend(null)
      addLog(r.added.map((a: any) => ({ type: 'ok', id: a.id, text: <><span className="mono">{a.code}</span> {a.title}（确认后入库）</> })))
    },
  })
  const send = async (fs: File[], label: string) => {
    if (!fs.length) return
    const o = opts()
    const dups: any[] = []
    setBusy({ done: 0, total: fs.length })
    for (let i = 0; i < fs.length; i += max) {
      const ch = fs.slice(i, i + max)
      const fd = new FormData()
      ch.forEach((x) => fd.append('files', x, (x as any).webkitRelativePath ? x.name : x.name))
      fd.append('doc_type', o.doc_type); fd.append('line', o.line); fd.append('source', o.source)
      try {
        const r = await api.post('/kb/import', fd, { timeout: 15 * 60 * 1000 })
        addLog([
          ...r.data.added.map((a: any) => ({ type: 'ok' as const, id: a.id, text: <><span className="mono">{a.code}</span> {a.title} <span className="mini">· {a.doc_type}{a.tags?.length ? ` · ${a.tags.slice(0, 4).join('、')}` : ''}{a.status === '存疑' ? ' · 正文缺失' : ''}</span></> })),
          ...r.data.duplicates.map((d: any) => ({ type: 'warn' as const, text: <>{d.title} <span className="mini">· 与 {d.existing.code} {d.level === 'exact' ? '正文相同' : '标题相同'}，待确认</span></> })),
          ...r.data.failed.map((x: any) => ({ type: 'err' as const, text: <>{x.file}：{x.error}</> })),
        ])
        dups.push(...r.data.duplicates)
      } catch (e) {
        addLog([{ type: 'err', text: <>{label}第 {i / max + 1} 批（{ch.length} 个文件）导入失败：{err(e)}</> }])
      }
      setBusy((b) => (b ? { ...b, done: Math.min(b.total, b.done + ch.length) } : b))
    }
    setBusy(null)
    kb.bump()
    if (dups.length) { setPend({ items: dups, opts: o }); showDups(dups, o) } else kb.toast(`${label}导入完成`, 'ok')
  }
  const pickDir = (list: FileList | null) => {
    const all = Array.from(list || [])
    const fs = all.filter((x) => !x.name.startsWith('.') && okExt(x.name))
    addLog([{ type: 'warn', text: <>文件夹共 {all.length} 个文件，可导入 {fs.length} 个{all.length > fs.length ? `（其余 ${all.length - fs.length} 个格式不支持或为隐藏文件，已忽略）` : ''}</> }])
    send(fs, '文件夹')
    if (dirRef.current) dirRef.current.value = ''
  }
  const template = () => {
    const csv = '﻿标题,正文,类型,条线,来源,形成日期,标签\n关于加强节日期间作风建设的通知,（正文）,知识参考,党风政风,市纪委监委,2026-09-20,"四风,节日"\n'
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    a.download = '知识库导入模板.csv'
    a.click()
  }
  if (!m) return <div className="page"><div className="empty">加载中……</div></div>
  if (!kb.canWrite) return <div className="page"><Head title="导入整理" desc="批量导入资料" /><ReadOnly /></div>
  const target = pub ? '公共知识库（全部门可见）' : `「${m.dept?.name || '本部门'}」资料库（仅本部门可见）`
  return (
    <div className="page">
      <Head title="导入整理" pill={scopePill(m)} desc={`批量导入到${target}：自动抽取正文、打标签、编号，导入前查重。`} />
      <div className="panel">
        <h2><span className="bar-ic" />上传文件</h2>
        <div className={`drop${drag ? ' drag' : ''}`} onClick={() => fileRef.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); const got = Array.from(e.dataTransfer.files); setFiles((x) => [...x, ...got]) }}>
          <div className="ico">⇪</div>
          <div>把文件拖到这里，或点击选择（可多选）</div>
          <div className="mini">{exts.join(' ')}；单个文件 ≤ {m.max_file_mb}MB，压缩包 ≤ {m.max_zip_mb}MB；超过 {max} 个会自动分批</div>
        </div>
        <input ref={fileRef} type="file" multiple hidden accept={exts.join(',')} onChange={(e) => { const got = Array.from(e.target.files || []); setFiles((x) => [...x, ...got]); e.target.value = '' }} />
        {files.length > 0 && (
          <div style={{ marginTop: 10 }}>
            {files.map((x, i) => <span key={i} className="file-chip">{x.name} <span className="mini">{(x.size / 1024).toFixed(0)} KB</span><span className="x" onClick={() => setFiles(files.filter((_, j) => j !== i))}>×</span></span>)}
          </div>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          {pub ? (
            <>
              <label className="row" style={{ margin: 0, gap: 6 }}><input type="checkbox" className="chk" checked={manual} onChange={(e) => setManual(e.target.checked)} />手动指定类型</label>
              <select value={docType} disabled={!manual} onChange={(e) => setDocType(e.target.value)}>{(m.public_types || []).map((t: string) => <option key={t}>{t}</option>)}</select>
              <input list="kb-imp-lines" value={line} onChange={(e) => setLine(e.target.value)} placeholder="条线（可选，如 党风政风）" style={{ width: 190 }} />
              <datalist id="kb-imp-lines">{(m.lines || []).map((x: string) => <option key={x} value={x} />)}</datalist>
            </>
          ) : (
            <>
              <span className="mini">分类</span>
              <select value={cat} onChange={(e) => setCat(e.target.value)}>{(m.dept_categories || []).map((t: string) => <option key={t}>{t}</option>)}</select>
            </>
          )}
          <input value={source} onChange={(e) => setSource(e.target.value)} placeholder="来源（可选，如 中央纪委国家监委网站）" style={{ width: 260 }} />
        </div>
        {!manual && pub && <div className="mini" style={{ marginBottom: 10 }}>未手动指定时，按标题和正文自动判断是法规、理论文章还是知识参考；表格行里写了类型的以表格为准。</div>}
        <div className="row">
          <button className="btn" disabled={!files.length || !!busy} onClick={() => { const fs = files; setFiles([]); send(fs, '') }}>开始导入（{files.length}）</button>
          {files.length > 0 && <button className="btn ghost" onClick={() => setFiles([])}>清空</button>}
          {busy && <span className="mini">正在导入 {busy.done} / {busy.total}……</span>}
        </div>
        {busy && <div className="progress"><i style={{ width: `${(busy.done / Math.max(1, busy.total)) * 100}%` }} /></div>}
      </div>
      <div className="two-col">
        <div className="panel">
          <h2><span className="bar-ic" />导入日志{log.length > 0 && <span className="mini">　最近 {log.length} 条</span>}</h2>
          {pend && <div className="bar"><span className="sel">{pend.items.length} 篇疑似重复待确认</span><button className="btn sm" onClick={() => showDups(pend.items, pend.opts)}>逐条处理</button></div>}
          <div className="imp-log" style={{ maxHeight: 380, overflow: 'auto' }}>
            {log.map((r) => (
              <div key={r.k}>
                <span className={`badge ${r.type}`}>{r.type === 'ok' ? '已入库' : r.type === 'warn' ? '待确认' : '失败'}</span>{' '}
                {r.id ? <span className="linkish" onClick={() => kb.push({ k: 'reader', id: r.id! })}>{r.text}</span> : r.text}
              </div>
            ))}
            {!log.length && <div className="empty">还没有导入记录</div>}
          </div>
        </div>
        <div className="panel">
          <h2><span className="bar-ic" />文件夹导入</h2>
          <div className="hint">选择整个文件夹（含子文件夹），自动挑出支持的格式，按每批 {max} 个依次上传；大批量资料也可打成 zip 压缩包从上面导入。</div>
          <button className="btn ghost" disabled={!!busy} onClick={() => dirRef.current?.click()}>选择文件夹……</button>
          <input ref={dirRef} type="file" multiple hidden onChange={(e) => pickDir(e.target.files)} />
          <h2 style={{ marginTop: 18 }}><span className="bar-ic" />导入说明</h2>
          <ul className="help-list">
            <li><b>Word / PDF / TXT / Markdown</b>：一个文件一篇，标题取文件名，正文自动抽取（扫描件 PDF 标为存疑，待识别）。</li>
            <li><b>CSV / Excel</b>：一行一篇，列名可用 <code>标题、正文、类型、条线、来源、形成日期、标签</code>。<span className="linkish" onClick={template}>下载导入模板</span></li>
            <li><b>ZIP 压缩包</b>：支持子文件夹和中文文件名；包里的 JSON 清单可提供标题、栏目、日期、来源。</li>
            <li><b>自动处理</b>：打标签（主题、问题类型、条线）、摘要、关键词、法规引用、人名机构、日期候选，按栏目编号（{pub ? 'KB-FG / LL / CK' : 'KB-BM'}-年份-序号）；已设置的标签规范会自动套用。</li>
            <li><b>查重</b>：正文完全相同或标题相同的先暂存，由你逐条选择跳过、作为新版本或仍要入库。</li>
          </ul>
        </div>
      </div>
    </div>
  )
}

// ============================ 数据治理 ============================

const GOV_TABS = [{ k: 'q', l: '质检缺口' }, { k: 't', l: '标签治理' }, { k: 'd', l: '重复检测' }, { k: 'a', l: '操作审计' }]

function GapsTab() {
  const kb = useKb()
  const [gap, setGap] = useState('')
  const [page, setPage] = useState(1)
  const [d, setD] = useState<any>(null)
  useEffect(() => { api.get('/kb/governance/gaps', { params: { gap, page, size: 20 } }).then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [gap, page, kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const retagAll = async () => {
    if (!window.confirm('按当前规则重新分析你维护的全部文档并打标签？人工添加或删除过的标签会保留，已设置的标签规范会套用。')) return
    try { const r = await api.post('/kb/governance/retag-all', {}, { timeout: 10 * 60 * 1000 }); kb.toast(`已重新智能打标 ${r.data.count} 篇`, 'ok'); kb.bump() } catch (e) { kb.toast(err(e), 'err') }
  }
  const pages = Math.max(1, Math.ceil((d?.total || 0) / 20))
  return (
    <>
      <div className="cards">
        <div className="card g"><div className="n">{d ? d.all - d.total : '—'}</div><div className="l">完整记录</div></div>
        <div className="card o"><div className="n">{d?.total ?? '—'}</div><div className="l">存在缺口{gap ? `（缺${gap}）` : ''}</div></div>
      </div>
      <div className="panel">
        <div className="row">
          <select value={gap} onChange={(e) => { setGap(e.target.value); setPage(1) }}>
            <option value="">全部缺口</option>{['形成日期', '来源', '条线', '正文'].map((x) => <option key={x} value={x}>缺{x}</option>)}
          </select>
          <span style={{ flex: 1 }} />
          <button className="btn ghost" onClick={retagAll}>↻ 全库智能重打标</button>
        </div>
        <div className="hint">数据不全的条目不参与分析统计，显式标为待补录；请打开原文对照补录，确实无法确定的保持为空，不以猜测补齐。</div>
        <table>
          <thead><tr><th>编号</th><th style={{ minWidth: 260 }}>文档</th><th>缺失信息</th><th>来源 / 原文</th><th>候选日期</th><th>操作</th></tr></thead>
          <tbody>
            {(d?.items || []).map((x: any) => (
              <tr key={x.id}>
                <td className="mono">{x.code}<div><span className={scopeBadge(x.scope)}>{x.scope}</span></div></td>
                <td><span className="title-link" onClick={() => kb.push({ k: 'reader', id: x.id })}>{x.title}</span><div className="mini">{x.doc_type}{x.line ? ` · ${x.line}` : ''}</div></td>
                <td>{x.gaps.map((g: string) => <div key={g}><span className="badge err">缺{g}</span></div>)}</td>
                <td className="mini"><span className="clip" style={{ maxWidth: 200 }} title={x.source}>{x.source || '—'}</span><span className="clip" style={{ maxWidth: 200 }} title={x.filename}>{x.filename || '（无原件）'}</span></td>
                <td className="mini">{x.date_cands?.length ? x.date_cands.slice(0, 3).map((c: string) => <div key={c}>{c}</div>) : '—'}</td>
                <td><button className="btn sm" onClick={() => kb.push({ k: 'fix', doc: x })}>对照原文补录</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {d && !d.items.length && <div className="empty">没有待补录的条目 ✓</div>}
        {d && d.total > 20 && (
          <div className="pager"><span>第 {page} / {pages} 页</span>
            <button className="btn sm ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ 上一页</button>
            <button className="btn sm ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页 ›</button></div>
        )}
      </div>
    </>
  )
}

function TagsTab() {
  const kb = useKb()
  const [d, setD] = useState<any>(null)
  const [q, setQ] = useState('')
  const load = useCallback(() => { api.get('/kb/tags/stats').then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err')) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load() }, [load, kb.tick])
  const remove = async (tag: string) => {
    if (!window.confirm(`从你维护的全部文档中移除标签「${tag}」？文档本身不会删除。`)) return
    try { const r = await api.post('/kb/tags/rename', { tag, new: '' }); kb.toast(`已从 ${r.data.count} 篇移除「${tag}」`, 'ok'); kb.bump() } catch (e) { kb.toast(err(e), 'err') }
  }
  const delAlias = async (a: any) => {
    if (!window.confirm(`删除标签规范「${a.alias} → ${a.canonical}」？已改过的文档不变，只是以后不再自动套用。`)) return
    try { await api.delete(`/kb/tags/aliases/${a.id}`); kb.toast('已删除规范', 'ok'); load() } catch (e) { kb.toast(err(e), 'err') }
  }
  const rows = (d?.tags || []).filter((t: any) => !q || t.tag.includes(q))
  return (
    <div className="panel">
      <div className="hint">标签治理：把同义、错写的标签统一成规范名称（规范名已存在即为合并）。每次规范都会留下一条「原名 → 规范名」，以后新导入、重新智能打标自动套用；只改动你维护的文档。</div>
      <div className="row">
        <button className="btn" onClick={() => kb.push({ k: 'rename', from: '' })}>＋ 新增标签规范（重命名 / 合并）</button>
        <button className="btn ghost" onClick={load}>刷新</button>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="筛选标签…" style={{ width: 180 }} />
        <span className="mini">标签 {d?.tags.length ?? '—'} 个 · 规范 {d?.aliases.length ?? '—'} 条 · 点击热度来自星链云图下钻</span>
      </div>
      {!!d?.aliases.length && (
        <div className="alias-list">
          {d.aliases.map((a: any) => (
            <span key={a.id} className="alias" title={`${a.by} · ${a.created_at}`}>
              {a.alias} → <b>{a.canonical}</b> <span className={scopeBadge(a.scope)}>{a.scope}</span>
              {a.writable && <span className="x" onClick={() => delAlias(a)} title="删除规范">×</span>}
            </span>
          ))}
        </div>
      )}
      <table>
        <thead><tr><th>标签</th><th style={{ width: 110 }}>关联文档（可见）</th><th style={{ width: 90 }}>点击热度</th><th style={{ width: 110 }}>人工确认文档</th><th style={{ width: 220 }}>操作</th></tr></thead>
        <tbody>
          {rows.slice(0, 200).map((t: any) => (
            <tr key={t.tag}>
              <td><span className="tag" onClick={() => kb.push({ k: 'tag', tag: t.tag })}>{t.tag}</span></td>
              <td>{t.n}</td><td>{t.clicks}</td><td>{t.manual}</td>
              <td className="tag-gov-actions">
                <button className="btn sm ghost" onClick={() => kb.push({ k: 'tag', tag: t.tag })}>下钻</button>
                <button className="btn sm ghost" onClick={() => kb.push({ k: 'rename', from: t.tag })}>规范化</button>
                <button className="btn sm ghost-danger" onClick={() => remove(t.tag)}>全库移除</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > 200 && <div className="mini">只显示前 200 个，请用上方筛选。</div>}
      {d && !rows.length && <div className="empty">没有标签</div>}
    </div>
  )
}

function DupsTab() {
  const kb = useKb()
  const [d, setD] = useState<any>(null)
  useEffect(() => { api.get('/kb/governance/duplicates').then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const resolve = async (g: any, action: string) => {
    if (action === 'dedup' && !window.confirm(`保留最早入库的 ${g.docs[0].code}，永久删除其余 ${g.docs.length - 1} 篇（不可恢复）？`)) return
    try {
      const r = await api.post('/kb/governance/duplicates/resolve', { ids: g.docs.map((x: any) => x.id), action })
      kb.toast(action === 'dedup' ? `保留 ${r.data.kept}，删除 ${r.data.deleted} 篇` : `已关联为版本链：${r.data.chain.join(' → ')}`, 'ok')
      kb.bump()
    } catch (e) { kb.toast(err(e), 'err') }
  }
  return (
    <div className="panel">
      <div className="hint">只检查你维护的文档。正文完全相同的可「删除冗余」（保留最早入库的一篇）；标题相同、正文不同的通常是新旧版本，建议「关联为版本链」。</div>
      {!d ? <div className="empty">检测中……</div> : !d.groups.length ? <div className="empty">没有发现重复 ✓</div> : d.groups.map((g: any, i: number) => (
        <div key={i} className="res">
          <div className="t">
            <span className={`badge ${g.level === 'exact' ? 'err' : 'warn'}`}>{g.level === 'exact' ? '正文完全相同' : '标题相同、正文不同'}</span>{' '}
            {g.linked && <span className="badge ok">已关联版本链</span>} <span className="mini">{g.docs.length} 篇</span>
          </div>
          <div className="m">
            {g.docs.map((x: any, j: number) => (
              <div key={x.id}>{j === 0 ? '最早 ' : '　　 '}<span className="mono">{x.code}</span> <span className="linkish" onClick={() => kb.push({ k: 'reader', id: x.id })}>{x.title}</span> · {x.chars} 字 · {x.issue_date || '无日期'} · {x.created_at} 入库</div>
            ))}
          </div>
          <div className="row" style={{ margin: '8px 0 0' }}>
            {g.level === 'exact' && <button className="btn sm danger" onClick={() => resolve(g, 'dedup')}>删除冗余（保留最早）</button>}
            {!g.linked && <button className="btn sm ghost" onClick={() => resolve(g, 'link')}>关联为版本链</button>}
          </div>
        </div>
      ))}
    </div>
  )
}

function AuditTab() {
  const kb = useKb()
  const [d, setD] = useState<any>(null)
  useEffect(() => { api.get('/kb/governance/audit').then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const detail = (v: any) => {
    const n = v?.count ?? v?.docs?.length
    const codes = v?.codes || v?.docs?.map((x: any) => x.code) || v?.chain
    if (v?.from !== undefined) return `${v.from} → ${v.to || '（移除）'}${n != null ? `，${n} 篇` : ''}`
    if (v?.alias) return `${v.alias} → ${v.canonical}`
    return `${n != null ? `${n} 篇 ` : ''}${codes ? codes.slice(0, 6).join('、') + (codes.length > 6 ? '…' : '') : v?.code || v?.scope || ''}`
  }
  return (
    <div className="panel">
      <div className="hint">知识库的导入、编辑、删除、标签规范、导出等操作都记在这里（最近 200 条，只含本部门或公共库的操作）。</div>
      <table>
        <thead><tr><th style={{ width: 150 }}>时间</th><th style={{ width: 110 }}>账号</th><th style={{ width: 130 }}>操作</th><th style={{ width: 170 }}>对象</th><th>详情</th></tr></thead>
        <tbody>
          {(d?.items || []).map((r: any) => (
            <tr key={r.id}><td className="mini">{r.time}</td><td>{r.user}</td><td><span className="badge">{ACTION_NAME[r.action] || r.action}</span></td>
              <td className="mono" style={{ wordBreak: 'break-all' }}>{r.target}</td><td className="mini">{detail(r.detail)}</td></tr>
          ))}
        </tbody>
      </table>
      {d && !d.items.length && <div className="empty">还没有操作记录</div>}
    </div>
  )
}

export function Govern() {
  const kb = useKb()
  const nav = useNavigate()
  const loc = useLocation()
  const t = new URLSearchParams(loc.search).get('t') || 'q'
  if (!kb.meta) return <div className="page"><div className="empty">加载中……</div></div>
  if (!kb.canWrite) return <div className="page"><Head title="数据治理" desc="质检缺口、标签治理、重复检测、操作审计" /><ReadOnly /></div>
  return (
    <div className="page">
      <Head title="数据治理" pill={scopePill(kb.meta)}
        desc={`治理范围：${kb.meta.can_manage_public ? '公共知识库（平台管理员维护）' : `「${kb.meta.dept?.name}」资料库`}。数据不全显式标注，对照原文补录。`} />
      <div className="tabs">
        {GOV_TABS.map((x) => <a key={x.k} className={t === x.k ? 'on' : ''} onClick={() => nav(`/kb/govern?t=${x.k}`, { replace: true })}>{x.l}</a>)}
      </div>
      {t === 'q' && <GapsTab />}
      {t === 't' && <TagsTab />}
      {t === 'd' && <DupsTab />}
      {t === 'a' && <AuditTab />}
    </div>
  )
}

// ============================ 设置 ============================

const EXPORT_COLS = ['编号', '标题', '栏目', '归属', '条线', '来源', '形成日期', '状态', '标签', '字数', '入库时间', '上传人']

export function Settings() {
  const kb = useKb()
  const nav = useNavigate()
  const m = kb.meta
  const [rec, setRec] = useState<any>(null)
  const [sync, setSync] = useState<any>(null)
  const [scope, setScope] = useState('')
  const [busy, setBusy] = useState(false)
  const pub = !!m?.can_manage_public
  useEffect(() => {
    api.get('/recognition/status').then((r) => setRec(r.data)).catch(() => setRec({}))
    if (!m) return
    api.get(pub ? '/regulations/kb-sync' : '/dept-kb').then((r) => setSync(r.data)).catch(() => setSync({}))
  }, [m, pub])
  if (!m) return <div className="page"><div className="empty">加载中……</div></div>
  if (!kb.canWrite) return <div className="page"><Head title="设置" desc="识别引擎、检索索引、数据导出" /><ReadOnly /></div>
  const reindex = async () => {
    setBusy(true)
    try { const r = await api.post('/kb/reindex', {}, { timeout: 10 * 60 * 1000 }); kb.toast(`已重建 ${r.data.count} 篇的检索字段${pub ? '，法规栏目已刷新' : ''}`, 'ok'); kb.bump() } catch (e) { kb.toast(err(e), 'err') } finally { setBusy(false) }
  }
  const exp = async (fmt: string) => {
    const msg = await download('/kb/export', `kb_export.${fmt}`, { fmt, scope })
    kb.toast(msg || '已导出（已写入审计）', msg ? 'err' : 'ok')
  }
  const requestSync = async () => {
    try { await api.post('/regulations/kb-sync/request'); kb.toast('已登记同步请求，部署机下一轮定时同步时执行', 'ok'); setSync((await api.get('/regulations/kb-sync')).data) } catch (e) { kb.toast(err(e), 'err') }
  }
  const st = pub ? sync : sync?.sync
  return (
    <div className="page">
      <Head title="设置" pill={scopePill(m)} desc="识别引擎、全文检索索引、智能体知识库同步、数据导出。" />
      <div className="two-col">
        <div className="panel">
          <h2><span className="bar-ic" />OCR / 识别引擎</h2>
          {!rec ? <div className="mini">读取中……</div> : rec.ocr ? (
            <>
              <div className="kv-line"><span><b>文字识别</b>{rec.ocr.label}</span><span><b>PDF 处理</b>{rec.ocr.pdf_mode}</span><span><b>配置来源</b>{rec.ocr.from}</span></div>
              <div className="kv-line"><span><b>语音转写</b>{rec.asr?.label || '—'}</span></div>
              <div className="mini">扫描件导入后正文缺失的会标为「存疑」；先在「材料识别」里识别出文字，再重新导入。</div>
              {pub && <div className="row" style={{ marginTop: 10 }}><button className="btn sm ghost" onClick={() => nav('/recognition-settings')}>去识别服务设置</button></div>}
            </>
          ) : <div className="mini">无法读取识别服务状态</div>}
        </div>
        <div className="panel">
          <h2><span className="bar-ic" />全文检索索引</h2>
          <div className="mini" style={{ marginBottom: 10 }}>重新计算{pub ? '公共库' : '本部门资料'}每篇的标签检索串、查重指纹、标题规范化、字数与质检状态{pub ? '，并刷新法规库在知识库里的映射' : ''}。导入大批资料或手工改过数据库后使用。</div>
          <button className="btn" disabled={busy} onClick={reindex}>{busy ? '重建中……' : '重建索引'}</button>
        </div>
      </div>
      <div className="panel">
        <h2><span className="bar-ic" />智能体知识库同步</h2>
        {!sync ? <div className="mini">读取中……</div> : pub ? (
          <>
            <div className="kv-line">
              <span><b>法规库最近同步</b>{st?.synced_at || '从未同步'}</span>
              <span><b>部门租户</b>{st?.tenants_in_sync ?? 0} / {st?.tenants?.length ?? 0} 已同步</span>
              <span><b>状态</b>{st?.all_in_sync ? <span className="badge ok">全部一致</span> : <span className="badge warn">有待同步</span>}</span>
              {st?.request && <span><b>同步请求</b>{st.request.at}（{st.request.by}）</span>}
            </div>
            <div className="row"><button className="btn sm" onClick={requestSync}>请求同步到全部租户</button><span className="mini">平台不直接写 Nexent 知识库：登记后由部署机定时同步执行。</span></div>
            {!!st?.tenants?.length && <div className="sync-grid">{st.tenants.map((t: any) => <div key={t.dept_id}><b>{t.name}</b><div className="mini">{t.synced_at || '未同步'} · {t.in_sync ? '一致' : '待同步'}</div></div>)}</div>}
          </>
        ) : sync?.dept ? (
          <>
            <div className="kv-line">
              <span><b>本部门资料</b>{st?.total ?? 0} 篇</span>
              <span><b>已同步</b>{st?.synced ?? 0}</span>
              <span><b>新增 / 变更 / 移除</b>{st?.new ?? 0} / {st?.changed ?? 0} / {Array.isArray(st?.removed) ? st.removed.length : st?.removed ?? 0}</span>
              <span><b>最近同步</b>{st?.synced_at || '从未同步'}</span>
              <span><b>状态</b>{st?.in_sync ? <span className="badge ok">一致</span> : <span className="badge warn">有待同步</span>}</span>
            </div>
            <button className="btn sm ghost" onClick={() => nav('/dept-kb')}>去本部门资料库同步</button>
          </>
        ) : <div className="mini">{sync?.message || '当前账号没有部门资料库'}</div>}
      </div>
      <div className="panel">
        <h2><span className="bar-ic" />数据导出（数据契约）</h2>
        <div className="row">
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="">全部可见</option><option value="public">仅公共库</option><option value="dept">仅本部门</option>
          </select>
          <button className="btn" onClick={() => exp('csv')}>导出 CSV</button>
          <button className="btn ghost" onClick={() => exp('json')}>导出 JSON</button>
        </div>
        <div className="mini">只导出元数据（不含正文和原件），只含当前账号看得到的条目，每次导出写入审计。字段：{EXPORT_COLS.join('、')}。</div>
      </div>
    </div>
  )
}
