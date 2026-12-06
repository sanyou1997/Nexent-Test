import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Drawer, Select, Tag, Tooltip, Typography } from 'antd'
import { MenuFoldOutlined, RobotOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import ChatPanel, { NexentEmpty } from './ChatPanel'
import { useAuth } from '../../auth'
import {
  NexentConversation, Subject, listConversations, useNexentAgents, useNexentStatus,
} from '../../api/nexent'

/** 工具页的对话式操作：材料识别助手、录音转写助手、文书助手（文书起草 / 文书校验）、数据分析助手（资金流水 / 数据碰撞）。 */
export type AssistScene = 'doc_assist' | 'data_assist' | 'ocr_assist' | 'asr_assist' | 'casekit_assist'
export interface PageContext { label: string; text: string }

const META: Record<AssistScene, { title: string; agent: string; hint: string }> = {
  doc_assist: {
    title: '文书助手', agent: 'ctas_doc_assistant',
    hint: '用对话起草、校验文书：查模板、按你给的要素生成正文（缺的要素标「〔待补充〕」），校验错别字、规范表述与法规引用。满意的正文可点「存为文书草稿」。',
  },
  data_assist: {
    title: '数据分析助手', agent: 'ctas_data_assistant',
    hint: '用对话分析本部门的数据：筛查资金流水（对手方、摘要、金额、方向），在数据集之间试算碰撞、查看命中。结果只是线索提示，以页面数据为准。',
  },
  casekit_assist: {
    title: '办案技能包', agent: 'casekit_skillpack',
    hint: '用对话查询本部门导入的银行流水转换结果：两两转账、共同对手、各账户余额、存取现、相同收支、每月资金走势，以及某人的资金关系。结果只是数据整理与线索提示，以原始流水为准。',
  },
  ocr_assist: {
    title: '材料识别助手', agent: 'ctas_ocr_assistant',
    hint: '用对话处理识别结果：整理成规范文本、提取人员 / 时间 / 金额等要素、归纳要点、标出可疑的识别错误。先在左侧识别，提问时会附带当前识别结果；内容须与原件核对。',
  },
  asr_assist: {
    title: '录音转写助手', agent: 'ctas_asr_assistant',
    hint: '用对话处理本部门的录音转写稿：整理纪要和要点、梳理时间线、找前后矛盾与待核实点。转写为机器识别，正式笔录须按规范制作并由当事人核对。',
  },
}

/** 助手会话状态：选定场景智能体、按「业务对象 / 智能体」归档的会话历史。 */
function useAssistant(scene: AssistScene, subject: Subject | null, active: boolean) {
  const { status, ready } = useNexentStatus()
  const { agents } = useNexentAgents(ready && active)
  const sceneAgent: string = (status?.scene_agents || {})[scene] || META[scene].agent
  const [agent, setAgent] = useState('')
  const [cid, setCid] = useState<number | null>(null)
  const [convs, setConvs] = useState<NexentConversation[]>([])
  const installed = agents.some((a) => a.name === sceneAgent)

  useEffect(() => { if (!agent && installed) setAgent(sceneAgent) }, [agent, installed, sceneAgent])

  const loadConvs = useCallback(() => {
    if (!ready) { setConvs([]); return }
    listConversations(subject).then((items) => {
      setConvs(subject ? items : items.filter((c) => c.agent_name === sceneAgent))
    }).catch(() => setConvs([]))
  }, [ready, subject?.kind, subject?.id, sceneAgent]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setCid(null); if (active) loadConvs() }, [subject?.kind, subject?.id, active, loadConvs])
  return { status, ready, agents, agent, setAgent, cid, setCid, convs, loadConvs, installed }
}

function ConvSelect({ a }: { a: ReturnType<typeof useAssistant> }) {
  if (!a.ready || !a.convs.length) return null
  return (
    <Select size="small" style={{ width: 170 }} value={a.cid ?? 0} popupMatchSelectWidth={false}
      onChange={(v) => {
        if (!v) { a.setCid(null); return }
        const c = a.convs.find((x) => x.conversation_id === v)
        if (c) a.setAgent(c.agent_name)
        a.setCid(v)
      }}
      options={[{ label: '＋ 新会话', value: 0 },
        ...a.convs.map((c) => ({ label: `${c.title}（${c.updated_at.slice(5)}）`, value: c.conversation_id }))]} />
  )
}

function AssistBody({ scene, subject, prompts, a, pageContext }: {
  scene: AssistScene; subject: Subject | null; prompts: string[]; a: ReturnType<typeof useAssistant>
  pageContext?: PageContext | null
}) {
  const navigate = useNavigate()
  const { user } = useAuth()
  const meta = META[scene]
  return (
    <>
      <Typography.Text type="secondary" style={{ padding: '8px 14px 0', fontSize: 12, lineHeight: 1.6 }}>
        {subject?.title ? `当前：${subject.title}` : meta.hint}
      </Typography.Text>
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {!a.ready ? (
          <div style={{ padding: 20 }}>
            <NexentEmpty status={a.status} isAdmin={user?.role === 'admin'} onGoSettings={() => navigate('/nexent-settings')} />
          </div>
        ) : !a.installed && a.agents.length > 0 ? (
          <Alert style={{ margin: 14 }} type="warning" showIcon
            message={`本部门的 Nexent 中还没有「${meta.title}」智能体`}
            description="请平台管理员重新运行部署脚本（sh scripts/deploy.sh）安装场景智能体。" />
        ) : (
          <ChatPanel
            variant="side"
            agents={a.agents}
            agentName={a.agent}
            onAgentChange={a.setAgent}
            conversationId={a.cid}
            onConversationChange={a.setCid}
            onConversationsChanged={a.loadConvs}
            subject={subject}
            contextDefault={a.status?.attach_context_default ?? true}
            quickPrompts={prompts}
            pageContext={pageContext}
          />
        )}
      </div>
    </>
  )
}

const DOCK_KEY = (scene: AssistScene) => `ctas.assist.${scene}.open`

/**
 * 工具页布局：左侧页面内容，右侧常驻助手（默认展开，可收起为右侧标签，状态按场景记住）。
 * 窄屏时助手浮在内容上方，不挤压页面。
 */
export function AssistantDock({ scene, prompts = [], children, pageContext = null }: {
  scene: AssistScene; prompts?: string[]; children: React.ReactNode; pageContext?: PageContext | null
}) {
  const { can } = useAuth()
  const [open, setOpen] = useState<boolean>(() => {
    try {
      const v = localStorage.getItem(DOCK_KEY(scene))
      return v === null ? true : v === '1'
    } catch { return true }
  })
  useEffect(() => { try { localStorage.setItem(DOCK_KEY(scene), open ? '1' : '0') } catch { /* ignore */ } }, [scene, open])
  const a = useAssistant(scene, null, open)
  if (!can('agents')) return <>{children}</>
  const meta = META[scene]
  return (
    <div className={`cx-assist-layout${open ? '' : ' collapsed'}`}>
      <div className="cx-assist-main">{children}</div>
      {open ? (
        <aside className="cx-assist-dock" aria-label={meta.title}>
          <div className="cx-assist-head">
            <span className="cx-assist-title"><RobotOutlined /> {meta.title} <Tag className="cx-tag-soft" bordered={false}>Nexent</Tag></span>
            <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <ConvSelect a={a} />
              <Tooltip title="收起助手"><Button size="small" type="text" icon={<MenuFoldOutlined rotate={180} />} onClick={() => setOpen(false)} /></Tooltip>
            </span>
          </div>
          <AssistBody scene={scene} subject={null} prompts={prompts} a={a} pageContext={pageContext} />
        </aside>
      ) : (
        <button className="cx-assist-tab" onClick={() => setOpen(true)} title={`展开${meta.title}`}>
          <RobotOutlined /><span>{meta.title}</span>
        </button>
      )}
    </div>
  )
}

/** 详情（某份文书 / 某份流水）里的助手：抽屉形式，附带当前对象作为上下文。 */
export default function ToolAssistant({ scene, subject = null, prompts = [], buttonText, width = 560 }: {
  scene: AssistScene; subject?: Subject | null; prompts?: string[]; buttonText?: string; width?: number
}) {
  const { can } = useAuth()
  const [open, setOpen] = useState(false)
  const a = useAssistant(scene, subject, open)
  const meta = META[scene]
  if (!can('agents')) return null
  return (
    <>
      <Button icon={<RobotOutlined />} onClick={() => setOpen(true)}>{buttonText || meta.title}</Button>
      <Drawer open={open} onClose={() => setOpen(false)} width={width} destroyOnClose={false}
        styles={{ body: { padding: 0, display: 'flex', flexDirection: 'column' } }}
        title={<span style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
          <span><RobotOutlined /> {meta.title} <Tag className="cx-tag-soft" bordered={false}>Nexent</Tag></span>
          <ConvSelect a={a} />
        </span>}>
        <AssistBody scene={scene} subject={subject} prompts={prompts} a={a} />
      </Drawer>
    </>
  )
}
