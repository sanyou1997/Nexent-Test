import { Fragment, ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../../api/client'
import { View, download, err, scopeBadge, terms, useKb, wordRe } from './ctx'

/** 弹窗外框：有上层窗口时给「返回上一层 / 关闭全部」，否则「关闭」 */
export function Win({ title, crumb, narrow, foot, children }: { title: ReactNode; crumb?: ReactNode; narrow?: boolean; foot?: ReactNode; children: ReactNode }) {
  const kb = useKb()
  return (
    <div className={`modal${narrow ? ' narrow' : ''}`} role="dialog" onMouseDown={(e) => e.stopPropagation()}>
      <h3>{title}{crumb && <span className="crumb">{crumb}</span>}</h3>
      <div className="m-body">{children}</div>
      <div className="m-foot">
        {foot}
        {kb.depth > 1 ? (
          <>
            <button className="btn ghost" onClick={kb.back}>← 返回上一层</button>
            <button className="btn ghost" onClick={kb.closeAll}>关闭全部</button>
          </>
        ) : <button className="btn ghost" onClick={kb.back}>关闭</button>}
      </div>
    </div>
  )
}

/** 关键字高亮 */
export function Hl({ text, words }: { text: string; words: string[] }) {
  const re = wordRe(words)
  if (!re || !text) return <>{text}</>
  return <>{text.split(re).map((p, i) => (i % 2 ? <mark key={i} className="snippet-hit">{p}</mark> : <Fragment key={i}>{p}</Fragment>))}</>
}

const Loading = () => <div className="empty">加载中……</div>

/** 标签输入：点击标签删除，回车 / 逗号添加 */
export function TagBox({ value, onChange, manual = [], disabled, placeholder }: { value: string[]; onChange: (v: string[]) => void; manual?: string[]; disabled?: boolean; placeholder?: string }) {
  const kb = useKb()
  const [inp, setInp] = useState('')
  const add = (raw: string) => {
    const ts = raw.split(/[,，、;；\s]+/).map((x) => x.trim().slice(0, 30)).filter(Boolean)
    if (ts.length) onChange([...value, ...ts.filter((t) => !value.includes(t))])
    setInp('')
  }
  return (
    <div className="tag-editor">
      {value.map((t) => (
        <span key={t} className={`tag x${manual.includes(t) ? ' manual' : ''}`} title={disabled ? '' : '点击移除'}
          onClick={() => !disabled && onChange(value.filter((x) => x !== t))}>{t}</span>
      ))}
      {!disabled && (
        <input list="kb-tag-list" value={inp} placeholder={placeholder || '输入标签，回车添加'} onChange={(e) => setInp(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ',' || e.key === '，') { e.preventDefault(); add(inp) } else if (e.key === 'Backspace' && !inp && value.length) onChange(value.slice(0, -1)) }}
          onBlur={() => inp.trim() && add(inp)} />
      )}
      <datalist id="kb-tag-list">{(kb.meta?.tags || []).slice(0, 300).map((t: any) => <option key={t.tag} value={t.tag} />)}</datalist>
    </div>
  )
}

// ============================ 原文阅读 ============================

function ReaderView({ id: id0, kw: kw0 = '', origin, list }: Extract<View, { k: 'reader' }>) {
  const kb = useKb()
  const [id, setId] = useState(id0)
  const [d, setD] = useState<any>(null)
  const [kwIn, setKwIn] = useState(kw0)
  const [kw, setKw] = useState(kw0)
  const [cur, setCur] = useState(0)
  const body = useRef<HTMLDivElement>(null)
  const load = useCallback((view: boolean) => {
    api.get(`/kb/docs/${id}`, { params: view ? { view: 1 } : {} }).then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err'))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])
  useEffect(() => { setD(null); load(true) }, [load])
  const first = useRef(true)
  useEffect(() => { if (first.current) { first.current = false; return } load(false) }, [kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const ws = useMemo(() => terms(kw), [kw])
  const { paras, total, top } = useMemo(() => {
    const text: string = d?.text || ''
    const re = wordRe(ws)
    let k = 0
    const hits: { i: number; c: number; first: number; text: string }[] = []
    const paras = text.split(/\n+/).filter((x) => x.trim()).map((ln, i) => {
      if (!re) return <div key={i} className="reader-para">{ln}</div>
      const parts = ln.split(re)
      const start = k
      const nodes = parts.map((p, j) => (j % 2 ? <mark key={j} className="reader-hit" data-h={k++}>{p}</mark> : <Fragment key={j}>{p}</Fragment>))
      if (k > start) hits.push({ i, c: k - start, first: start, text: ln })
      return <div key={i} className="reader-para" data-p={i}>{nodes}</div>
    })
    return { paras, total: k, top: [...hits].sort((a, b) => b.c - a.c || a.i - b.i).slice(0, 5) }
  }, [d, ws])
  const go = useCallback((i: number) => {
    const marks = body.current?.querySelectorAll<HTMLElement>('mark.reader-hit')
    if (!marks || !marks.length) return
    const n = ((i % marks.length) + marks.length) % marks.length
    marks.forEach((m) => m.classList.remove('current'))
    marks[n].classList.add('current')
    marks[n].scrollIntoView({ block: 'center', behavior: 'smooth' })
    setCur(n)
  }, [])
  useEffect(() => { setCur(0); if (total) { const t = setTimeout(() => go(0), 90); return () => clearTimeout(t) } return undefined }, [total, paras, go])
  const idx = list ? list.indexOf(id) : -1
  const retag = async () => {
    try { const r = await api.post(`/kb/docs/${id}/retag`); setD(r.data); kb.bump(); kb.toast('已重新智能打标（人工增删的标签保留）', 'ok') } catch (e) { kb.toast(err(e), 'err') }
  }
  const dl = async (url: string, name: string) => { const m = await download(url, name); if (m) kb.toast(m, 'err') }
  const snip = (t: string) => {
    const re = wordRe(ws)
    const m = re ? re.exec(t) : null
    const a = m ? Math.max(0, m.index - 40) : 0
    return (a ? '…' : '') + t.slice(a, a + 150) + (t.length > a + 150 ? '…' : '')
  }
  const ent = d?.entities || {}
  const gap = (v: any) => v || <span className="badge warn">待补录</span>
  return (
    <Win title={d ? d.title : '原文阅读'} crumb={d ? `原文阅读 · ${d.code}` : ''}
      foot={d && (
        <>
          <div className="rf-nav">
            <button className="btn sm ghost" disabled={!total} onClick={() => go(cur - 1)}>↑ 上一个</button>
            <button className="btn sm ghost" disabled={!total} onClick={() => go(cur + 1)}>↓ 下一个</button>
            <span className="count">{total ? `第 ${cur + 1} / ${total} 处` : ws.length ? '原文无命中' : '未高亮'}</span>
            <input value={kwIn} placeholder="原文查找（空格分隔多个词）" onChange={(e) => setKwIn(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') setKw(kwIn) }} />
            <button className="btn sm" onClick={() => setKw(kwIn)}>查找</button>
            <button className="btn sm ghost" onClick={() => { setKw(''); setKwIn('') }}>清除高亮</button>
          </div>
          {list && list.length > 1 && (
            <div className="rf-actions">
              <button className="btn sm ghost" disabled={idx <= 0} onClick={() => setId(list[idx - 1])}>‹ 上一篇</button>
              <button className="btn sm ghost" disabled={idx < 0 || idx >= list.length - 1} onClick={() => setId(list[idx + 1])}>下一篇 ›</button>
            </div>
          )}
        </>
      )}>
      {!d ? <Loading /> : (
        <>
          {origin && <div className="hit-origin">从「{origin.type}：{origin.name}」进入，已自动高亮命中依据，可用底部 ↑ ↓ 逐处跳转。</div>}
          <div className="reader-meta">
            <div><b>编号</b><span className="mono">{d.code}</span> <span className={scopeBadge(d.scope)}>{d.scope === '公共' ? '公共库' : '本部门'}</span></div>
            <div><b>类型 / 条线</b>{d.doc_type} / {d.line || '—'}</div>
            <div><b>来源</b>{gap(d.source)}</div>
            <div><b>形成日期</b>{gap(d.issue_date)}</div>
            <div><b>正文长度</b>{d.chars} 字</div>
            <div><b>OCR 状态</b>{d.chars < 20 ? <span className="badge err">正文缺失，待识别</span> : <span className="badge ok">正文已抽取</span>}</div>
            <div><b>入库</b>{d.created_at}{d.uploader && ` · ${d.uploader}`}</div>
            <div><b>原件</b>{d.has_file ? (d.filename || '有') : '无（仅正文）'}</div>
          </div>
          {d.summary && <div className="summary-box"><b>摘要：</b>{d.summary}</div>}
          {!!d.topics?.length && (
            <div className="topic-line"><b>智能标签：</b>
              {d.topics.slice(0, 8).map((t: any) => <span key={t.tag} className="tag" title={`依据：${(t.evidence || []).join('、')}`} onClick={() => kb.push({ k: 'tag', tag: t.tag })}>{t.tag} · {t.score}</span>)}
            </div>
          )}
          <div className="topic-line"><b>当前标签：</b>
            {(d.tags || []).map((t: string) => <span key={t} className={`tag${d.manual.includes(t) ? ' manual' : ''}`} title={d.manual.includes(t) ? '人工添加' : '智能识别'} onClick={() => kb.push({ k: 'tag', tag: t })}>{t}</span>)}
            {!d.tags?.length && <span className="mini">无</span>}
          </div>
          {Object.entries(ent).filter(([, v]) => (v as string[])?.length).map(([k, v]) => (
            <div key={k} className="topic-line"><b>{k}：</b>
              {(v as string[]).slice(0, 10).map((x) => {
                const name = k === '法规' ? x.replace(/^中华人民共和国/, '').slice(0, 40) : x.trim()
                return <span key={x} className="tag" onClick={() => kb.push({ k: 'entity', key: `${k}:${name}` })}>{x}</span>
              })}
            </div>
          ))}
          {(d.supersedes || d.newer?.length > 0) && (
            <div className="topic-line"><b>版本：</b>
              {d.supersedes && <span>上一版 <span className="linkish" onClick={() => setId(d.supersedes.id)}>{d.supersedes.code} {d.supersedes.title}</span>　</span>}
              {d.newer.map((x: any) => <span key={x.id}>新版 <span className="linkish" onClick={() => setId(x.id)}>{x.code} {x.title}</span>　</span>)}
            </div>
          )}
          <div className="row">
            {d.has_file && <button className="btn sm ghost" onClick={() => dl(`/kb/docs/${d.id}/file`, d.filename || d.title)}>⬇ 下载原件</button>}
            <button className="btn sm ghost" onClick={() => dl(`/kb/docs/${d.id}/text`, `${d.code}.txt`)}>⬇ 下载纯文本正文</button>
            {d.writable && !d.mirror && <button className="btn sm ghost" onClick={retag}>↻ 重新智能打标</button>}
            {d.writable && <button className="btn sm ghost" onClick={() => kb.push({ k: 'detail', id: d.id })}>✎ 编辑元数据</button>}
          </div>
          {top.length > 0 && (
            <div className="hit-summary">
              <h4>命中最多的段落（前 {top.length} 段，点击跳转）</h4>
              {top.map((h) => <div key={h.i} className="snip" onClick={() => go(h.first)}><b>×{h.c}</b>　<Hl text={snip(h.text)} words={ws} /></div>)}
            </div>
          )}
          <div className="reader-body" ref={body}>
            {d.text ? paras : <div className="empty">没有正文（扫描件需先做材料识别，再重新导入）</div>}
          </div>
        </>
      )}
    </Win>
  )
}

// ============================ 下钻：标签 / 实体 ============================

function DocTable({ docs, kw, origin, tag }: { docs: any[]; kw: (d: any) => string; origin: { type: string; name: string }; tag?: string }) {
  const kb = useKb()
  const ids = docs.map((x) => x.id)
  const removeTag = async (d: any) => {
    if (!tag) return
    try { await api.put(`/kb/docs/${d.id}`, { tags: (d.tags || []).filter((t: string) => t !== tag) }); kb.toast(`已从 ${d.code} 移除「${tag}」`, 'ok'); kb.bump() } catch (e) { kb.toast(err(e), 'err') }
  }
  if (!docs.length) return <div className="empty">没有你有权查看的文档</div>
  return (
    <table>
      <thead><tr><th>编号</th><th style={{ minWidth: 220 }}>标题</th><th>类型 / 条线</th><th>日期</th><th>状态</th>{kb.canWrite && <th>操作</th>}</tr></thead>
      <tbody>
        {docs.map((d) => (
          <tr key={d.id}>
            <td className="mono">{d.code}<div><span className={scopeBadge(d.scope)}>{d.scope === '公共' ? '公共' : '本部门'}</span></div></td>
            <td>
              <span className="title-link" onClick={() => kb.push({ k: 'reader', id: d.id, kw: kw(d), origin, list: ids })}>{d.title}</span>
              {d.manual_tag && <span className="manual-mark">人工</span>}
              {!!d.evidence?.length && <div className="mini">依据：{d.evidence.join('、')}</div>}
            </td>
            <td className="nw">{d.doc_type}<div className="mini">{d.line || '—'}</div></td>
            <td className="nw">{d.issue_date || <span className="badge warn">待补录</span>}</td>
            <td className="nw"><span className={`badge ${d.status === '存疑' ? 'warn' : 'ok'}`}>{d.status}</span></td>
            {kb.canWrite && (
              <td className="ops">{d.writable ? (
                <>
                  <button className="btn sm ghost" onClick={() => kb.push({ k: 'tags', id: d.id })}>编辑标签</button>{' '}
                  {tag && <button className="btn sm ghost-danger" onClick={() => removeTag(d)}>移除此标签</button>}
                </>
              ) : <span className="mini">只读</span>}</td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function TagDrillView({ tag }: Extract<View, { k: 'tag' }>) {
  const kb = useKb()
  const nav = useNavigate()
  const [d, setD] = useState<any>(null)
  useEffect(() => { api.get('/kb/tags/detail', { params: { tag } }).then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [tag, kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const removeAll = async () => {
    if (!window.confirm(`从你维护的全部文档中移除标签「${tag}」？文档本身不会删除。`)) return
    try { const r = await api.post('/kb/tags/rename', { tag, new: '' }); kb.toast(`已从 ${r.data.count} 篇文档移除「${tag}」`, 'ok'); kb.bump(); kb.back() } catch (e) { kb.toast(err(e), 'err') }
  }
  return (
    <Win title={`标签下钻：${tag}`} crumb="星链云图 / 标签"
      foot={kb.canWrite && d && (
        <>
          <button className="btn ghost" onClick={() => kb.push({ k: 'rename', from: tag })}>统一标签名称</button>
          <button className="btn ghost-danger" onClick={removeAll}>从所有文档移除该标签</button>
        </>
      )}>
      {!d ? <Loading /> : (
        <>
          <div className="reader-meta">
            <div><b>标签</b><span className="tag">{d.tag}</span></div>
            <div><b>关联文档</b>{d.doc_count} 篇</div>
            <div><b>点击热度</b>{d.clicks} 次</div>
            <div><b>共现标签</b>{d.co_tags.length} 个</div>
          </div>
          {d.co_tags.length > 0 && (
            <div className="topic-line"><b>常一起出现：</b>
              {d.co_tags.map((t: any) => <span key={t.tag} className="tag" onClick={() => kb.push({ k: 'tag', tag: t.tag })}>{t.tag} · {t.n}</span>)}
            </div>
          )}
          <div className="row">
            <button className="btn sm" onClick={() => { kb.closeAll(); nav(`/kb/work?tag=${encodeURIComponent(tag)}`) }}>在工作台中查看</button>
          </div>
          <div className="hint">只列出你有权查看的文档，按形成日期倒序。点击标题打开原文，并自动高亮该标签的命中依据；「人工」表示该标签是人工添加的。</div>
          <DocTable docs={d.docs} tag={tag} origin={{ type: '标签', name: tag }} kw={(x) => [tag, ...(x.evidence || [])].join(' ')} />
        </>
      )}
    </Win>
  )
}

function EntityDrillView({ ekey: k0 }: { ekey: string }) {
  const kb = useKb()
  const [d, setD] = useState<any>(null)
  useEffect(() => { api.get('/kb/entity/detail', { params: { key: k0 } }).then((r) => setD(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [k0, kb.tick]) // eslint-disable-line react-hooks/exhaustive-deps
  const typ = k0.split(':')[0]
  const name = k0.split(':').slice(1).join(':')
  return (
    <Win title={`实体下钻：${name}`} crumb={`星链云图 / ${typ}`}>
      {!d ? <Loading /> : (
        <>
          <div className="reader-meta">
            <div><b>实体</b>{d.name}</div>
            <div><b>类别</b>{d.type}</div>
            <div><b>关联文档</b>{d.doc_count} 篇</div>
            <div><b>点击热度</b>{d.clicks} 次</div>
          </div>
          <div className="hint">关系只表示在同一文档中共同出现，不代表问题线索或预警；实体由正文自动识别，可能不全，请以原文为准。</div>
          {d.co.length > 0 && (
            <div className="topic-line"><b>同篇共现：</b>
              {d.co.map((c: any) => <span key={c.key} className="tag" onClick={() => kb.push({ k: 'entity', key: c.key })}>{c.type === '人物' ? '👤' : c.type === '机构' ? '🏛' : '§'} {c.label} · {c.n}</span>)}
            </div>
          )}
          <DocTable docs={d.docs} origin={{ type: d.type, name: d.name }} kw={() => d.name} />
        </>
      )}
    </Win>
  )
}

// ============================ 编辑：标签 / 详情 ============================

function TagEditView({ id }: { id: number }) {
  const kb = useKb()
  const [d, setD] = useState<any>(null)
  const [tags, setTags] = useState<string[]>([])
  useEffect(() => { api.get(`/kb/docs/${id}`).then((r) => { setD(r.data); setTags(r.data.tags || []) }).catch((e) => kb.toast(err(e), 'err')) }, [id]) // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    try { await api.put(`/kb/docs/${id}`, { tags }); kb.toast('标签已保存（人工增删会保留，重新打标不覆盖）', 'ok'); kb.bump(); kb.back() } catch (e) { kb.toast(err(e), 'err') }
  }
  return (
    <Win narrow title="编辑标签" crumb={d ? `${d.code} · ${d.title}` : ''} foot={d && <button className="btn" onClick={save}>保存标签</button>}>
      {!d ? <Loading /> : (
        <>
          <div className="hint">点击标签移除，输入新标签回车添加（可用逗号一次加多个）。橙色为人工添加的标签。人工增删会被记住，以后「重新智能打标」不会覆盖。</div>
          <TagBox value={tags} onChange={setTags} manual={[...d.manual, ...tags.filter((t) => !(d.tags || []).includes(t))]} />
          {!!d.auto_tags?.length && (
            <div className="topic-line" style={{ marginTop: 12 }}><b>智能识别：</b>
              {d.auto_tags.map((t: string) => <span key={t} className="tag" title="点击加入" onClick={() => !tags.includes(t) && setTags([...tags, t])}>{tags.includes(t) ? '✓ ' : '+ '}{t}</span>)}
            </div>
          )}
          {!!d.removed?.length && <div className="mini">已人工移除：{d.removed.join('、')}</div>}
        </>
      )}
    </Win>
  )
}

function DetailView({ id }: { id: number }) {
  const kb = useKb()
  const [d, setD] = useState<any>(null)
  const [f, setF] = useState<any>({})
  useEffect(() => {
    api.get(`/kb/docs/${id}`).then((r) => {
      const x = r.data
      setD(x)
      setF({ title: x.title, issue_date: x.issue_date, source: x.source, line: x.line, doc_type: x.doc_type, tags: x.tags || [], supersedes_code: x.supersedes?.code || '' })
    }).catch((e) => kb.toast(err(e), 'err'))
  }, [id]) // eslint-disable-line react-hooks/exhaustive-deps
  const ro = !d?.writable
  const typeEditable = d && d.scope === '公共' && !d.mirror && kb.meta?.can_manage_public
  const save = async () => {
    const body: any = { title: f.title, issue_date: f.issue_date, source: f.source, line: f.line, tags: f.tags, supersedes_code: f.supersedes_code }
    if (typeEditable && f.doc_type !== d.doc_type) body.doc_type = f.doc_type
    try { await api.put(`/kb/docs/${id}`, body); kb.toast('已保存', 'ok'); kb.bump(); kb.back() } catch (e) { kb.toast(err(e), 'err') }
  }
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value })
  const lines = [...(kb.meta?.lines || []), ...(d?.scope === '本部门' ? kb.meta?.dept_categories || [] : [])]
  return (
    <Win narrow title={ro ? '文档详情（只读）' : '编辑元数据'} crumb={d ? d.code : ''} foot={d && !ro && <button className="btn" onClick={save}>保存</button>}>
      {!d ? <Loading /> : (
        <>
          <div className="fld"><label>编号</label><input value={d.code} disabled /></div>
          <div className="fld"><label>标题{d.mirror && '（法规标题在法规库维护）'}</label><input value={f.title} onChange={set('title')} disabled={ro || d.mirror} /></div>
          <div className="fld"><label>形成日期</label><input value={f.issue_date} onChange={set('issue_date')} disabled={ro} placeholder="如 2026-12-03" />
            {!ro && !!d.date_cands?.length && <div className="date-cands">{d.date_cands.map((x: string) => <button key={x} onClick={() => setF({ ...f, issue_date: x })}>采纳 {x}</button>)}</div>}
          </div>
          <div className="fld"><label>来源</label><input value={f.source} onChange={set('source')} disabled={ro} placeholder="如 中央纪委国家监委网站" /></div>
          <div className="fld"><label>{d.scope === '本部门' ? '条线 / 分类' : '条线'}</label>
            <input list="kb-line-list" value={f.line} onChange={set('line')} disabled={ro} />
            <datalist id="kb-line-list">{Array.from(new Set(lines)).map((x: string) => <option key={x} value={x} />)}</datalist>
          </div>
          <div className="fld"><label>栏目</label>
            {typeEditable && !ro ? (
              <select value={f.doc_type} onChange={set('doc_type')}>{(kb.meta?.public_types || []).map((t: string) => <option key={t}>{t}</option>)}</select>
            ) : <input value={d.doc_type} disabled />}
          </div>
          <div className="fld"><label>状态（质检规则自动判定：正文不足 20 字为存疑）</label>
            <div><span className={`badge ${d.status === '存疑' ? 'warn' : 'ok'}`}>{d.status}</span> {d.gaps?.length > 0 && <span className="mini">缺：{d.gaps.join('、')}</span>}</div>
          </div>
          <div className="fld"><label>标签</label><TagBox value={f.tags || []} onChange={(v) => setF({ ...f, tags: v })} manual={d.manual} disabled={ro} /></div>
          <div className="fld"><label>版本关联（本篇替代的旧版编号，留空表示无）</label>
            <input value={f.supersedes_code} onChange={set('supersedes_code')} disabled={ro} placeholder="如 KB-CK-2026-0003" />
            {d.newer?.length > 0 && <div className="mini">已被新版替代：{d.newer.map((x: any) => x.code).join('、')}</div>}
          </div>
          <div className="fld"><label>原件 / 正文</label><input value={d.has_file ? `${d.filename || '原件'}（${d.chars} 字正文）` : `无原件，仅正文 ${d.chars} 字`} disabled /></div>
        </>
      )}
    </Win>
  )
}

// ============================ 批量：删除核对 / 加减标签 ============================

function useBrief(ids: number[]) {
  const kb = useKb()
  const [b, setB] = useState<any>(null)
  useEffect(() => { api.post('/kb/brief', { ids }).then((r) => setB(r.data)).catch((e) => kb.toast(err(e), 'err')) }, [ids]) // eslint-disable-line react-hooks/exhaustive-deps
  return b
}

function DelView({ ids, done }: { ids: number[]; done?: () => void }) {
  const kb = useKb()
  const b = useBrief(ids)
  const [ok, setOk] = useState(false)
  const [busy, setBusy] = useState(false)
  const skip = (x: any) => (!x.writable ? '无权维护，跳过' : x.mirror ? '法规库映射，请在法规库处理' : '')
  const doable = (b?.items || []).filter((x: any) => !skip(x))
  const run = async () => {
    setBusy(true)
    try {
      const r = await api.post('/kb/batch', { ids: doable.map((x: any) => x.id), action: 'delete', tags: [] })
      kb.toast(`已删除 ${r.data.done} 篇${r.data.skipped.length ? `，跳过 ${r.data.skipped.length} 篇` : ''}`, 'ok')
      done?.(); kb.bump(); kb.closeAll()
    } catch (e) { kb.toast(err(e), 'err') } finally { setBusy(false) }
  }
  return (
    <Win narrow title="删除确认" crumb={`已勾选 ${ids.length} 篇`}
      foot={b && <button className="btn danger" disabled={!ok || !doable.length || busy} onClick={run}>{busy ? '删除中……' : `确认删除 ${doable.length} 篇`}</button>}>
      {!b ? <Loading /> : (
        <>
          <div className="del-warn">将<b>永久删除</b>下面 {doable.length} 篇文档：原件、正文和标签一并清除，<b>不可恢复</b>；本部门智能体知识库下次同步时也会移除。操作会写入审计（编号和标题）。
            {doable.length < b.items.length && <div>划线的 {b.items.length - doable.length} 篇不会被删除。</div>}
          </div>
          <ol className="del-list">
            {b.items.map((x: any) => <li key={x.id} className={skip(x) ? 'skip' : ''}><span className="mono">{x.code}</span>　{x.title}{skip(x) && <span className="mini">（{skip(x)}）</span>}</li>)}
          </ol>
          {b.missing > 0 && <div className="mini">另有 {b.missing} 篇已不存在。</div>}
          <label className="del-chk"><input type="checkbox" className="chk" checked={ok} onChange={(e) => setOk(e.target.checked)} />
            <span>我已逐条核对上面 {doable.length} 篇的编号和标题，确认永久删除。</span></label>
        </>
      )}
    </Win>
  )
}

function BatchTagView({ action, ids, done }: { action: 'add_tags' | 'remove_tags'; ids: number[]; done?: () => void }) {
  const kb = useKb()
  const b = useBrief(ids)
  const [tags, setTags] = useState<string[]>([])
  const doable = (b?.items || []).filter((x: any) => x.writable)
  const run = async () => {
    try {
      const r = await api.post('/kb/batch', { ids: doable.map((x: any) => x.id), action, tags })
      kb.toast(`${action === 'add_tags' ? '加标签' : '移除标签'}：完成 ${r.data.done} 篇`, 'ok')
      done?.(); kb.bump(); kb.back()
    } catch (e) { kb.toast(err(e), 'err') }
  }
  return (
    <Win narrow title={action === 'add_tags' ? '批量加标签' : '批量移除标签'} crumb={`已勾选 ${ids.length} 篇`}
      foot={b && <button className="btn" disabled={!tags.length || !doable.length} onClick={run}>对 {doable.length} 篇执行</button>}>
      {!b ? <Loading /> : (
        <>
          <div className="hint">{action === 'add_tags' ? '给勾选的文档加上下面的标签（作为人工标签保留）。' : '从勾选的文档中移除下面的标签（记为人工移除，重新打标不会加回）。'}
            {doable.length < b.items.length && ` 其中 ${b.items.length - doable.length} 篇你无权维护，将跳过。`}</div>
          <TagBox value={tags} onChange={setTags} placeholder="输入或选择标签，回车确认" />
          <ol className="del-list">{b.items.map((x: any) => <li key={x.id} className={x.writable ? '' : 'skip'}><span className="mono">{x.code}</span>　{x.title}</li>)}</ol>
        </>
      )}
    </Win>
  )
}

// ============================ 标签规范（改名 / 合并） ============================

function RenameView({ from }: { from: string }) {
  const kb = useKb()
  const [a, setA] = useState(from)
  const [b, setB] = useState('')
  const run = async () => {
    try {
      const r = await api.post('/kb/tags/rename', { tag: a.trim(), new: b.trim() })
      kb.toast(`已规范 ${r.data.count} 篇；以后新导入、重新打标会自动把「${a.trim()}」写成「${b.trim()}」`, 'ok')
      kb.bump(); kb.back()
    } catch (e) { kb.toast(err(e), 'err') }
  }
  return (
    <Win narrow title="标签规范（重命名 / 合并）" foot={<button className="btn" disabled={!a.trim() || !b.trim()} onClick={run}>保存规范</button>}>
      <div className="hint">把一个标签统一改成规范名称；规范名称已存在时即为合并。保存后会留下一条规范「原名 → 规范名」，以后新导入和重新智能打标自动套用。只改动你维护的文档（{kb.meta?.can_manage_public ? '公共库' : `${kb.meta?.dept?.name || '本部门'}资料`}）。</div>
      <div className="fld"><label>原标签</label><input list="kb-tag-list2" value={a} onChange={(e) => setA(e.target.value)} disabled={!!from} placeholder="要被替换的标签" /></div>
      <div className="fld"><label>规范名称</label><input list="kb-tag-list2" value={b} onChange={(e) => setB(e.target.value)} placeholder="统一后的标签名" autoFocus /></div>
      <datalist id="kb-tag-list2">{(kb.meta?.tags || []).slice(0, 300).map((t: any) => <option key={t.tag} value={t.tag}>{t.count} 篇</option>)}</datalist>
    </Win>
  )
}

// ============================ 质检缺口补录 ============================

function FixView({ doc }: { doc: any }) {
  const kb = useKb()
  const [f, setF] = useState({ issue_date: doc.issue_date || '', source: doc.source || '', line: doc.line || '' })
  const save = async () => {
    try { await api.put(`/kb/docs/${doc.id}`, f); kb.toast(`${doc.code} 已补录`, 'ok'); kb.bump(); kb.back() } catch (e) { kb.toast(err(e), 'err') }
  }
  const miss = (k: string) => doc.gaps.includes(k)
  const dl = async () => { const m = await download(`/kb/docs/${doc.id}/file`, doc.filename || doc.title); if (m) kb.toast(m, 'err') }
  return (
    <Win title="对照原文补录" crumb={`${doc.code} · ${doc.title}`}
      foot={(
        <>
          <button className="btn" onClick={save}>保存补录</button>
          <button className="btn ghost" onClick={() => kb.push({ k: 'reader', id: doc.id })}>查看原文</button>
          {doc.has_file && <button className="btn ghost" onClick={dl}>下载原件</button>}
        </>
      )}>
      <div className="gaps-box">
        <div className="gt">缺失信息：{doc.gaps.join('、')}</div>
        请对照下方原文补录，不要凭印象填写；确实无法确定的保持为空，系统会继续标为待补录。
        {miss('正文') && <div>正文缺失：需上传可识别文字的原件（扫描件先做材料识别）后重新导入。</div>}
      </div>
      {doc.summary && <div className="summary-box"><b>摘要：</b>{doc.summary}</div>}
      <div className="fld"><label>形成日期{miss('形成日期') && ' ·（缺）'}</label>
        <input value={f.issue_date} onChange={(e) => setF({ ...f, issue_date: e.target.value })} placeholder="如 2026-12-03" />
        {!!doc.date_cands?.length && <div className="date-cands">{doc.date_cands.map((x: string) => <button key={x} onClick={() => setF({ ...f, issue_date: x })}>采纳 {x}</button>)}</div>}
      </div>
      <div className="fld"><label>来源{miss('来源') && ' ·（缺）'}</label><input value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })} placeholder="发文机关或出处" /></div>
      <div className="fld"><label>条线{miss('条线') && ' ·（缺）'}</label>
        <input list="kb-line-fix" value={f.line} onChange={(e) => setF({ ...f, line: e.target.value })} />
        <datalist id="kb-line-fix">{[...(kb.meta?.lines || []), ...(doc.scope === '本部门' ? kb.meta?.dept_categories || [] : [])].map((x: string) => <option key={x} value={x} />)}</datalist>
      </div>
      <div className="mini" style={{ margin: '4px 0 6px' }}>原文开头（前 1200 字）{doc.filename && ` · ${doc.filename}`}</div>
      <div className="reader-body"><div className="reader-para">{doc.head || '（没有正文）'}</div></div>
    </Win>
  )
}

// ============================ 导入：疑似重复逐条确认 ============================

function DupsView({ items, opts, done }: Extract<View, { k: 'dups' }>) {
  const kb = useKb()
  const [act, setAct] = useState<Record<string, string>>(() => Object.fromEntries(items.map((d) => [d.token, d.level === 'exact' ? 'skip' : 'version'])))
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      const r = await api.post('/kb/import/confirm', { items: items.map((d) => ({ token: d.token, action: act[d.token] || 'skip' })), ...opts })
      kb.toast(`确认完成：入库 ${r.data.added.length} 篇，跳过 ${r.data.skipped} 篇`, 'ok')
      done?.(r.data); kb.bump(); kb.back()
    } catch (e) { kb.toast(err(e), 'err') } finally { setBusy(false) }
  }
  const all = (v: string) => setAct(Object.fromEntries(items.map((d) => [d.token, v])))
  return (
    <Win title="疑似重复：请逐条选择" crumb={`${items.length} 篇`}
      foot={<button className="btn" disabled={busy} onClick={run}>{busy ? '处理中……' : '确认处理'}</button>}>
      <div className="hint">这些文件与库里已有文档的正文完全相同或标题相同，已暂存未入库。「作为新版本」会入库并与旧版建立版本链；「仍要重复入库」不做关联。
        <div style={{ marginTop: 6 }}>全部设为：<span className="linkish" onClick={() => all('skip')}>跳过</span>　<span className="linkish" onClick={() => all('version')}>作为新版本</span>　<span className="linkish" onClick={() => all('force')}>仍要重复入库</span></div>
      </div>
      {items.map((d) => (
        <div key={d.token} className="res">
          <div className="t">{d.title} <span className={`badge ${d.level === 'exact' ? 'err' : 'warn'}`}>{d.level === 'exact' ? '正文完全相同' : '标题相同'}</span></div>
          <div className="m">待导入：{d.file}<br />库里已有：<span className="mono">{d.existing.code}</span> {d.existing.title}（{d.existing.created_at} 入库）</div>
          <div className="row" style={{ margin: '6px 0 0' }}>
            {[['skip', '跳过'], ['version', '作为新版本'], ['force', '仍要重复入库']].map(([v, l]) => (
              <label key={v}><input type="radio" name={`dup-${d.token}`} checked={act[d.token] === v} onChange={() => setAct({ ...act, [d.token]: v })} />{l}</label>
            ))}
          </div>
        </div>
      ))}
    </Win>
  )
}

export function ViewHost({ v }: { v: View }) {
  switch (v.k) {
    case 'reader': return <ReaderView {...v} />
    case 'tag': return <TagDrillView {...v} />
    case 'entity': return <EntityDrillView ekey={v.key} />
    case 'tags': return <TagEditView id={v.id} />
    case 'detail': return <DetailView id={v.id} />
    case 'del': return <DelView ids={v.ids} done={v.done} />
    case 'batchTag': return <BatchTagView action={v.action} ids={v.ids} done={v.done} />
    case 'rename': return <RenameView from={v.from} />
    case 'fix': return <FixView doc={v.doc} />
    case 'dups': return <DupsView {...v} />
    default: return null
  }
}
