import { ReactNode, useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Empty, Input, Select, Space, Tag, Tooltip, Upload, message } from 'antd'
import { CopyOutlined, ImportOutlined, RobotOutlined, StopOutlined, ThunderboltOutlined, ClearOutlined } from '@ant-design/icons'
import { useLocation, useNavigate } from 'react-router-dom'
import { api, errMsg } from '../../api/client'
import { streamChat, useNexentAgents, useNexentStatus } from '../../api/nexent'
import Markdown from '../../components/nexent/Markdown'
import './boards.css'

/** 板块页面外壳：标题 + 说明 + 子页面切换（与侧边栏同步，子页面 = 路由第二段）。 */
export function BoardPage({ icon, title, sub, base, tabs, extra, children }: {
  icon: ReactNode; title: string; sub: string; base: string
  tabs?: { key: string; label: ReactNode }[]; extra?: ReactNode; children: ReactNode
}) {
  const nav = useNavigate()
  const loc = useLocation()
  const cur = loc.pathname.slice(base.length).replace(/^\//, '').split('/')[0] || ''
  return (
    <div className="cx-page bd-page">
      <div className="cx-page-head">
        <div>
          <div className="cx-page-title">{icon} {title}</div>
          <div className="cx-page-sub">{sub}</div>
        </div>
        {extra && <div className="cx-page-actions">{extra}</div>}
      </div>
      {tabs && tabs.length > 1 && (
        <div className="bd-tabs">
          {tabs.map((t) => (
            <button key={t.key} className={`bd-tab${t.key === cur ? ' active' : ''}`}
              onClick={() => nav(t.key ? `${base}/${t.key}` : base)}>{t.label}</button>
          ))}
        </div>
      )}
      {children}
    </div>
  )
}

export function useSub(base: string) {
  const loc = useLocation()
  return loc.pathname.slice(base.length).replace(/^\//, '').split('/')[0] || ''
}

/** 材料输入：粘贴 / 导入（Word、PDF、文本、图片，经 /api/<seg>/parse 取正文）/ 示例。 */
export function SourceBox({ seg, value, onChange, samples = [], rows = 9, placeholder, extra }: {
  seg: string; value: string; onChange: (v: string) => void; samples?: { label: string; text: string }[]
  rows?: number; placeholder?: string; extra?: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  const [name, setName] = useState('')
  const upload = async (f: File) => {
    const fd = new FormData()
    fd.append('file', f)
    setBusy(true)
    try {
      const r = await api.post(`/${seg}/parse`, fd)
      onChange(r.data.text)
      setName(r.data.name)
      message.success(`已导入「${r.data.name}」，${r.data.chars} 字`)
    } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
    return false
  }
  return (
    <div className="bd-source">
      <div className="bd-source-bar">
        <Upload accept=".docx,.pdf,.txt,.md,.png,.jpg,.jpeg,.bmp,.tif,.tiff" showUploadList={false} beforeUpload={upload}>
          <Button size="small" icon={<ImportOutlined />} loading={busy}>导入材料</Button>
        </Upload>
        {samples.map((s) => (
          <Button key={s.label} size="small" type="dashed" onClick={() => { onChange(s.text); setName('') }}>{s.label}</Button>
        ))}
        {value && <Button size="small" type="text" icon={<ClearOutlined />} onClick={() => { onChange(''); setName('') }}>清空</Button>}
        <span className="cx-muted" style={{ marginLeft: 'auto' }}>{name ? `${name} · ` : ''}{value.length} 字</span>
        {extra}
      </div>
      <Input.TextArea value={value} onChange={(e) => onChange(e.target.value)} rows={rows}
        placeholder={placeholder || '粘贴材料正文，或点「导入材料」读取 Word / PDF / 文本 / 图片（图片走图文识别）'} />
    </div>
  )
}

function toText(c: any): string {
  if (c == null) return ''
  if (typeof c === 'string') return c
  try { return JSON.stringify(c) } catch { return String(c) }
}

/** 部门智能体生成（大模型推理 / 润色）：只把本页材料发给本部门租户里的智能体，结果仅供参考。 */
export function AiBox({ agent, prompt, disabled, title = '智能体分析', hint, buttonText = '让智能体分析', presets }: {
  agent: string; prompt: () => string; disabled?: boolean; title?: string; hint?: string; buttonText?: string
  presets?: { label: string; agent?: string; prompt: () => string }[]
}) {
  const { ready } = useNexentStatus()
  const { agents } = useNexentAgents(ready)
  const [text, setText] = useState('')
  const [run, setRun] = useState(false)
  const [err, setErr] = useState('')
  const ac = useRef<AbortController | null>(null)
  useEffect(() => () => ac.current?.abort(), [])
  const has = (n: string) => agents.some((a) => a.name === n && a.available)
  const go = async (name: string, q: string) => {
    if (!q.trim()) { message.warning('请先准备材料'); return }
    const use = has(name) ? name : ['ctas_analyst', 'ctas_writer', 'ctas_doc_assistant'].find(has) || name
    ac.current?.abort()
    const c = new AbortController()
    ac.current = c
    setText(''); setErr(''); setRun(true)
    try {
      await streamChat({ agent_name: use, query: q }, (e) => {
        if (e.type === 'final_answer') {
          const t = toText(e.content)
          setText((s) => (e.answer_phase === 'complete' ? (t || s) : s + t))
        } else if (e.type === 'error') setErr(toText(e.content) || '智能体运行出错')
      }, c.signal)
    } catch (e: any) {
      if (e?.name !== 'AbortError') setErr(e?.message || '调用失败')
    } finally { setRun(false) }
  }
  return (
    <Card size="small" className="bd-ai" title={<span><RobotOutlined /> {title}</span>}
      extra={
        <Space size={6}>
          {text && <Tooltip title="复制结果"><Button size="small" type="text" icon={<CopyOutlined />}
            onClick={() => { navigator.clipboard?.writeText(text); message.success('已复制') }} /></Tooltip>}
          {run ? <Button size="small" danger icon={<StopOutlined />} onClick={() => ac.current?.abort()}>停止</Button>
            : <>
              {(presets || []).map((p) => (
                <Button key={p.label} size="small" disabled={disabled || !ready} onClick={() => go(p.agent || agent, p.prompt())}>{p.label}</Button>
              ))}
              <Button size="small" type="primary" icon={<ThunderboltOutlined />} disabled={disabled || !ready}
                onClick={() => go(agent, prompt())}>{buttonText}</Button>
            </>}
        </Space>
      }>
      {!ready && <Alert type="info" showIcon message="智能体服务未连接：规则结果照常可用；连接 Nexent 后可让本部门智能体做推理与润色。" style={{ marginBottom: 8 }} />}
      {err && <Alert type="error" showIcon message={err} style={{ marginBottom: 8 }} />}
      {text ? <div className="bd-ai-out"><Markdown text={text} /></div>
        : <div className="cx-muted">{run ? '智能体正在分析……' : (hint || '规则结果之外，可让本部门智能体做长文本推理、补充分析或润色成稿。结果仅供参考，需人工核实。')}</div>}
    </Card>
  )
}

/** 简单的计数分布条（[名称, 数量][]） */
export function Dist({ title, data, color = '#3b6fe0', onPick }: {
  title: string; data: [string, number][]; color?: string; onPick?: (k: string) => void
}) {
  const max = Math.max(1, ...data.map((d) => d[1]))
  return (
    <Card size="small" title={title} className="bd-dist">
      {!data.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无数据" /> : data.map(([k, v]) => (
        <div key={k} className={`bd-dist-row${onPick ? ' pick' : ''}`} onClick={() => onPick?.(k)}>
          <span className="bd-dist-k" title={k}>{k}</span>
          <span className="bd-dist-bar"><span style={{ width: `${(v / max) * 100}%`, background: color }} /></span>
          <span className="bd-dist-v">{v}</span>
        </div>
      ))}
    </Card>
  )
}

export function Stat({ label, value, tone }: { label: string; value: ReactNode; tone?: 'red' | 'orange' | 'green' | 'blue' }) {
  return (
    <div className={`bd-stat${tone ? ` ${tone}` : ''}`}>
      <div className="bd-stat-v">{value}</div>
      <div className="bd-stat-l">{label}</div>
    </div>
  )
}

/** 一组标签（空时显示「未识别」） */
export function Tags({ items, color, empty = '未识别' }: { items?: string[]; color?: string; empty?: string }) {
  if (!items || !items.length) return <span className="cx-muted">{empty}</span>
  return <>{items.map((x) => <Tag key={x} color={color} style={{ marginBottom: 4 }}>{x}</Tag>)}</>
}

export function Pick<T extends string>({ value, onChange, options, width = 160 }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: string }[]; width?: number
}) {
  return <Select size="small" value={value} onChange={onChange} options={options} style={{ width }} />
}

export const DEMO_NOTE = '规则引擎离线可用；结论只作提示，不自动合并、不审批、不定性，须人工核实。'
