import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Card, Empty, Input, Popconfirm, Select, Space, Table, Tag, message } from 'antd'
import { MailOutlined, SaveOutlined, SearchOutlined } from '@ant-design/icons'
import { api, errMsg } from '../../api/client'
import { useAuth } from '../../auth'
import { AiBox, BoardPage, DEMO_NOTE, Dist, SourceBox, Tags, useSub } from './kit'

const BASE = '/petition'
const SAMPLES = [
  {
    label: '示例：实名举报', text: '本人系某区交通运输局职工，实名举报。反映某区交通运输局局长何某某在2026年10月国庆节期间，'
      + '驾驶公务用车带家人外出旅游，并在某酒店接受管理服务对象宴请。另外，何某某（某区交通运输局副局长）收受某运输公司'
      + '购物卡共计2万元，其中1万元在中秋节、5000元在国庆节。有照片和聊天记录截图为证。联系电话13900000003。',
  },
  { label: '示例：要素不全', text: '反映有领导经常出入私人会所，作风不好，希望组织查一查。' },
]

interface El {
  被反映人: string[]; 单位: string[]; 职务: string[]; 时间: string[]; 事项: string[]; 证据线索: string[]; 金额: string[]
  举报方式: string; persons: { name: string; unit: string; posts: string[]; source: string }[]; matters: string[]
}

function Elements({ el }: { el: El }) {
  return (
    <div className="bd-kv">
      <span className="k">被反映人</span><span><Tags items={el.被反映人} color="red" /></span>
      <span className="k">单位</span><span><Tags items={el.单位} color="blue" /></span>
      <span className="k">职务</span><span><Tags items={el.职务} /></span>
      <span className="k">时间</span><span><Tags items={el.时间} color="purple" /></span>
      <span className="k">事项</span><span><Tags items={el.事项} color="orange" /></span>
      <span className="k">金额</span><span><Tags items={el.金额} color="gold" empty="未提及" /></span>
      <span className="k">举报方式</span><span><Tag>{el.举报方式}</Tag></span>
      <span className="k">证据线索</span>
      <span>{el.证据线索.length ? el.证据线索.map((s, i) => <div key={i} className="bd-quote">{s}</div>) : <span className="cx-muted">未提供</span>}</span>
      {el.persons.length > 0 && <>
        <span className="k">出处</span>
        <span>{el.persons.filter((p) => p.source).map((p) => <div key={p.name} className="bd-quote"><b>{p.name}</b>：{p.source}</div>)}</span>
      </>}
    </div>
  )
}

function Extract({ text, setText }: { text: string; setText: (v: string) => void }) {
  const { user } = useAuth()
  const [el, setEl] = useState<El | null>(null)
  const [busy, setBusy] = useState(false)
  const [channel, setChannel] = useState('来信')
  const run = async () => {
    setBusy(true)
    try { setEl((await api.post(`${BASE}/extract`, { text })).data) } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
  }
  const save = async () => {
    try {
      const r = await api.post(`${BASE}/items`, { content: text, channel })
      message.success(`已存入本部门信访材料库：${r.data.code}`)
    } catch (e) { message.error(errMsg(e)) }
  }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="信访材料">
          <SourceBox seg="petition" value={text} onChange={setText} samples={SAMPLES} rows={12} />
          <Space style={{ marginTop: 10 }}>
            <Button type="primary" loading={busy} disabled={!text.trim()} onClick={run}>抽取要素</Button>
            <Select size="middle" value={channel} onChange={setChannel} style={{ width: 96 }}
              options={['来信', '来访', '网络', '电话'].map((v) => ({ value: v, label: v }))} />
            <Button icon={<SaveOutlined />} disabled={!text.trim() || user?.role === 'leader'} onClick={save}>存入材料库</Button>
          </Space>
        </Card>
        <AiBox agent="ctas_extract" disabled={!text.trim()} title="多模态要素抽取（智能体）"
          prompt={() => `请从下面的信访材料中抽取：被反映人、单位、职务、时间、事项、证据线索，按表格输出，每项注明原文出处；无法确定的写「未提及」，不要推测。\n\n${text}`} />
      </div>
      <Card size="small" title="抽取结果（规则引擎）" extra={<span className="bd-note">{DEMO_NOTE}</span>}>
        {el ? <Elements el={el} /> : <Empty description="粘贴或导入材料后点「抽取要素」" />}
      </Card>
    </div>
  )
}

interface DupItem {
  id: number; code: string; channel: string; status: string; created_at: string; content: string
  dims: Record<string, string[]>; text_sim: number; hit_dims: string[]; level: string
}

function Dup({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<{ items: DupItem[]; note: string; elements: El } | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try { setRes((await api.post(`${BASE}/dup`, { text })).data) } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
  }
  return (
    <div className="bd-col">
      <Card size="small" title="待比对的信访件">
        <SourceBox seg="petition" value={text} onChange={setText} samples={SAMPLES} rows={6} />
        <Button type="primary" style={{ marginTop: 10 }} loading={busy} disabled={!text.trim()} onClick={run}>与本部门材料库比对</Button>
      </Card>
      {res && (
        <Card size="small" title={`比对结果：疑似重复 ${res.items.filter((x) => x.level === '疑似重复').length} 件，疑似关联 ${res.items.filter((x) => x.level === '疑似关联').length} 件`}>
          <Alert type="warning" showIcon message={res.note} style={{ marginBottom: 10 }} />
          <Table size="small" rowKey="id" dataSource={res.items} pagination={false}
            columns={[
              { title: '提示', dataIndex: 'level', width: 90, render: (v) => <Tag color={v === '疑似重复' ? 'red' : 'orange'}>{v}</Tag> },
              { title: '编号', dataIndex: 'code', width: 140 },
              {
                title: '命中维度', width: 220, render: (_, r) => (
                  <div className="bd-dims">
                    {['人', '事', '单位', '时间'].map((k) => (
                      <span key={k} className={`bd-dim${r.dims[k]?.length ? ' on' : ''}`} title={(r.dims[k] || []).join('、')}>
                        {k}{r.dims[k]?.length ? `：${r.dims[k].slice(0, 2).join('、')}` : ''}
                      </span>
                    ))}
                  </div>
                ),
              },
              { title: '文本相似', dataIndex: 'text_sim', width: 80, render: (v) => `${Math.round(v * 100)}%` },
              { title: '内容', dataIndex: 'content', ellipsis: true },
              { title: '收件', dataIndex: 'created_at', width: 100, render: (v) => v.slice(0, 10) },
            ]} />
          {!res.items.length && <Empty description="本部门材料库里没有疑似重复或关联的信访件" />}
        </Card>
      )}
    </div>
  )
}

function Qc({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try { setRes((await api.post(`${BASE}/qc`, { text })).data) } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
  }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="受理材料">
          <SourceBox seg="petition" value={text} onChange={setText} samples={SAMPLES} rows={12} />
          <Button type="primary" style={{ marginTop: 10 }} loading={busy} disabled={!text.trim()} onClick={run}>质检</Button>
        </Card>
        <AiBox agent="ctas_analyst" disabled={!text.trim()} title="补充质检（智能体）"
          prompt={() => `请对下面的信访举报材料做受理要素完整性与前后矛盾检查：列出缺少的受理要素（被反映人、单位职务、时间、具体事项、证据线索、实名联系方式），并逐条指出前后矛盾之处（引用原文）。只提示，不下结论。\n\n${text}`} />
      </div>
      <Card size="small" title="质检结果">
        {!res ? <Empty description="粘贴或导入材料后点「质检」" /> : (
          <>
            <Space style={{ marginBottom: 12 }}>
              <Tag color={res.verdict === '要素完整' ? 'green' : res.conflicts.length ? 'red' : 'orange'} style={{ fontSize: 14, padding: '2px 10px' }}>{res.verdict}</Tag>
              <span className="cx-muted">完整度评分 {res.score}</span>
            </Space>
            {res.missing.map((m: any, i: number) => <div key={`m${i}`} className="bd-issue miss"><Tag color="orange">缺项</Tag><span><b>{m.item}</b>：{m.msg}</span></div>)}
            {res.conflicts.map((m: any, i: number) => <div key={`c${i}`} className="bd-issue conflict"><Tag color="red">矛盾</Tag><span><b>{m.item}</b>：{m.msg}</span></div>)}
            {!res.missing.length && !res.conflicts.length && <div className="bd-issue ok"><Tag color="green">通过</Tag>受理要素齐全，未发现前后矛盾。</div>}
            <div style={{ marginTop: 12 }}><Elements el={res.elements} /></div>
          </>
        )}
      </Card>
    </div>
  )
}

function Library() {
  const { user } = useAuth()
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<{ total: number; items: any[] }>({ total: 0, items: [] })
  const [stats, setStats] = useState<any>(null)
  const load = useCallback(() => {
    api.get(`${BASE}/items`, { params: { q, page, size: 15 } }).then((r) => setData(r.data)).catch((e) => message.error(errMsg(e)))
  }, [q, page])
  useEffect(() => { load() }, [load])
  useEffect(() => { api.get(`${BASE}/stats`).then((r) => setStats(r.data)).catch(() => undefined) }, [data.total])
  const del = async (id: number) => {
    try { await api.delete(`${BASE}/items/${id}`); message.success('已删除'); load() } catch (e) { message.error(errMsg(e)) }
  }
  return (
    <div className="bd-col">
      {stats && (
        <div className="bd-grid-3">
          <Dist title="来源渠道" data={stats.channel} />
          <Dist title="问题类别（自动识别）" data={stats.types} color="#c2410c" />
          <Dist title="办理状态" data={stats.status} color="#15803d" />
        </div>
      )}
      <Card size="small" title={`本部门信访材料库（${data.total} 件）`}
        extra={<Input.Search allowClear size="small" placeholder="编号、内容关键字" style={{ width: 240 }} prefix={<SearchOutlined />}
          onSearch={(v) => { setPage(1); setQ(v) }} />}>
        <Table size="small" rowKey="id" dataSource={data.items}
          pagination={{ current: page, pageSize: 15, total: data.total, onChange: setPage, showSizeChanger: false }}
          expandable={{ expandedRowRender: (r) => <div className="bd-quote" style={{ whiteSpace: 'pre-wrap' }}>{r.content}</div> }}
          columns={[
            { title: '编号', dataIndex: 'code', width: 150 },
            { title: '渠道', dataIndex: 'channel', width: 70 },
            { title: '被反映人', dataIndex: 'persons', width: 130, render: (v) => <Tags items={v} color="red" /> },
            { title: '事项', dataIndex: 'matters', width: 200, render: (v) => <Tags items={v} color="orange" /> },
            { title: '内容', dataIndex: 'content', ellipsis: true },
            { title: '收件', dataIndex: 'created_at', width: 100, render: (v) => v.slice(0, 10) },
            {
              title: '', width: 60, render: (_, r) => user?.role !== 'leader' && (
                <Popconfirm title={`删除 ${r.code}？`} onConfirm={() => del(r.id)}><Button size="small" type="link" danger>删除</Button></Popconfirm>
              ),
            },
          ]} />
      </Card>
    </div>
  )
}

export default function Petition() {
  const sub = useSub(BASE)
  const [text, setText] = useState('')
  return (
    <BoardPage icon={<MailOutlined />} title="智慧信访" base={BASE}
      sub="信访件要素抽取、重复 / 关联件多维比对（只提示疑似重复，不自动合并）、受理要素完整性与矛盾质检；导入并保存的材料落在本部门。"
      tabs={[{ key: '', label: '要素抽取' }, { key: 'dup', label: '重复关联比对' }, { key: 'qc', label: '受理质检' }, { key: 'library', label: '信访材料库' }]}>
      {sub === '' && <Extract text={text} setText={setText} />}
      {sub === 'dup' && <Dup text={text} setText={setText} />}
      {sub === 'qc' && <Qc text={text} setText={setText} />}
      {sub === 'library' && <Library />}
    </BoardPage>
  )
}
