import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Drawer, Select, Space, Tag, Typography } from 'antd'
import { RobotOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import ChatPanel, { NexentEmpty } from './ChatPanel'
import { useAuth } from '../../auth'
import {
  NexentConversation, Subject, listConversations, useNexentAgents, useNexentStatus,
} from '../../api/nexent'

/** 工具页的对话式操作：文书助手（文书起草 / 文书校验）、数据分析助手（资金流水 / 数据碰撞）。 */
export type AssistScene = 'doc_assist' | 'data_assist'

const META: Record<AssistScene, { title: string; agent: string; hint: string }> = {
  doc_assist: {
    title: '文书助手', agent: 'ctas_doc_assistant',
    hint: '用对话起草、校验文书：助手会查模板、按你给的要素生成正文（缺的要素标「〔待补充〕」），校验错别字、规范表述与法规引用。满意的正文可点「存为文书草稿」。',
  },
  data_assist: {
    title: '数据分析助手', agent: 'ctas_data_assistant',
    hint: '用对话分析数据：筛查本部门的资金流水（按对手方、摘要、金额、方向），在本部门数据集之间试算碰撞、查看命中。结果只是线索提示，以页面数据为准。',
  },
}

export interface ToolAssistantProps {
  scene: AssistScene
  /** 当前页面查看的对象（文书 / 资金流水）：首轮可附带其上下文 */
  subject?: Subject | null
  prompts?: string[]
  buttonText?: string
  width?: number
}

export default function ToolAssistant({ scene, subject = null, prompts = [], buttonText, width = 600 }: ToolAssistantProps) {
  const navigate = useNavigate()
  const { user, can } = useAuth()
  const [open, setOpen] = useState(false)
  const { status, ready } = useNexentStatus()
  const { agents } = useNexentAgents(ready && open)
  const meta = META[scene]
  const sceneAgent: string = (status?.scene_agents || {})[scene] || meta.agent
  const [agent, setAgent] = useState('')
  const [cid, setCid] = useState<number | null>(null)
  const [convs, setConvs] = useState<NexentConversation[]>([])
  const installed = agents.some((a) => a.name === sceneAgent)

  useEffect(() => { if (!agent && installed) setAgent(sceneAgent) }, [agent, installed, sceneAgent])

  const loadConvs = useCallback(() => {
    if (!ready) { setConvs([]); return }
    listConversations(subject).then((items) => {
      // 没有业务对象时，按智能体归档：只列本助手的会话
      setConvs(subject ? items : items.filter((c) => c.agent_name === sceneAgent))
    }).catch(() => setConvs([]))
  }, [ready, subject?.kind, subject?.id, sceneAgent]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setCid(null); if (open) loadConvs() }, [subject?.kind, subject?.id, open, loadConvs])

  if (!can('agents')) return null
  return (
    <>
      <Button icon={<RobotOutlined />} onClick={() => setOpen(true)}>{buttonText || meta.title}</Button>
      <Drawer open={open} onClose={() => setOpen(false)} width={width} destroyOnClose={false}
        styles={{ body: { padding: 0, display: 'flex', flexDirection: 'column' } }}
        title={
          <Space size={8} style={{ width: '100%', justifyContent: 'space-between' }}>
            <span><RobotOutlined /> {meta.title} <Tag className="cx-tag-soft" bordered={false}>Nexent</Tag></span>
            {ready && convs.length > 0 && (
              <Select size="small" style={{ width: 210 }} value={cid ?? 0} popupMatchSelectWidth={false}
                onChange={(v) => {
                  if (!v) { setCid(null); return }
                  const c = convs.find((x) => x.conversation_id === v)
                  if (c) setAgent(c.agent_name)
                  setCid(v)
                }}
                options={[{ label: '＋ 新会话', value: 0 },
                  ...convs.map((c) => ({ label: `${c.title}（${c.updated_at.slice(5)}）`, value: c.conversation_id }))]} />
            )}
          </Space>
        }>
        <Typography.Text type="secondary" style={{ padding: '8px 16px 0', fontSize: 12 }}>
          {subject?.title ? `当前：${subject.title}` : meta.hint}
        </Typography.Text>
        <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
          {!ready ? (
            <div style={{ padding: 24 }}>
              <NexentEmpty status={status} isAdmin={user?.role === 'admin'} onGoSettings={() => navigate('/nexent-settings')} />
            </div>
          ) : !installed && agents.length > 0 ? (
            <Alert style={{ margin: 16 }} type="warning" showIcon
              message={`本部门的 Nexent 中还没有「${meta.title}」智能体`}
              description="请平台管理员重新运行部署脚本（sh scripts/deploy.sh）安装场景智能体。" />
          ) : (
            <ChatPanel
              variant="side"
              agents={agents}
              agentName={agent}
              onAgentChange={setAgent}
              conversationId={cid}
              onConversationChange={setCid}
              onConversationsChanged={loadConvs}
              subject={subject}
              contextDefault={status?.attach_context_default ?? true}
              quickPrompts={prompts}
            />
          )}
        </div>
      </Drawer>
    </>
  )
}
