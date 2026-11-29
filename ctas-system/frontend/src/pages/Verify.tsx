import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, Button, Card, Empty, Input, Popconfirm, Progress, Radio, Segmented, Select, Space, Spin, Steps, Switch, Tabs,
  Tag, Tooltip, Typography, Upload, message,
} from 'antd'
import {
  ArrowRightOutlined, CheckOutlined, CloseOutlined, DatabaseOutlined, DeleteOutlined, DownloadOutlined,
  EditOutlined, FileSearchOutlined, FileTextOutlined, InboxOutlined, MergeCellsOutlined, ReloadOutlined,
  RobotOutlined, RollbackOutlined, SaveOutlined, SnippetsOutlined, ThunderboltOutlined, CloseCircleOutlined,
  WarningOutlined, InfoCircleOutlined,
} from '@ant-design/icons'
import { api, errMsg } from '../api/client'
import PageHeader from '../components/PageHeader'
import { AssistantDock } from '../components/nexent/ToolAssistant'
import GongwenPreview from './verify/GongwenPreview'
import { RuleLibraryDrawer, TemplateLibraryDrawer } from './verify/Libraries'
import {
  Block, CheckItem, CheckResult, DiffOp, ImportResult, OutputOptions, Role, Suggestion,
  ROLE_GROUPS, ROLE_LABEL, ROLE_SHORT, ROLE_TONE, SAMPLE_TEXT, diffChars,
} from './verify/gongwen'
import './verify/verify.css'

// 文书校验 · 公文规范化工作台：导入素材 → 要素识别与规范修正 → 校验 / 智能校对 → GB/T 9704 版式 Word

const LEVEL = {
  error: { label: '必须修正', color: 'red', icon: <CloseCircleOutlined style={{ color: '#b91c1c' }} /> },
  warn: { label: '建议修正', color: 'orange', icon: <WarningOutlined style={{ color: '#b45309' }} /> },
  info: { label: '提示', color: 'blue', icon: <InfoCircleOutlined style={{ color: '#1d4ed8' }} /> },
} as const

const ACCEPT = '.docx,.pdf,.txt,.md,.jpg,.jpeg,.png,.bmp'

function countOf(s: string, sub: string) {
  if (!sub) return 0
  let n = 0
  let i = s.indexOf(sub)
  while (i >= 0) { n++; i = s.indexOf(sub, i + sub.length) }
  return n
}

function DiffView({ ops }: { ops: DiffOp[] }) {
  return <>{ops.map(([op, t], i) => (op === '=' ? <span key={i}>{t}</span>
    : <span key={i} className={op === '-' ? 'gw-del' : 'gw-ins'}>{t}</span>))}</>
}

function Marked({ text, items, activeKey, onPick }: {
  text: string; items: (CheckItem & { key: number })[]; activeKey: number | null; onPick: (k: number) => void
}) {
  const hits = items.filter((i) => i.start >= 0 && i.end > i.start).sort((a, b) => a.start - b.start)
  if (!hits.length) return <>{text}</>
  const out: JSX.Element[] = []
  let cur = 0
  for (const h of hits) {
    const s = Math.max(cur, h.start)
    const e = Math.min(text.length, h.end)
    if (e <= s) continue
    if (s > cur) out.push(<span key={`t${cur}`}>{text.slice(cur, s)}</span>)
    out.push(<mark key={`m${s}`} title={h.message} onClick={(ev) => { ev.stopPropagation(); onPick(h.key) }}
      className={`vmark vmark-${h.level}${h.key === activeKey ? ' vmark-active' : ''}`}>{text.slice(s, e)}</mark>)
    cur = e
  }
  if (cur < text.length) out.push(<span key="tail">{text.slice(cur)}</span>)
  return <>{out}</>
}

async function blobError(e: any): Promise<string> {
  const d = e?.response?.data
  if (d instanceof Blob) {
    try { return JSON.parse(await d.text()).detail || '请求失败' } catch { return '请求失败' }
  }
  return errMsg(e)
}

export default function Verify() {
  const [step, setStep] = useState(0)
  const [importing, setImporting] = useState(false)
  const [paste, setPaste] = useState('')
  const [docs, setDocs] = useState<{ id: number; title: string }[]>([])

  const [sess, setSess] = useState<ImportResult | null>(null)
  const [blocks, setBlocks] = useState<Block[]>([])
  const [check, setCheck] = useState<CheckResult | null>(null)
  const [checking, setChecking] = useState(false)
  const [removed, setRemoved] = useState<string[]>([])

  const [activeBlock, setActiveBlock] = useState<number | null>(null)
  const [activeItem, setActiveItem] = useState<number | null>(null)
  const [editing, setEditing] = useState<number | null>(null)
  const [editText, setEditText] = useState('')
  const [showDiff, setShowDiff] = useState(true)
  const [tab, setTab] = useState('issues')
  const [levelFilter, setLevelFilter] = useState<'all' | 'error' | 'warn' | 'info'>('all')

  const [aiLoading, setAiLoading] = useState(false)
  const [ai, setAi] = useState<{ ok: boolean; note: string; suggestions: Suggestion[]; issues: CheckItem[] } | null>(null)
  const [aiState, setAiState] = useState<Record<number, 'accepted' | 'ignored' | 'stale'>>({})

  const [opts, setOpts] = useState<OutputOptions>({
    layout: 'body', org_mark: '', doc_no: '', signer: '', seal: true, fonts: 'gb2312', page_number: true,
  })
  const [exporting, setExporting] = useState<string | null>(null)
  const [rulesOpen, setRulesOpen] = useState(false)
  const [tplOpen, setTplOpen] = useState(false)
  const rowRefs = useRef<Record<number, HTMLDivElement | null>>({})

  useEffect(() => { api.get('/documents/lite').then(({ data }) => setDocs(data)).catch(() => {}) }, [])

  // ---------------------------------------------------------------- 导入
  const doImport = async (p: { file?: File; text?: string; docId?: number }) => {
    if (!p.file && !p.docId && !(p.text || '').trim()) { message.warning('请上传素材或粘贴文书全文'); return }
    setImporting(true)
    try {
      const fd = new FormData()
      if (p.file) fd.append('file', p.file)
      else if (p.docId) fd.append('doc_id', String(p.docId))
      else fd.append('text', p.text || '')
      const { data } = await api.post<ImportResult>('/verify/standardize/import', fd, { timeout: 300000 })
      setSess(data)
      setBlocks(data.blocks)
      setCheck(data.check)
      setRemoved([])
      setAi(null)
      setAiState({})
      setActiveBlock(null)
      setActiveItem(null)
      setEditing(null)
      setTab('issues')
      setOpts((o) => ({ ...o, layout: data.header.org_mark ? 'redhead' : 'body', org_mark: data.header.org_mark,
        doc_no: data.header.doc_no, signer: data.header.signer }))
      setStep(1)
      const fixes = data.fix_summary.reduce((s, x) => s + x.count, 0)
      message.success(`已识别 ${data.blocks.length} 段，自动规范 ${fixes} 处`)
    } catch (e) { message.error(errMsg(e)) } finally { setImporting(false) }
  }

  // ---------------------------------------------------------------- 修改后重新校验
  const recheck = async (next: Block[]) => {
    setBlocks(next)
    setChecking(true)
    try {
      const { data } = await api.post('/verify/standardize/check', { blocks: next })
      setBlocks(data.blocks)
      setCheck(data.check)
    } catch (e) { message.error(errMsg(e)) } finally { setChecking(false) }
  }
  const update = (i: number, patch: Partial<Block>) => recheck(blocks.map((b, k) => (k === i ? { ...b, ...patch } : b)))

  /** 段落增删后，智能校对建议的段号随之调整（失效的标记为过期） */
  const shiftAi = (map: (i: number) => number) => {
    if (!ai) return
    const st = { ...aiState }
    const sugg = ai.suggestions.map((s) => {
      const nb = map(s.block)
      if (nb < 0 && !st[s.id]) st[s.id] = 'stale'
      return { ...s, block: nb }
    })
    setAi({ ...ai, suggestions: sugg })
    setAiState(st)
  }
  const removeBlock = (i: number) => {
    const b = blocks[i]
    setRemoved((r) => [...r, b.kind === 'table' ? '（表格）' : (b.orig || b.text)])
    shiftAi((k) => (k === i ? -1 : k > i ? k - 1 : k))
    setActiveBlock(null)
    recheck(blocks.filter((_, k) => k !== i))
  }
  const mergeNext = (i: number) => {
    const a = blocks[i]
    const b = blocks[i + 1]
    if (!b || a.kind !== 'p' || b.kind !== 'p') return
    const merged: Block = { ...a, text: a.text + b.text, orig: a.orig + b.orig, edited: true,
      reasons: [...new Set([...(a.reasons || []), ...(b.reasons || [])])], ai_edits: [...(a.ai_edits || []), ...(b.ai_edits || [])] }
    shiftAi((k) => (k === i + 1 ? -1 : k > i + 1 ? k - 1 : k))
    recheck(blocks.flatMap((x, k) => (k === i ? [merged] : k === i + 1 ? [] : [x])))
  }
  const saveEdit = (i: number) => {
    const b = blocks[i]
    setEditing(null)
    if (editText === b.text) return
    update(i, { text: editText, edited: true })
  }
  const restore = (i: number) => update(i, { text: blocks[i].orig, reasons: [], ai_edits: [], edited: false, locked: true })

  // ---------------------------------------------------------------- 智能校对
  const runAi = async () => {
    setAiLoading(true)
    setTab('ai')
    try {
      const { data } = await api.post('/verify/standardize/proofread', { blocks }, { timeout: 600000 })
      setAi(data)
      setAiState({})
      if (!data.ok) message.warning(data.note)
      else message.success(`智能校对完成：${data.suggestions.length} 条修改建议`)
    } catch (e) { message.error(errMsg(e)) } finally { setAiLoading(false) }
  }
  const accept = (list: Suggestion[]) => {
    const next = blocks.map((b) => ({ ...b }))
    const st = { ...aiState }
    let n = 0
    for (const s of list) {
      const b = next[s.block]
      if (!b || b.kind !== 'p' || countOf(b.text, s.before) !== 1) { st[s.id] = 'stale'; continue }
      b.text = b.text.replace(s.before, s.after)
      b.ai_edits = [...(b.ai_edits || []), { before: s.before, after: s.after, reason: s.reason, type: s.type }]
      st[s.id] = 'accepted'
      n++
    }
    setAiState(st)
    if (n) { recheck(next); message.success(`已采纳 ${n} 条`) } else message.warning('原文已变化，建议无法定位，请人工修改')
  }

  // ---------------------------------------------------------------- 输出
  const download = async (kind: 'docx' | 'report') => {
    if (kind === 'docx' && opts.layout === 'redhead' && !opts.org_mark.trim()) { message.warning('红头文件请填写发文机关标志'); return }
    setExporting(kind)
    try {
      const res = await api.post('/verify/standardize/export', {
        blocks, options: opts, kind, source: sess?.source, score_before: sess?.score_before, removed, warnings: sess?.warnings,
      }, { responseType: 'blob', timeout: 120000 })
      const m = /filename\*=UTF-8''([^;]+)/.exec(res.headers['content-disposition'] || '')
      const name = m ? decodeURIComponent(m[1]) : (kind === 'report' ? '修改说明.docx' : '公文.docx')
      const url = URL.createObjectURL(res.data)
      const a = document.createElement('a')
      a.href = url
      a.download = name
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 3000)
    } catch (e) { message.error(await blobError(e)) } finally { setExporting(null) }
  }
  const saveToLibrary = async () => {
    setExporting('save')
    try {
      const { data } = await api.post('/verify/standardize/save', { blocks, options: opts })
      message.success(`已存入文书库：${data.title}（可在「文书起草」中查看版本与导出）`)
    } catch (e) { message.error(errMsg(e)) } finally { setExporting(null) }
  }

  // ---------------------------------------------------------------- 派生数据
  const items = useMemo(() => (check?.items ?? []).map((it, key) => ({ ...it, key })), [check])
  const byBlock = useMemo(() => {
    const m: Record<number, typeof items> = {}
    for (const it of items) if (it.block >= 0) (m[it.block] ||= []).push(it)
    return m
  }, [items])
  const shown = items.filter((i) => levelFilter === 'all' || i.level === levelFilter)
  const changed = blocks.map((b, i) => ({ b, i })).filter(({ b }) => b.kind === 'p' && b.orig !== b.text)
  const has = (r: Role) => blocks.some((b) => b.role === r)
  const count = (rs: Role[]) => blocks.filter((b) => rs.includes(b.role)).length
  const pendingAi = (ai?.suggestions ?? []).filter((s) => !aiState[s.id])
  const draftText = blocks.filter((b) => b.kind === 'p').map((b) => b.text).join('\n')

  const pick = (bi: number, itemKey: number | null = null) => {
    setActiveBlock(bi)
    setActiveItem(itemKey)
    rowRefs.current[bi]?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }

  // ---------------------------------------------------------------- 视图
  const header = (
    <PageHeader icon={<FileSearchOutlined />} title="文书校验 · 公文规范化"
      subtitle="导入素材 → 识别公文要素 → 规范标点、序数、日期 → 校验与智能校对 → 输出符合 GB/T 9704—2012 的 Word"
      extra={<Space wrap>
        <Button icon={<SnippetsOutlined />} onClick={() => setTplOpen(true)}>文书模板库</Button>
        <Button icon={<DatabaseOutlined />} onClick={() => setRulesOpen(true)}>质检规则库</Button>
        {sess && <Button icon={<ReloadOutlined />} onClick={() => setStep(0)}>重新导入</Button>}
      </Space>} />
  )

  const stepImport = (
    <div className="gw-import">
      <div className="gw-import-grid">
        <Upload.Dragger accept={ACCEPT} showUploadList={false} disabled={importing}
          customRequest={({ file }) => doImport({ file: file as File })} className="gw-dragger">
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p className="ant-upload-text">拖入或点击上传素材</p>
          <p className="ant-upload-hint">Word（.docx）· PDF · 文本 / Markdown · 图片（.jpg / .png，经识别服务识别）<br />
            旧版 .doc / .wps 请先另存为 .docx；单个文件不超过 20MB</p>
        </Upload.Dragger>
        <div className="gw-paste">
          <Input.TextArea value={paste} onChange={(e) => setPaste(e.target.value)} disabled={importing}
            placeholder={'或者把文书全文粘贴到这里\n\n可以直接粘贴网页、PDF 复制出来的文字：被截断的行会自动合并成段落'} />
          <Space wrap style={{ marginTop: 8 }}>
            <Button type="primary" icon={<ThunderboltOutlined />} loading={importing} onClick={() => doImport({ text: paste })}>校验并规范化</Button>
            <Button onClick={() => setPaste(SAMPLE_TEXT)}>载入示例素材</Button>
            <Select style={{ width: 240 }} placeholder="从文书库导入" allowClear showSearch optionFilterProp="label"
              options={docs.map((d) => ({ value: d.id, label: d.title }))} disabled={importing}
              onChange={(v) => v && doImport({ docId: v as number })} />
          </Space>
        </div>
      </div>
      {importing && <Alert type="info" showIcon style={{ marginTop: 12 }} message="正在解析素材、识别公文要素并校验……PDF 扫描件与图片需要文字识别，可能需要几十秒。" />}
      <div className="gw-flow">
        {[['识别要素', '版头、标题、主送机关、层次标题、附件说明、署名、成文日期、附注、版记'],
          ['规范修正', '标点、层次序数、成文日期、发文字号、空格与全角数字等确定性修正，逐段可还原'],
          ['校验', '要素缺失、序数跳号、行文规则、条款引用（对照法规库）、质检规则；可调用智能体校对错别字与语病'],
          ['输出', 'A4、22 行 × 28 字、标题二号小标宋、正文三号仿宋、落款与页码按 GB/T 9704—2012 编排的 Word，附修改说明']]
          .map(([t, d], i) => (
            <div key={t} className="gw-flow-item"><div className="gw-flow-no">{i + 1}</div><div><b>{t}</b><div className="gw-muted">{d}</div></div></div>
          ))}
      </div>
    </div>
  )

  const summary = sess && check && (
    <Card size="small" className="gw-summary">
      <div className="gw-summary-row">
        <div className="gw-score">
          <Progress type="circle" size={64} percent={sess.score_before} format={(p) => `${p}`} strokeColor="#94a3b8" />
          <ArrowRightOutlined style={{ color: '#94a3b8' }} />
          <Progress type="circle" size={76} percent={check.score} format={(p) => `${p}分`}
            strokeColor={check.score >= 85 ? '#15803d' : check.score >= 60 ? '#b45309' : '#b91c1c'} />
          <div className="gw-muted" style={{ maxWidth: 96 }}>规范化前 → 当前得分</div>
        </div>
        <div className="gw-summary-mid">
          <div className="gw-muted" style={{ marginBottom: 4 }}>
            {sess.source.name} · {blocks.length} 段 · {check.stats.chars} 字 · 自动规范 {sess.fix_summary.reduce((s, x) => s + x.count, 0)} 处
          </div>
          <Space size={[4, 6]} wrap>
            {[['标题', has('title')], ['主送机关', has('recipient')], ['署名', has('signature')], ['成文日期', has('date')],
              ['附件说明', has('attachment')], ['版头', has('org_mark') || has('doc_no')], ['版记', has('cc') || has('imprint')]]
              .map(([l, ok]) => <Tag key={l as string} color={ok ? 'green' : 'default'} icon={ok ? <CheckOutlined /> : undefined}>{l as string}</Tag>)}
            <Tag>层次标题 {count(['h1', 'h2', 'h3', 'h4'])}</Tag>
            <Tag>正文 {count(['body'])} 段</Tag>
            <Tag color="red">必须修正 {check.stats.errors}</Tag>
            <Tag color="orange">建议修正 {check.stats.warns}</Tag>
          </Space>
        </div>
        <Space wrap>
          <Button icon={<RobotOutlined />} loading={aiLoading} onClick={runAi}>智能校对</Button>
          <Button type="primary" icon={<FileTextOutlined />} onClick={() => setStep(2)}>输出公文</Button>
        </Space>
      </div>
      {sess.warnings.map((w) => <Alert key={w} type="warning" showIcon message={w} style={{ marginTop: 8 }} />)}
    </Card>
  )

  const roleOptions = ROLE_GROUPS.map((g) => ({ label: g.label, options: g.roles.map((r) => ({ value: r, label: ROLE_LABEL[r] })) }))

  const structure = (
    <div className="gw-blocks-wrap">
      <div className="gw-blocks-bar">
        <Typography.Text strong>公文结构</Typography.Text>
        <span className="gw-muted">左侧标签是识别出的要素，识别有误可直接改；点击段落可编辑</span>
        <span style={{ flex: 1 }} />
        <Space size={4}><Switch size="small" checked={showDiff} onChange={setShowDiff} /><span className="gw-muted">显示修改痕迹</span></Space>
        {checking && <Spin size="small" />}
      </div>
      <div className="gw-blocks">
        {blocks.map((b, i) => {
          const its = byBlock[i] || []
          const worst = its.find((x) => x.level === 'error') ? 'error' : its.find((x) => x.level === 'warn') ? 'warn' : null
          const ops = showDiff && b.kind === 'p' && b.orig !== b.text ? diffChars(b.orig, b.text) : null
          return (
            <div key={i} ref={(el) => { rowRefs.current[i] = el }}
              className={`gw-row${activeBlock === i ? ' active' : ''}${worst ? ` has-${worst}` : ''}`}
              onClick={() => setActiveBlock(i)}>
              <div className="gw-row-idx">{i + 1}</div>
              <div onClick={(e) => e.stopPropagation()}>
                {b.kind === 'table' ? <Tag color="magenta">表格</Tag> : (
                  <Select size="small" variant="borderless" value={b.role} popupMatchSelectWidth={210} className={`gw-role gw-role-${ROLE_TONE[b.role]}`}
                    options={roleOptions} labelRender={() => ROLE_SHORT[b.role]}
                    onChange={(v) => update(i, { role: v as Role, renorm: true, locked: false })} />
                )}
              </div>
              <div className={`gw-row-text gw-t-${b.role}`}>
                {b.kind === 'table' ? (
                  <table className="gw-mini-table"><tbody>
                    {(b.rows || []).slice(0, 8).map((r, ri) => <tr key={ri}>{r.map((c, ci) => <td key={ci}>{c}</td>)}</tr>)}
                  </tbody></table>
                ) : editing === i ? (
                  <div onClick={(e) => e.stopPropagation()}>
                    <Input.TextArea autoSize={{ minRows: 1, maxRows: 10 }} value={editText} autoFocus
                      onChange={(e) => setEditText(e.target.value)} />
                    <Space style={{ marginTop: 6 }}>
                      <Button size="small" type="primary" onClick={() => saveEdit(i)}>保存</Button>
                      <Button size="small" onClick={() => setEditing(null)}>取消</Button>
                    </Space>
                  </div>
                ) : ops ? <DiffView ops={ops} /> : (
                  <Marked text={b.text} items={its} activeKey={activeItem} onPick={(k) => { setTab('issues'); pick(i, k) }} />
                )}
                {(b.reasons?.length || b.ai_edits?.length || b.edited) && editing !== i ? (
                  <div className="gw-reasons">
                    {(b.reasons || []).map((r) => <span key={r}>{r}</span>)}
                    {(b.ai_edits || []).map((e, k) => <span key={`a${k}`} className="ai">智能校对：{e.reason || `${e.before}→${e.after}`}</span>)}
                    {b.edited && <span className="manual">人工修改</span>}
                  </div>
                ) : null}
              </div>
              <div className="gw-row-actions" onClick={(e) => e.stopPropagation()}>
                {b.kind === 'p' && <Tooltip title="编辑"><Button size="small" type="text" icon={<EditOutlined />}
                  onClick={() => { setEditing(i); setEditText(b.text) }} /></Tooltip>}
                {b.kind === 'p' && b.orig !== b.text && <Tooltip title="还原为原文"><Button size="small" type="text" icon={<RollbackOutlined />} onClick={() => restore(i)} /></Tooltip>}
                {b.kind === 'p' && blocks[i + 1]?.kind === 'p' && <Tooltip title="与下一段合并"><Button size="small" type="text" icon={<MergeCellsOutlined />} onClick={() => mergeNext(i)} /></Tooltip>}
                <Popconfirm title="删除这一段？" onConfirm={() => removeBlock(i)}>
                  <Tooltip title="删除"><Button size="small" type="text" danger icon={<DeleteOutlined />} /></Tooltip>
                </Popconfirm>
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )

  const issuesTab = (
    <div>
      <Segmented size="small" value={levelFilter} onChange={(v) => setLevelFilter(v as typeof levelFilter)} style={{ marginBottom: 8 }}
        options={[{ label: `全部 ${items.length}`, value: 'all' }, { label: `必须修正 ${check?.stats.errors ?? 0}`, value: 'error' },
          { label: `建议修正 ${check?.stats.warns ?? 0}`, value: 'warn' }, { label: `提示 ${check?.stats.infos ?? 0}`, value: 'info' }]} />
      {!shown.length && <Empty description={items.length ? '该级别没有问题' : '没有发现问题'} />}
      {shown.map((it) => (
        <div key={it.key} className={`gw-issue${activeItem === it.key ? ' active' : ''}`}
          onClick={() => (it.block >= 0 ? pick(it.block, it.key) : setActiveItem(it.key))}>
          {LEVEL[it.level].icon}
          <div style={{ flex: 1 }}>
            <div>{it.locate && <Tag style={{ marginRight: 4 }}>{it.locate}</Tag>}{it.message}</div>
            <div className="gw-muted">{it.category} · {LEVEL[it.level].label}</div>
          </div>
        </div>
      ))}
    </div>
  )

  const fixesTab = sess && (
    <div>
      <Alert type="success" showIcon style={{ marginBottom: 8 }}
        message="以下为确定性规范修正（不改变文意）；不需要的可在左侧逐段「还原为原文」。" />
      <Space size={[4, 6]} wrap style={{ marginBottom: 10 }}>
        {sess.fix_summary.map((f) => <Tag key={f.desc} color="blue">{f.type}：{f.desc} ×{f.count}</Tag>)}
      </Space>
      {!changed.length && <Empty description="没有文字改动" />}
      {changed.map(({ b, i }) => {
        const ops = diffChars(b.orig, b.text)
        return (
          <div key={i} className="gw-issue" onClick={() => pick(i)}>
            <Tag>第{i + 1}段</Tag>
            <div style={{ flex: 1 }}>
              <div className="gw-diff-line">{ops ? <DiffView ops={ops} /> : b.text}</div>
              <div className="gw-muted">{[...(b.reasons || []), ...(b.ai_edits || []).map((e) => `智能校对：${e.reason}`), ...(b.edited ? ['人工修改'] : [])].join('；')}</div>
            </div>
            <Button size="small" type="link" onClick={(e) => { e.stopPropagation(); restore(i) }}>还原</Button>
          </div>
        )
      })}
      {removed.length > 0 && <Alert type="info" style={{ marginTop: 8 }} message={`已删除 ${removed.length} 段，会写入修改说明`} />}
    </div>
  )

  const aiTab = (
    <div>
      <Alert type="info" showIcon style={{ marginBottom: 8 }}
        message="调用 Nexent「文书审查」场景智能体，查找错别字、的地得、语病、标点和前后不一致。建议锚定到原文片段，逐条采纳；不改事实、人名、数字和条款号。" />
      <Space style={{ marginBottom: 8 }}>
        <Button type="primary" icon={<RobotOutlined />} loading={aiLoading} onClick={runAi}>{ai ? '重新校对' : '开始智能校对'}</Button>
        {pendingAi.length > 1 && <Button onClick={() => accept(pendingAi)}>全部采纳（{pendingAi.length}）</Button>}
      </Space>
      {aiLoading && <Alert type="info" message="智能体正在逐段校对，一般需要 10–90 秒……" />}
      {ai && <div className="gw-muted" style={{ margin: '4px 0 8px' }}>{ai.note}</div>}
      {ai && ai.ok && !ai.suggestions.length && <Empty description="未发现需要修改的文字" />}
      {(ai?.suggestions ?? []).map((s) => {
        const st = aiState[s.id]
        return (
          <div key={s.id} className={`gw-issue${st ? ' done' : ''}`} onClick={() => s.block >= 0 && pick(s.block)}>
            <Tag color="purple">{s.type}</Tag>
            <div style={{ flex: 1 }}>
              <div>{s.block >= 0 && <Tag>第{s.block + 1}段</Tag>}<span className="gw-del">{s.before}</span> → <span className="gw-ins">{s.after}</span></div>
              <div className="gw-muted">{s.reason}</div>
            </div>
            {st ? <Tag>{st === 'accepted' ? '已采纳' : st === 'ignored' ? '已忽略' : '原文已变化'}</Tag> : (
              <Space size={2} onClick={(e) => e.stopPropagation()}>
                <Button size="small" type="link" icon={<CheckOutlined />} onClick={() => accept([s])}>采纳</Button>
                <Button size="small" type="link" icon={<CloseOutlined />} onClick={() => setAiState({ ...aiState, [s.id]: 'ignored' })}>忽略</Button>
              </Space>
            )}
          </div>
        )
      })}
      {(ai?.issues ?? []).map((it, k) => (
        <div key={`i${k}`} className="gw-issue" onClick={() => it.block >= 0 && pick(it.block)}>
          {LEVEL[it.level]?.icon}<div style={{ flex: 1 }}>{it.block >= 0 && <Tag>第{it.block + 1}段</Tag>}{it.message}</div>
        </div>
      ))}
    </div>
  )

  const styleTab = sess && sess.style_issues.length > 0 && (
    <div>
      <Alert type="success" showIcon style={{ marginBottom: 8 }}
        message={`原稿有 ${sess.style_issues.length} 处字体、字号、行距或页边距不符合公文格式。输出 Word 时按 GB/T 9704—2012 重新排版，无需手工修改。`} />
      {sess.style_issues.slice(0, 200).map((s, k) => (
        <div key={k} className="gw-issue plain">{s.locate && <Tag>{s.locate}</Tag>}<span>{s.message}</span></div>
      ))}
    </div>
  )

  const stepWork = sess && (
    <>
      {summary}
      <div className="gw-work">
        {structure}
        <Card size="small" className="gw-side">
          <Tabs size="small" activeKey={tab} onChange={setTab} items={[
            { key: 'issues', label: `问题 ${(check?.stats.errors ?? 0) + (check?.stats.warns ?? 0)}`, children: issuesTab },
            { key: 'fixes', label: `规范修正 ${changed.length}`, children: fixesTab },
            { key: 'ai', label: `智能校对${pendingAi.length ? ` ${pendingAi.length}` : ''}`, children: aiTab },
            ...(styleTab ? [{ key: 'style', label: `原稿排版 ${sess.style_issues.length}`, children: styleTab }] : []),
          ]} />
        </Card>
      </div>
    </>
  )

  const stepOutput = sess && (
    <div className="gw-output">
      <Card size="small" className="gw-options" title="输出设置">
        <div className="gw-opt">
          <div className="gw-opt-label">版式</div>
          <Radio.Group value={opts.layout} onChange={(e) => setOpts({ ...opts, layout: e.target.value })}>
            <Space direction="vertical">
              <Radio value="body">主体规范稿（不含版头，用于单位模板套红）</Radio>
              <Radio value="redhead">红头文件（发文机关标志 + 发文字号 + 红色分隔线）</Radio>
            </Space>
          </Radio.Group>
        </div>
        {opts.layout === 'redhead' && (
          <div className="gw-opt">
            <Input addonBefore="发文机关标志" value={opts.org_mark} placeholder="中共××市纪律检查委员会文件"
              onChange={(e) => setOpts({ ...opts, org_mark: e.target.value })} status={opts.org_mark.trim() ? undefined : 'warning'} />
            <Input addonBefore="发文字号" style={{ marginTop: 6 }} value={opts.doc_no} placeholder="×纪发〔2026〕1号"
              onChange={(e) => setOpts({ ...opts, doc_no: e.target.value })} />
            <Input addonBefore="签发人" style={{ marginTop: 6 }} value={opts.signer} placeholder="上行文填写，下行文留空"
              onChange={(e) => setOpts({ ...opts, signer: e.target.value })} />
          </div>
        )}
        <div className="gw-opt">
          <div className="gw-opt-label">落款</div>
          <Radio.Group value={opts.seal} onChange={(e) => setOpts({ ...opts, seal: e.target.value })}>
            <Space direction="vertical">
              <Radio value={true}>加盖印章：成文日期右空四字，署名居中于日期之上</Radio>
              <Radio value={false}>不加盖印章：署名右空二字，日期首字右移二字</Radio>
            </Space>
          </Radio.Group>
        </div>
        <div className="gw-opt">
          <div className="gw-opt-label">字体</div>
          <Radio.Group value={opts.fonts} onChange={(e) => setOpts({ ...opts, fonts: e.target.value })}>
            <Space direction="vertical">
              <Radio value="gb2312">公文标准字体（仿宋_GB2312、楷体_GB2312）</Radio>
              <Radio value="system">Windows 自带字体（仿宋、楷体）</Radio>
            </Space>
          </Radio.Group>
        </div>
        <div className="gw-opt"><Space><Switch checked={opts.page_number} onChange={(v) => setOpts({ ...opts, page_number: v })} />页码（单页居右、双页居左）</Space></div>
        {check && check.stats.errors > 0 && (
          <Alert type="warning" showIcon style={{ marginBottom: 10 }} message={`还有 ${check.stats.errors} 个必须修正的问题，仍可导出，修改说明里会列出`}
            action={<Button size="small" onClick={() => { setStep(1); setTab('issues'); setLevelFilter('error') }}>去处理</Button>} />
        )}
        <Space direction="vertical" style={{ width: '100%' }}>
          <Button type="primary" block size="large" icon={<DownloadOutlined />} loading={exporting === 'docx'} onClick={() => download('docx')}>下载公文 Word</Button>
          <Button block icon={<FileTextOutlined />} loading={exporting === 'report'} onClick={() => download('report')}>下载修改说明</Button>
          <Button block icon={<SaveOutlined />} loading={exporting === 'save'} onClick={saveToLibrary}>存入文书库</Button>
        </Space>
        <div className="gw-muted" style={{ marginTop: 10 }}>
          不生成印章，不补造文号、日期、签发人。方正小标宋简体、仿宋_GB2312 等字体需在打开文档的电脑上安装。
        </div>
      </Card>
      <div className="gw-preview-wrap"><GongwenPreview blocks={blocks} opts={opts} /></div>
    </div>
  )

  return (
    <AssistantDock scene="doc_assist" prompts={['帮我校验下面这段文书，按严重程度列出问题和改法：',
        '这句话里的法规引用对不对：依据《中国共产党纪律处分条例》第九十七条……', '本部门最近有哪些文书？']}>
    <>
      {header}
      <Card className="gw-card">
        <Steps size="small" current={step} className="gw-steps"
          onChange={(s) => { if (s === 0 || sess) setStep(s) }}
          items={[{ title: '导入素材' }, { title: '校验与优化', disabled: !sess }, { title: '输出公文', disabled: !sess }]} />
        {step === 0 && stepImport}
        {step === 1 && stepWork}
        {step === 2 && stepOutput}
      </Card>
      <RuleLibraryDrawer open={rulesOpen} onClose={() => setRulesOpen(false)} onChanged={() => sess && recheck(blocks)} />
      <TemplateLibraryDrawer open={tplOpen} onClose={() => setTplOpen(false)} draftText={sess ? draftText : undefined}
        onUse={(content) => { setTplOpen(false); setPaste(content); doImport({ text: content }) }} />
    </>
    </AssistantDock>
  )
}
