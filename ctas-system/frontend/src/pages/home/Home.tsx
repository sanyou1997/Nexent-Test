import { KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Drawer, Input, Select, Tooltip, Upload, message } from 'antd'
import {
  AppstoreOutlined, ArrowUpOutlined, CloseOutlined, FileTextOutlined, FormOutlined, HistoryOutlined, MessageOutlined,
  PaperClipOutlined, PlusOutlined, ReadOutlined, RobotOutlined, SafetyCertificateOutlined, StopOutlined, TableOutlined,
  ToolOutlined, UserOutlined,
} from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { api, errMsg } from '../../api/client'
import { streamChat, useNexentAgents, useNexentStatus } from '../../api/nexent'
import { useAuth } from '../../auth'
import Markdown, { stripCitations } from '../../components/nexent/Markdown'
import { AGENTS, CAT_COLOR, INLINE, type PlazaAgent, type View, SkillResult, resolveAgent } from './skills'
import './home.css'

/**
 * 清风智鉴：普通用户登录后的默认入口。一个对话框收口全部办公与纪检业务小工具（技能）：
 * 选技能 → 粘贴或导入材料 → 本部门租户里的智能体执行；不选技能就是直接问答。同一智能体可连续追问。
 */

const CAT_ICON: Record<string, React.ReactNode> = {
  公文写作: <FormOutlined />, 文档处理: <FileTextOutlined />, 数据表格: <TableOutlined />,
  纪检业务: <SafetyCertificateOutlined />, 学习宣教: <ReadOutlined />, 效率工具: <ToolOutlined />,
}
const CATS = ['公文写作', '文档处理', '数据表格', '纪检业务', '学习宣教', '效率工具']
const NO_TEXT = new Set(['lianzhi', 'doc_assistant'])     // 这两个技能可以只选问题、不贴材料
const LAW_AGENT = 'ctas_law_qa'
const LAW_Q = /处分|条例|规定|法规|党纪|政务处分|定性|量纪|依据|违纪|违法|第[一二三四五六七八九十百零\d]+条/

interface Hint { label: string; skill: string; text: string; opt?: string }
const HINTS: Record<string, Hint[]> = {
  petition: [
    { label: '起草信访件办理结果反馈', skill: 'petition_reply', text: '实名举报人反映某村党支部书记周某某虚报冒领危房改造补助。经核查：周某某为其亲属违规申报补助 2 户，共计 4.2 万元，已全部追回；周某某受到党内严重警告处分。' },
    { label: '把信访室例会记录整理成纪要', skill: 'minutes', text: '12月3日下午，信访室会议室，王主任主持，李某、张某、赵某参加。王主任说本月重复信访件比上月多，要求各组周五前把重复件清单报上来；张某说受理质检发现要素缺失的有5件，下周一前补齐；会议要求严格落实首办责任，信访件办理情况每周通报。' },
  ],
  'case-mgmt': [
    { label: '对一条问题线索做初筛', skill: 'clue', text: '反映某县住建局工程科科长刘某某，2024 年以来利用审批便利，多次接受施工企业老板宴请，收受购物卡若干，并为其承揽项目打招呼。附有宴请照片两张。' },
    { label: '按季度数据写一份案管分析报告', skill: 'data_report', text: '季度\t受理信访举报\t处置问题线索\t立案\t处分人数\n2025Q1\t132\t58\t21\t19\n2025Q2\t148\t61\t25\t24\n2025Q3\t127\t55\t19\t20\n2025Q4\t156\t70\t31\t28' },
  ],
  conduct: [
    { label: '识别报账材料里的「四风」问题', skill: 'four_winds', text: '某局 2025 年第三季度报账：9 月 12 日「调研接待」餐费 4860 元，就餐 14 人，其中本局人员 11 人；9 月 20 日购买茶叶 12 盒（每盒 680 元）用于「办公」；国庆前以「会议费」名义发放购物卡 20 张。' },
    { label: '起草一份典型问题通报', skill: 'notice', text: '某镇党委委员、副镇长王某某，2025 年中秋节期间接受辖区企业负责人宴请 2 次，收受高档白酒 4 瓶（价值 3600 元）。经县纪委常委会研究，给予王某某党内警告处分，收缴违纪所得。通报范围：全县各单位。' },
  ],
  inspection: [
    { label: '把巡察工作情况做成汇报 PPT', skill: 'ppt', text: '2025 年巡察工作：完成 3 个单位常规巡察，发现问题 11 个，其中党的领导弱化 2 个、群众身边腐败 4 个、违反中央八项规定精神 3 个、选人用人 2 个；移交问题线索 4 件；整改完成率 72%。下步重点：整改督导、立行立改。' },
    { label: '拟一份巡察个别谈话提纲', skill: 'talk', opt: '巡察个别谈话', text: '谈话对象：某局财务科科长。巡察中发现该局 2024 年会议费支出同比增长 85%，部分会议无签到表；有干部反映公务用车周末常停在景区停车场。' },
  ],
  clue: [
    { label: '对一条问题线索做初筛', skill: 'clue', text: '反映某县住建局工程科科长刘某某，2024 年以来利用审批便利，多次接受施工企业老板宴请，收受购物卡若干，并为其承揽项目打招呼。附有宴请照片两张。' },
    { label: '从案件材料中抽取要素', skill: 'extract', text: '某县住建局工程科科长刘某某（中共党员），2024 年 3 月至 2025 年 6 月，先后 8 次接受某建筑公司老板陈某安排的宴请，收受购物卡 3 张共计 1.5 万元；2024 年 9 月为陈某公司承揽项目向评标负责人打招呼，该公司中标，合同金额 420 万元。' },
  ],
  trials: [
    { label: '查找处分依据', skill: 'basis', text: '某局副局长张某多次接受管理服务对象安排的宴请，并收受购物卡共计价值八千元。' },
  ],
}
const COMMON: Hint[] = [
  { label: '违规收受礼品礼金怎么处分？', skill: 'lianzhi', text: '违规收受礼品礼金怎么处分？' },
  { label: '把一段文字改成修订模式', skill: 'revise', text: '经调查核实，某局副局长张某在2023年期间，多次接受管理服务对象安排的宴请，并收受购物卡共计价值八千元。张某的行为以违反了中央八项规定精神，在群众中造成了不良影向。' },
  { label: '新修订纪律处分条例的主要变化（思维导图）', skill: 'mindmap', text: '新修订的《中国共产党纪律处分条例》（2023 年 12 月）的主要变化' },
  { label: '去掉一段讲话稿的「AI 味」', skill: 'de_ai', text: '在新时代新征程上，我们必须深刻认识到加强作风建设的重大意义。首先，作风建设关系党的形象；其次，作风建设关系事业成败；最后，作风建设关系群众福祉。我们要以更高的站位、更实的举措、更严的要求，全方位、多层次、立体化推进作风建设。' },
]

interface Turn {
  id: number
  skill: PlazaAgent | null
  input: string
  original: string
  agent: { name: string; label: string; exact: boolean }
  out: string
  err: string
  running: boolean
  cid: number | null
}

const byKey = (k: string) => AGENTS.find((a) => a.key === k) || null

export default function Home() {
  const nav = useNavigate()
  const { user, can } = useAuth()
  const { ready } = useNexentStatus()
  const { agents, defaultAgent } = useNexentAgents(ready)
  const avail = useMemo(() => agents.filter((a) => a.available), [agents])
  const [cat, setCat] = useState('')
  const [skill, setSkill] = useState<PlazaAgent | null>(null)
  const [opt, setOpt] = useState('')
  const [text, setText] = useState('')
  const [freeAgent, setFreeAgent] = useState('')
  const [turns, setTurns] = useState<Turn[]>([])
  const [all, setAll] = useState(false)
  const conv = useRef<{ cid: number | null; agent: string }>({ cid: null, agent: '' })
  const ac = useRef<AbortController | null>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const boxRef = useRef<any>(null)
  useEffect(() => () => ac.current?.abort(), [])

  const running = turns.some((t) => t.running)
  const canRun = can('agents')
  const lawQ = LAW_Q.test(text)
  const free = useMemo(() => {
    if (freeAgent && avail.some((a) => a.name === freeAgent)) return avail.find((a) => a.name === freeAgent)!.name
    if (lawQ && avail.some((a) => a.name === LAW_AGENT)) return LAW_AGENT    // 没手选智能体时，问纪法问题自动交给法规问答
    if (defaultAgent && avail.some((a) => a.name === defaultAgent)) return defaultAgent
    return resolveAgent(avail, null).name
  }, [freeAgent, lawQ, defaultAgent, avail])
  const who = skill ? resolveAgent(avail, skill) : { name: free, label: avail.find((a) => a.name === free)?.display_name || free, exact: true }
  const hints = useMemo(() => {
    const mods = user?.modules
    const own = Object.entries(HINTS).filter(([m]) => !mods || mods.includes(m)).flatMap(([, h]) => h)
    const seen = new Set<string>()
    return [...own, ...COMMON].filter((h) => (seen.has(h.label) ? false : (seen.add(h.label), true))).slice(0, 4)
  }, [user])

  const pick = (a: PlazaAgent | null, sample?: string, o?: string) => {
    setSkill(a)
    setOpt(o || a?.option?.values[0] || '')
    if (sample !== undefined) setText(sample)
    setCat('')
    setAll(false)
    setTimeout(() => boxRef.current?.focus(), 50)
  }

  const patch = (id: number, p: Partial<Turn> | ((t: Turn) => Partial<Turn>)) =>
    setTurns((ts) => ts.map((t) => (t.id === id ? { ...t, ...(typeof p === 'function' ? p(t) : p) } : t)))

  const send = async () => {
    if (running) return
    const material = text.trim()
    if (!canRun) { message.warning('本部门未开通智能体，请联系平台管理员'); return }
    if (!ready || !who.name) { message.warning('智能体服务未连接'); return }
    if (!material && !(skill && NO_TEXT.has(skill.key))) { message.warning(skill ? '请先粘贴或导入材料' : '请输入问题'); return }
    const query = skill ? skill.build(material || opt, opt) + INLINE : material
    const cid = conv.current.agent === who.name ? conv.current.cid : null
    const id = Date.now()
    setTurns((ts) => [...ts, { id, skill, input: material || opt, original: material, agent: who, out: '', err: '', running: true, cid }])
    setText('')
    setSkill(null)
    setFreeAgent(who.name)                        // 接着追问时仍交给同一个智能体，保持会话上下文
    setTimeout(() => endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }), 60)
    ac.current?.abort()
    const c = new AbortController()
    ac.current = c
    const subs = new Set<string>()
    try {
      await streamChat({ agent_name: who.name, agent_display_name: who.label, query, conversation_id: cid }, (e) => {
        const inv = (e as any).invocation_id as string | undefined
        if (e.type === 'ctas_conversation') {
          const n = Number(e.content?.conversation_id) || null
          conv.current = { cid: n, agent: who.name }
          patch(id, { cid: n })
        } else if (e.type === 'subagent_start' && inv) subs.add(inv)
        else if (e.type === 'final_answer' && !(inv && subs.has(inv))) {
          const t = typeof e.content === 'string' ? e.content : String(e.content?.text ?? e.content ?? '')
          patch(id, (x) => ({ out: e.answer_phase === 'complete' ? (t || x.out) : x.out + t }))
        } else if (e.type === 'error') patch(id, { err: String(e.content || '智能体运行出错') })
      }, c.signal)
    } catch (e: any) {
      if (e?.name !== 'AbortError') patch(id, { err: e?.message || '调用失败' })
    } finally {
      patch(id, { running: false })
    }
  }

  const reset = () => {
    ac.current?.abort()
    conv.current = { cid: null, agent: '' }
    setTurns([]); setText(''); setSkill(null); setFreeAgent('')
  }

  const upload = async (f: File) => {
    const fd = new FormData()
    fd.append('file', f)
    const hide = message.loading('正在读取文件……', 0)
    try {
      const r = await api.post('/plaza/parse', fd)
      setText((s) => (s.trim() ? `${s}\n\n${r.data.text}` : r.data.text))
      message.success(`已导入 ${r.data.name}（${r.data.chars} 字${r.data.chars > r.data.text.length ? '，超长部分已截断' : ''}）`)
    } catch (e) { message.error(errMsg(e)) } finally { hide() }
    return false
  }

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() }
  }

  const chips = (
    <div className="hm-chips">
      {CATS.map((c) => (
        <button key={c} className={`hm-chip${cat === c ? ' on' : ''}`} onClick={() => setCat(cat === c ? '' : c)}
          style={{ ['--c' as any]: CAT_COLOR[c] }}>
          <span className="hm-chip-ic">{CAT_ICON[c]}</span>{c}
        </button>
      ))}
      <button className="hm-chip" onClick={() => setAll(true)}><span className="hm-chip-ic"><AppstoreOutlined /></span>全部技能</button>
    </div>
  )

  const skillsOf = (c: string) => AGENTS.filter((a) => a.cat === c)
  const panel = cat && (
    <div className="hm-panel">
      {skillsOf(cat).map((a) => (
        <Tooltip key={a.key} title={a.desc} mouseEnterDelay={0.4}>
          <button className="hm-skill" onClick={() => pick(a)}>
            <span className="hm-skill-ic" style={{ background: CAT_COLOR[a.cat] }}>{a.icon}</span>{a.name}
          </button>
        </Tooltip>
      ))}
    </div>
  )

  const box = (
    <div className="hm-box">
      {skill && (
        <div className="hm-box-skill">
          <span className="hm-tag" style={{ ['--c' as any]: CAT_COLOR[skill.cat] }}>
            {skill.icon}<b>{skill.name}</b>
            <CloseOutlined className="hm-tag-x" onClick={() => setSkill(null)} />
          </span>
          {skill.option && (
            <Select size="small" variant="borderless" value={opt} onChange={setOpt} popupMatchSelectWidth={false}
              className="hm-opt" options={skill.option.values.map((v) => ({ value: v, label: `${skill.option!.label}：${v}` }))} />
          )}
          <span className="hm-box-who">{ready && who.name ? <>由「{who.label}」执行{!who.exact && '（通用智能体）'}</> : null}</span>
        </div>
      )}
      <Input.TextArea ref={boxRef} variant="borderless" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey}
        autoSize={{ minRows: turns.length ? 1 : 3, maxRows: 12 }}
        placeholder={skill ? skill.placeholder : turns.length ? '接着追问，或选一个技能处理新材料……' : '今天帮你做些什么？直接提问，或在上方选一个技能；材料可粘贴，也可点左下角导入 Word / PDF / Excel / 图片'} />
      <div className="hm-box-bar">
        <Upload accept=".docx,.pdf,.txt,.md,.xlsx,.csv,.png,.jpg,.jpeg,.bmp,.tif,.tiff" showUploadList={false} beforeUpload={upload}>
          <Tooltip title="导入文件：Word / PDF / Excel / CSV / 图片（图片会先识别文字）"><Button type="text" shape="circle" icon={<PaperClipOutlined />} /></Tooltip>
        </Upload>
        {!skill && ready && avail.length > 0 && (
          <Select size="small" variant="borderless" value={free} onChange={setFreeAgent} popupMatchSelectWidth={false} className="hm-agent"
            suffixIcon={null} options={avail.map((a) => ({ value: a.name, label: <span><RobotOutlined /> {a.display_name || a.name}</span> }))} />
        )}
        <span className="hm-box-count">{text.length ? `${text.length} 字` : 'Enter 发送 · Shift+Enter 换行'}</span>
        {running
          ? <Tooltip title="停止"><Button shape="circle" className="hm-send stop" icon={<StopOutlined />} onClick={() => ac.current?.abort()} /></Tooltip>
          : <Tooltip title="发送（Enter）"><Button type="primary" shape="circle" className="hm-send" icon={<ArrowUpOutlined />} onClick={send}
            disabled={!ready || !canRun} /></Tooltip>}
      </div>
    </div>
  )

  const notice = !canRun
    ? <Alert type="info" showIcon className="hm-alert" message="本部门未开通智能体，清风智鉴暂不可用。可以先使用左侧的业务工具，或联系平台管理员在「部门与权限」开通。" />
    : !ready ? <Alert type="info" showIcon className="hm-alert" message="智能体服务未连接，连接 Nexent 后即可使用。" /> : null

  return (
    <div className={`hm${turns.length ? ' chatting' : ''}`}>
      <svg className="hm-breeze" viewBox="0 0 1200 420" preserveAspectRatio="none" aria-hidden>
        <path d="M-20 120 C 220 40, 420 200, 640 120 S 1040 60, 1220 140" />
        <path d="M-20 170 C 260 90, 460 250, 700 170 S 1060 110, 1220 190" />
        <path d="M-20 230 C 300 150, 520 300, 760 220 S 1080 170, 1220 250" />
        <path d="M-20 300 C 240 240, 480 360, 720 290 S 1100 250, 1220 320" />
      </svg>

      {!turns.length ? (
        <div className="hm-hero">
          <div className="hm-logo"><SafetyCertificateOutlined /></div>
          <h1 className="hm-title"><span>清风智鉴</span>，我来帮你</h1>
          <div className="hm-sub">{user?.dept_name ? `${user.dept_name} · ` : ''}公文写作、材料处理、数据表格、纪检业务、学习宣教一个对话框办完；材料只交给本部门的智能体，结果仅供参考</div>
          {chips}
          {box}
          {notice}
          {panel || (
            <div className="hm-hints">
              {hints.map((h) => (
                <button key={h.label} className="hm-hint" onClick={() => pick(byKey(h.skill), h.text, h.opt)}>
                  {h.label}<ArrowUpOutlined className="hm-hint-arrow" />
                </button>
              ))}
            </div>
          )}
          <div className="hm-links">
            <a onClick={() => nav('/agents/chat')}><HistoryOutlined /> 历史会话</a>
            {user?.role !== 'staff' && <a onClick={() => nav('/workbench')}><AppstoreOutlined /> 我的工作台</a>}
            <a onClick={() => setAll(true)}><PlusOutlined /> 全部 {AGENTS.length} 个技能</a>
          </div>
        </div>
      ) : (
        <div className="hm-chat">
          <div className="hm-chat-head">
            <span className="hm-chat-brand"><SafetyCertificateOutlined /> 清风智鉴</span>
            <span className="cx-muted">回答仅供参考，需人工核实</span>
            <span style={{ flex: 1 }} />
            <Button size="small" icon={<HistoryOutlined />} onClick={() => nav('/agents/chat')}>历史会话</Button>
            <Button size="small" type="primary" ghost icon={<PlusOutlined />} onClick={reset} disabled={running}>新对话</Button>
          </div>
          <div className="hm-thread">
            {turns.map((t) => <TurnView key={t.id} t={t} onOpen={(cid) => nav(`/agents/chat?agent=${encodeURIComponent(t.agent.name)}&c=${cid}`)} />)}
            <div ref={endRef} />
          </div>
          <div className="hm-dock">
            {panel}
            {chips}
            {box}
          </div>
        </div>
      )}

      <Drawer open={all} onClose={() => setAll(false)} width={720} title={`全部技能（${AGENTS.length} 个）`}>
        {CATS.map((c) => (
          <div key={c} className="hm-all-cat">
            <div className="hm-all-h" style={{ color: CAT_COLOR[c] }}>{CAT_ICON[c]} {c}</div>
            <div className="hm-all-grid">
              {skillsOf(c).map((a) => (
                <div key={a.key} className="hm-all-item" onClick={() => pick(a)}>
                  <span className="hm-skill-ic" style={{ background: CAT_COLOR[a.cat] }}>{a.icon}</span>
                  <div><b>{a.name}</b><div className="cx-muted">{a.desc}</div></div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </Drawer>
    </div>
  )
}

function TurnView({ t, onOpen }: { t: Turn; onOpen: (cid: number) => void }) {
  const [more, setMore] = useState(false)
  const clean = useMemo(() => stripCitations(t.out).trim(), [t.out])
  const long = t.input.length > 240
  const view: View = t.skill?.view || 'md'
  return (
    <div className="hm-turn">
      <div className="hm-q">
        <div className="hm-q-body">
          {t.skill && <span className="hm-tag sm" style={{ ['--c' as any]: CAT_COLOR[t.skill.cat] }}>{t.skill.icon}<b>{t.skill.name}</b></span>}
          <div className={`hm-q-text${long && !more ? ' clip' : ''}`}>{t.input}</div>
          {long && <a className="hm-q-more" onClick={() => setMore(!more)}>{more ? '收起' : `展开全部（${t.input.length} 字）`}</a>}
        </div>
        <span className="hm-av me"><UserOutlined /></span>
      </div>
      <div className="hm-a">
        <span className="hm-av bot"><SafetyCertificateOutlined /></span>
        <div className="hm-a-body">
          <div className="hm-a-head">{t.agent.label}{t.skill ? ` · ${t.skill.name}` : ''}{!t.agent.exact && <span className="cx-muted">（通用智能体）</span>}</div>
          {t.err && <Alert type="error" showIcon message={t.err} style={{ marginBottom: 8 }} />}
          {!t.out && t.running && <div className="hm-typing"><i /><i /><i /> 正在处理……</div>}
          {t.out && (t.running ? <Markdown text={t.out} /> : (
            <SkillResult text={clean} view={view} original={t.original} name={t.skill?.name || '清风智鉴'}
              extra={t.cid ? <Button size="small" type="link" icon={<MessageOutlined />} onClick={() => onOpen(t.cid!)}>在对话模式中打开</Button> : null} />
          ))}
        </div>
      </div>
    </div>
  )
}
