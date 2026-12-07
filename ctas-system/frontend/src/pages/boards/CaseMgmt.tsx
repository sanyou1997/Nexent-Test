import { useEffect, useState } from 'react'
import { Alert, Button, Card, DatePicker, Empty, Input, Select, Space, Table, Tag, Upload, message } from 'antd'
import { ReconciliationOutlined, UploadOutlined, ReloadOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { api, errMsg } from '../../api/client'
import { AiBox, BoardPage, Dist, SourceBox, Stat, useSub } from './kit'

const BASE = '/case-mgmt'
const LEVEL_COLOR: Record<string, string> = { 已超期: 'red', 临期: 'orange', 正常: 'blue', 已办结: 'default' }
const KIND_COLOR: Record<string, string> = { 要素缺项: 'orange', 编号规范: 'purple', 编号重复: 'magenta', 重复线索: 'red' }

function ClueCheck() {
  const [res, setRes] = useState<any>(null)
  const [src, setSrc] = useState('本部门台账')
  const [busy, setBusy] = useState(false)
  const runLedger = async () => {
    setBusy(true)
    try { setRes((await api.get(`${BASE}/clue-check`)).data); setSrc('本部门台账') } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
  }
  useEffect(() => { runLedger() }, [])
  const upload = async (f: File) => {
    const fd = new FormData()
    fd.append('file', f)
    setBusy(true)
    try { const r = await api.post(`${BASE}/clue-check/upload`, fd); setRes(r.data); setSrc(r.data.name) } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
    return false
  }
  const rows = res?.rows || []
  return (
    <div className="bd-col">
      <div className="bd-grid-4">
        <Stat label="台账条数" value={res?.total ?? '-'} />
        <Stat label="有问题的条目" value={res?.problem_rows ?? '-'} tone="orange" />
        <Stat label="重复线索" value={res?.kinds?.['重复线索'] ?? 0} tone="red" />
        <Stat label="编号不规范" value={(res?.kinds?.['编号规范'] ?? 0) + (res?.kinds?.['编号重复'] ?? 0)} tone="blue" />
      </div>
      <Card size="small" title={`校验结果 · ${src}`} extra={
        <Space>
          <Button size="small" icon={<ReloadOutlined />} loading={busy} onClick={runLedger}>校验本部门台账</Button>
          <Upload accept=".xlsx,.csv" showUploadList={false} beforeUpload={upload}>
            <Button size="small" icon={<UploadOutlined />}>上传台账（Excel / CSV）</Button>
          </Upload>
        </Space>
      }>
        <Alert type="info" showIcon style={{ marginBottom: 10 }}
          message="校验三项：要素完整（被反映人、单位职务、案由、内容、来源、问题类型）、重复线索（同一被反映人 + 单位）、编号规范（字母前缀 + 8 位日期 + 3 位序号）。上传的台账只校验、不保存。" />
        <Table size="small" rowKey="row" dataSource={rows} pagination={{ pageSize: 15 }}
          rowClassName={(r: any) => (r.issues.length ? '' : 'ant-table-row-ok')}
          columns={[
            { title: '行', dataIndex: 'row', width: 50 },
            { title: '线索编号', dataIndex: 'code', width: 150, render: (v) => v || <span className="cx-muted">（空）</span> },
            { title: '被反映人', dataIndex: 'subject', width: 90 },
            { title: '案由', dataIndex: 'title', ellipsis: true },
            {
              title: '校验提示', dataIndex: 'issues', render: (v: any[]) => v.length
                ? v.map((x, i) => <div key={i} style={{ marginBottom: 2 }}><Tag color={KIND_COLOR[x.kind]}>{x.kind}</Tag>{x.msg}</div>)
                : <Tag color="green">通过</Tag>,
            },
          ]} />
      </Card>
    </div>
  )
}

function Deadline() {
  const [res, setRes] = useState<any>(null)
  const [rule, setRule] = useState('letter')
  const [start, setStart] = useState(dayjs())
  const [calc, setCalc] = useState<any>(null)
  useEffect(() => { api.get(`${BASE}/deadlines`).then((r) => setRes(r.data)).catch((e) => message.error(errMsg(e))) }, [])
  const doCalc = async () => {
    try { setCalc((await api.post(`${BASE}/deadline-calc`, { rule, start: start.format('YYYY-MM-DD') })).data) } catch (e) { message.error(errMsg(e)) }
  }
  const items = (res?.items || []).filter((x: any) => x.level !== '已办结')
  return (
    <div className="bd-col">
      <div className="bd-grid-4">
        <Stat label="已超期" value={res?.counts?.['已超期'] ?? 0} tone="red" />
        <Stat label="5 日内到期" value={res?.counts?.['临期'] ?? 0} tone="orange" />
        <Stat label="正常" value={res?.counts?.['正常'] ?? 0} tone="blue" />
        <Stat label="已办结（不再提醒）" value={res?.counts?.['已办结'] ?? 0} tone="green" />
      </div>
      <Card size="small" title="程序时限提醒（本部门台账）">
        {res?.note && <Alert type="warning" showIcon message={res.note} style={{ marginBottom: 10 }} />}
        <Table size="small" rowKey={(r: any) => `${r.case_id}-${r.rule}`} dataSource={items} pagination={{ pageSize: 12 }}
          columns={[
            { title: '状态', dataIndex: 'level', width: 80, render: (v) => <Tag color={LEVEL_COLOR[v]}>{v}</Tag> },
            { title: '线索编号', dataIndex: 'code', width: 150 },
            { title: '被反映人', dataIndex: 'subject', width: 90 },
            { title: '时限节点', dataIndex: 'label', width: 130 },
            { title: '起算', dataIndex: 'start', width: 100 },
            { title: '截止', dataIndex: 'due', width: 100 },
            { title: '剩余', dataIndex: 'left_days', width: 90, render: (v) => (v < 0 ? <b style={{ color: '#b91c1c' }}>超 {-v} 天</b> : `${v} 天`) },
            { title: '依据', dataIndex: 'basis', ellipsis: true },
          ]} />
      </Card>
      <Card size="small" title="时限计算器">
        <Space wrap>
          <Select value={rule} onChange={setRule} style={{ width: 200 }}
            options={(res?.rules || []).map((r: any) => ({ value: r.key, label: r.label }))} />
          <DatePicker value={start} onChange={(d) => d && setStart(d)} allowClear={false} />
          <Button type="primary" onClick={doCalc}>计算截止日期</Button>
        </Space>
        {calc && (
          <div className="bd-issue ok" style={{ marginTop: 10 }}>
            <Tag color={LEVEL_COLOR[calc.level]}>{calc.level}</Tag>
            <span>{calc.label}：自 {calc.start} 起，截止 <b>{calc.due}</b>（剩余 {calc.left_days} 天）。{calc.basis}</span>
          </div>
        )}
      </Card>
    </div>
  )
}

const REVIEW_SAMPLE = '经查，周某某，男，1978年出生，某县自然资源局副局长。2025年9月至2026年2月，周某某先后3次收受某房地产开发公司负责人所送购物卡，'
  + '共计价值3万元，有银行流水、证人证言等证据相互印证。周某某的上述行为违反了廉洁纪律，依据《中国共产党纪律处分条例》第九十七条，'
  + '经县纪委常委会研究，决定给予周某某党内严重警告处分。'

function Review({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<any>(null)
  const run = async () => {
    try { setRes((await api.post(`${BASE}/review`, { text })).data) } catch (e) { message.error(errMsg(e)) }
  }
  const ST: Record<string, string> = { 符合: 'green', 部分符合: 'orange', 未见: 'red' }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="案件材料（审查调查报告、处分决定等）">
          <SourceBox seg="case-mgmt" value={text} onChange={setText} rows={12} samples={[{ label: '示例：处分决定摘录', text: REVIEW_SAMPLE }]} />
          <Button type="primary" style={{ marginTop: 10 }} disabled={!text.trim()} onClick={run}>逐项评查</Button>
        </Card>
        <AiBox agent="ctas_analyst" disabled={!text.trim()} title="评查意见（智能体）"
          prompt={() => `请按案件质量评查的要求（事实认定、证据、定性依据、处理意见、从轻从重情节、程序手续、本人陈述、涉案财物、文书规范），逐项检查下列案件材料，列出问题清单草稿，每条写明问题和依据。\n\n${text}`} />
      </div>
      <Card size="small" title={res ? `评查清单 · ${res.summary}` : '评查清单'}>
        {!res ? <Empty description="粘贴或导入材料后点「逐项评查」" /> : (
          <>
            <Table size="small" rowKey="item" dataSource={res.items} pagination={false}
              columns={[
                { title: '评查项', dataIndex: 'item', width: 100 },
                { title: '要点', dataIndex: 'point' },
                { title: '结论', dataIndex: 'status', width: 80, render: (v) => <Tag color={ST[v]}>{v}</Tag> },
                { title: '材料中见到', dataIndex: 'evidence', width: 180, render: (v: string[]) => v.join('、') || '-' },
              ]} />
            <div style={{ marginTop: 12, fontWeight: 600 }}>问题清单草稿</div>
            <pre className="bd-pre">{res.draft.join('\n') || '未发现问题。'}</pre>
          </>
        )}
      </Card>
    </div>
  )
}

function Board() {
  const [st, setSt] = useState<any>(null)
  useEffect(() => { api.get(`${BASE}/board`).then((r) => setSt(r.data)).catch((e) => message.error(errMsg(e))) }, [])
  if (!st) return <Card loading />
  const dc = st.deadline_counts || {}
  return (
    <div className="bd-col">
      <div className="bd-grid-4">
        <Stat label="线索 / 案件总数" value={st.total} />
        <Stat label="审查调查超期" value={st.overdue.length} tone="red" />
        <Stat label="程序时限已超期" value={dc['已超期'] || 0} tone="red" />
        <Stat label="5 日内到期" value={dc['临期'] || 0} tone="orange" />
      </div>
      <div className="bd-grid-3">
        <Dist title="处置方式分布" data={st.disposition} />
        <Dist title="领域（问题类型）分布" data={st.problem_type} color="#c2410c" />
        <Dist title="线索来源" data={st.source} color="#15803d" />
      </div>
      <div className="bd-grid">
        <Dist title="办理状态" data={st.status} color="#7c3aed" />
        <Dist title="近 12 个月新增" data={st.monthly} color="#0891b2" />
      </div>
      <Card size="small" title="超期 / 临期提示（只读）">
        <Table size="small" rowKey={(r: any) => `${r.case_id}-${r.rule}`} dataSource={st.deadline_alerts} pagination={false}
          locale={{ emptyText: '没有超期或临期的事项' }}
          columns={[
            { title: '状态', dataIndex: 'level', width: 80, render: (v) => <Tag color={LEVEL_COLOR[v]}>{v}</Tag> },
            { title: '线索编号', dataIndex: 'code', width: 150 },
            { title: '被反映人', dataIndex: 'subject', width: 90 },
            { title: '时限节点', dataIndex: 'label', width: 130 },
            { title: '截止', dataIndex: 'due', width: 100 },
            { title: '剩余', dataIndex: 'left_days', render: (v) => (v < 0 ? `超 ${-v} 天` : `${v} 天`) },
          ]} />
      </Card>
    </div>
  )
}

function Law({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<any>(null)
  const run = async () => {
    try { setRes((await api.post(`${BASE}/law-compare`, { text })).data) } catch (e) { message.error(errMsg(e)) }
  }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="问题事实描述">
          <Input.TextArea rows={6} value={text} onChange={(e) => setText(e.target.value)}
            placeholder="如：某局副局长在土地出让审批中为亲属经营的公司谋取利益，收受购物卡 3 万元" />
          <Space style={{ marginTop: 10 }}>
            <Button type="primary" disabled={!text.trim()} onClick={run}>对照条款</Button>
            <Button onClick={() => setText('某局副局长在土地出让审批中为亲属经营的公司谋取利益，并收受该公司购物卡3万元，春节期间接受宴请。')}>示例</Button>
          </Space>
        </Card>
        <AiBox agent="ctas_law_qa" disabled={!text.trim()} title="定性分析（法规问答智能体）"
          prompt={() => `下面是一段问题事实，请依据法规库分析可能违反的纪律和法律条款，逐条给出条款原文要点和适用理由，说明需要进一步查明的事实。只作参考，不下最终结论。\n\n${text}`} />
      </div>
      <Card size="small" title="纪法条款适用对照">
        {!res ? <Empty description="输入问题事实后点「对照条款」" /> : (
          <>
            <Alert type="info" showIcon message={res.note} style={{ marginBottom: 10 }} />
            {res.matches.map((m: any) => (
              <div key={m.problem} className="bd-issue miss" style={{ display: 'block' }}>
                <div><b>{m.problem}</b> <Tag color="red">{m.nature}</Tag></div>
                <div style={{ marginTop: 4 }}>{m.clause}</div>
                <div className="cx-muted">命中：{m.hit.join('、')}</div>
              </div>
            ))}
            {!res.matches.length && <div className="cx-muted">常见问题库里没有匹配项，请看下方法规库检索结果。</div>}
            <div style={{ fontWeight: 600, margin: '12px 0 6px' }}>法规库检索</div>
            {res.regulations.map((h: any, i: number) => (
              <div key={i} className="bd-quote"><b>《{h.regulation}》{h.article_no}</b>：{h.content}</div>
            ))}
          </>
        )}
      </Card>
    </div>
  )
}

export default function CaseMgmt() {
  const sub = useSub(BASE)
  const [text, setText] = useState('')
  const [fact, setFact] = useState('')
  return (
    <BoardPage icon={<ReconciliationOutlined />} title="智慧案管" base={BASE}
      sub="线索台账辅助校验、程序时限提示（只提醒不审批）、案件质量评查清单、统计只读看板、纪法条款适用对照；文书校核见「公文校对」。"
      tabs={[{ key: '', label: '线索台账校验' }, { key: 'deadline', label: '程序时限提示' }, { key: 'review', label: '质量评查清单' },
        { key: 'board', label: '统计看板' }, { key: 'law', label: '纪法条款对照' }]}>
      {sub === '' && <ClueCheck />}
      {sub === 'deadline' && <Deadline />}
      {sub === 'review' && <Review text={text} setText={setText} />}
      {sub === 'board' && <Board />}
      {sub === 'law' && <Law text={fact} setText={setFact} />}
    </BoardPage>
  )
}
