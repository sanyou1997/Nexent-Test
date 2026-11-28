import { useEffect, useState } from 'react'
import {
  Alert, Button, Card, Col, Drawer, Empty, Input, List, Modal, Popconfirm, Row, Select, Space, Spin, Switch, Tag,
  Typography, message,
} from 'antd'
import { DeleteOutlined, EditOutlined, EyeOutlined, FileWordOutlined, PlusOutlined } from '@ant-design/icons'
import { api, errMsg } from '../../api/client'
import { useAuth } from '../../auth'

// 文书校验页的两个资料库：质检规则库、文书模板库。
// v3：平台共享内容各部门只读（平台管理员维护），部门新建的只对本部门生效。

const RULE_CATS = ['规范表述', '绝对化表述', '敏感规范词', '政治表述', '数字金额规范', '上下文']

interface Rule {
  id: number; category: string; level: string; term: string; suggestion: string
  is_regex: boolean; enabled: boolean; builtin: boolean; shared?: boolean
}

function useCanEdit() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  return (shared?: boolean) => (isAdmin ? !!shared : !shared)
}

export function RuleLibraryDrawer({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged?: () => void }) {
  const canEdit = useCanEdit()
  const [rules, setRules] = useState<Rule[]>([])
  const [loading, setLoading] = useState(false)
  const [form, setForm] = useState<(Omit<Rule, 'id' | 'builtin'> & { id: number | null }) | null>(null)

  const load = async () => {
    setLoading(true)
    try { setRules((await api.get('/verify/rules')).data) } catch (e) { message.error(errMsg(e)) } finally { setLoading(false) }
  }
  useEffect(() => { if (open) load() }, [open])

  const toggle = async (r: Rule) => {
    try {
      await api.put(`/verify/rules/${r.id}`, { enabled: !r.enabled })
      setRules((rs) => rs.map((x) => (x.id === r.id ? { ...x, enabled: !x.enabled } : x)))
      onChanged?.()
    } catch (e) { message.error(errMsg(e)) }
  }
  const del = async (id: number) => {
    try { await api.delete(`/verify/rules/${id}`); setRules((rs) => rs.filter((x) => x.id !== id)); onChanged?.() } catch (e) { message.error(errMsg(e)) }
  }
  const save = async () => {
    if (!form) return
    if (!form.term.trim()) { message.warning('匹配词 / 正则不能为空'); return }
    const { id, ...body } = form
    try {
      if (id != null) await api.put(`/verify/rules/${id}`, body)
      else await api.post('/verify/rules', body)
      message.success(id != null ? '规则已更新' : '规则已新增')
      setForm(null)
      await load()
      onChanged?.()
    } catch (e) { message.error(errMsg(e)) }
  }

  return (
    <Drawer title="质检规则库" width={720} open={open} onClose={onClose}
      extra={<Button type="primary" icon={<PlusOutlined />}
        onClick={() => setForm({ id: null, category: '规范表述', level: 'warn', term: '', suggestion: '', is_regex: false, enabled: true })}>新增规则</Button>}>
      <Alert type="info" showIcon style={{ marginBottom: 12 }}
        message="规范表述、敏感规范词、政治表述等词表参与每次校验。平台规则各部门只读；本部门新增的规则只对本部门生效，新增或停用后重新校验即生效。" />
      <Spin spinning={loading}>
        {!rules.length && <Empty description="暂无规则" />}
        {RULE_CATS.map((cat) => {
          const list = rules.filter((r) => r.category === cat)
          if (!list.length) return null
          return (
            <div key={cat} style={{ marginBottom: 16 }}>
              <Typography.Title level={5} style={{ margin: '4px 0 8px' }}>{cat}</Typography.Title>
              <List size="small" dataSource={list} renderItem={(r) => {
                const editable = canEdit(r.shared)
                return (
                  <List.Item className="gw-rule" style={{ opacity: r.enabled ? 1 : 0.5 }}>
                    <div style={{ flex: 1 }}>
                      <Space wrap size={4}>
                        <Tag color={r.level === 'error' ? 'red' : r.level === 'warn' ? 'orange' : 'blue'}>
                          {r.level === 'error' ? '必改' : r.level === 'warn' ? '建议' : '提示'}</Tag>
                        {r.shared ? <Tag color="geekblue">平台</Tag> : <Tag color="green">本部门</Tag>}
                        {r.is_regex && <Tag color="purple">正则</Tag>}
                        <code>{r.term}</code>
                      </Space>
                      <div className="gw-muted" style={{ marginTop: 4 }}>{r.suggestion}</div>
                    </div>
                    {editable ? (
                      <Space>
                        <Switch size="small" checked={r.enabled} onChange={() => toggle(r)} />
                        <Button size="small" icon={<EditOutlined />} onClick={() => setForm({ ...r })} />
                        <Popconfirm title="删除这条规则？" onConfirm={() => del(r.id)}>
                          <Button size="small" danger icon={<DeleteOutlined />} />
                        </Popconfirm>
                      </Space>
                    ) : <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.enabled ? '已启用' : '已停用'} · 只读</Typography.Text>}
                  </List.Item>
                )
              }} />
            </div>
          )
        })}
      </Spin>
      <Modal title={form?.id != null ? '编辑质检规则' : '新增质检规则'} open={!!form} onCancel={() => setForm(null)}
        onOk={save} okText="保存" cancelText="取消" width={560}>
        {form && (
          <Space direction="vertical" style={{ width: '100%' }} size={12}>
            <div><Typography.Text strong>类别</Typography.Text>
              <Select style={{ width: '100%', marginTop: 4 }} value={form.category} onChange={(v) => setForm({ ...form, category: v })}
                options={RULE_CATS.map((c) => ({ value: c, label: c }))} /></div>
            <div><Typography.Text strong>级别</Typography.Text>
              <Select style={{ width: '100%', marginTop: 4 }} value={form.level} onChange={(v) => setForm({ ...form, level: v })}
                options={[{ value: 'error', label: '必改' }, { value: 'warn', label: '建议' }, { value: 'info', label: '提示' }]} /></div>
            <div><Typography.Text strong>匹配词 / 正则</Typography.Text>
              <Input style={{ marginTop: 4 }} value={form.term} onChange={(e) => setForm({ ...form, term: e.target.value })}
                placeholder={form.is_regex ? '如：\\d+\\s*万(?!\\s*元)' : '如：双规'} />
              <Space style={{ marginTop: 6 }}><Switch size="small" checked={form.is_regex} onChange={(v) => setForm({ ...form, is_regex: v })} />
                <Typography.Text type="secondary">按正则表达式匹配</Typography.Text></Space></div>
            <div><Typography.Text strong>修改建议</Typography.Text>
              <Input.TextArea rows={2} style={{ marginTop: 4 }} value={form.suggestion}
                onChange={(e) => setForm({ ...form, suggestion: e.target.value })} placeholder="如：规范表述为「留置」" /></div>
            <Space><Switch size="small" checked={form.enabled} onChange={(v) => setForm({ ...form, enabled: v })} />
              <Typography.Text type="secondary">启用（参与校验）</Typography.Text></Space>
          </Space>
        )}
      </Modal>
    </Drawer>
  )
}

interface Tpl {
  id: number; name: string; doc_type: string; template: string; shared?: boolean
  fields: { key: string; label: string; placeholder: string }[]
}

/** 文书模板库：选模板 → 填字段 → 生成正文交给 onUse（作为素材导入工作台） */
export function TemplateLibraryDrawer({ open, onClose, onUse, draftText }: {
  open: boolean; onClose: () => void; onUse: (content: string, name: string) => void; draftText?: string
}) {
  const canEdit = useCanEdit()
  const [list, setList] = useState<Tpl[]>([])
  const [loading, setLoading] = useState(false)
  const [using, setUsing] = useState<Tpl | null>(null)
  const [vals, setVals] = useState<Record<string, string>>({})
  const [preview, setPreview] = useState<Tpl | null>(null)
  const [edit, setEdit] = useState<{ id: number | null; name: string; doc_type: string; template: string } | null>(null)

  const load = async () => {
    setLoading(true)
    try { setList((await api.get('/documents/templates')).data) } catch (e) { message.error(errMsg(e)) } finally { setLoading(false) }
  }
  useEffect(() => { if (open) load() }, [open])

  const render = async () => {
    if (!using) return
    try {
      // 只传已填写的字段：未传的占位符由后端统一标记为〔待补充〕（传空串会被直接替换成空白）
      const filled = Object.fromEntries(Object.entries(vals).filter(([, v]) => v.trim()))
      const { data } = await api.post(`/documents/templates/${using.id}/render`, { fields: filled })
      setUsing(null)
      onUse(data.content, data.template_name || using.name)
      if (data.pending) message.info(`还有 ${data.pending} 处〔待补充〕，校验时会列为必须修正`)
    } catch (e) { message.error(errMsg(e)) }
  }
  const save = async () => {
    if (!edit) return
    if (!edit.name.trim()) { message.warning('请填写模板名称'); return }
    try {
      const body = { name: edit.name, doc_type: edit.doc_type, template: edit.template }
      if (edit.id == null) await api.post('/documents/templates', body)
      else await api.put(`/documents/templates/${edit.id}`, body)
      message.success('模板已保存')
      setEdit(null)
      await load()
    } catch (e) { message.error(errMsg(e)) }
  }
  const del = async (id: number) => {
    try { await api.delete(`/documents/templates/${id}`); message.success('已删除'); await load() } catch (e) { message.error(errMsg(e)) }
  }

  return (
    <Drawer title="文书模板库" width={760} open={open} onClose={onClose}
      extra={<Space>
        {draftText && <Button onClick={() => setEdit({ id: null, name: '', doc_type: '自定义', template: draftText })}>当前文稿存为模板</Button>}
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setEdit({ id: null, name: '', doc_type: '自定义', template: '' })}>新增模板</Button>
      </Space>}>
      <Alert type="info" showIcon style={{ marginBottom: 12 }}
        message="选模板、填字段，生成的正文直接进入校验与规范化；未填的字段标记为〔待补充〕。平台模板各部门只读，本部门模板只对本部门可见。" />
      <Spin spinning={loading}>
        {!list.length && <Empty description="暂无模板" />}
        {[...new Set(list.map((t) => t.doc_type))].map((dt) => (
          <div key={dt} style={{ marginBottom: 16 }}>
            <Typography.Title level={5} style={{ margin: '4px 0 8px' }}>{dt}</Typography.Title>
            <Row gutter={[8, 8]}>
              {list.filter((t) => t.doc_type === dt).map((t) => (
                <Col key={t.id} span={12}>
                  <Card size="small" style={{ height: '100%' }} actions={[
                    <Button key="u" size="small" type="link" icon={<FileWordOutlined />}
                      onClick={() => { setUsing(t); setVals(Object.fromEntries((t.fields || []).map((f) => [f.key, '']))) }}>使用</Button>,
                    <Button key="p" size="small" type="link" icon={<EyeOutlined />} onClick={() => setPreview(t)}>预览</Button>,
                    ...(canEdit(t.shared) ? [
                      <Button key="e" size="small" type="link" icon={<EditOutlined />}
                        onClick={() => setEdit({ id: t.id, name: t.name, doc_type: t.doc_type, template: t.template })}>编辑</Button>,
                      <Popconfirm key="d" title="删除该模板？" onConfirm={() => del(t.id)}>
                        <Button size="small" type="link" danger icon={<DeleteOutlined />}>删除</Button>
                      </Popconfirm>] : []),
                  ]}>
                    <div style={{ fontWeight: 500, marginBottom: 4 }}>{t.name}</div>
                    <Space wrap size={4}>
                      {t.shared ? <Tag color="geekblue">平台</Tag> : <Tag color="green">本部门</Tag>}
                      <Tag>{(t.fields || []).length} 个字段</Tag>
                    </Space>
                  </Card>
                </Col>
              ))}
            </Row>
          </div>
        ))}
      </Spin>

      <Modal title={`使用模板 · ${using?.name ?? ''}`} open={!!using} width={560} onCancel={() => setUsing(null)}
        onOk={render} okText="生成并导入" cancelText="取消">
        <div style={{ maxHeight: 420, overflow: 'auto', paddingRight: 4 }}>
          {!(using?.fields || []).length && <Alert type="info" showIcon message="该模板没有需要填写的字段，将原样导入。" />}
          {(using?.fields || []).map((f) => (
            <div key={f.key} style={{ marginBottom: 10 }}>
              <Typography.Text strong>{f.label}</Typography.Text>
              <Input style={{ marginTop: 4 }} value={vals[f.key] ?? ''} placeholder={f.placeholder || `请填写${f.label}`}
                onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} />
            </div>
          ))}
        </div>
      </Modal>
      <Modal title={`模板预览 · ${preview?.name ?? ''}`} open={!!preview} width={640} onCancel={() => setPreview(null)}
        footer={<Button onClick={() => setPreview(null)}>关闭</Button>}>
        <pre className="gw-pre">{preview?.template}</pre>
      </Modal>
      <Modal title={edit?.id == null ? '新增本部门模板' : `编辑模板 · ${edit?.name}`} open={!!edit} width={680}
        onCancel={() => setEdit(null)} onOk={save} okText="保存" cancelText="取消">
        {edit && (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <Input value={edit.name} maxLength={60} placeholder="模板名称，如：谈话通知书" onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
            <Input value={edit.doc_type} maxLength={30} placeholder="文书类型" onChange={(e) => setEdit({ ...edit, doc_type: e.target.value })} />
            <Input.TextArea rows={12} value={edit.template} placeholder={'用 {{字段名}} 标记需要填写的内容'}
              onChange={(e) => setEdit({ ...edit, template: e.target.value })} />
          </Space>
        )}
      </Modal>
    </Drawer>
  )
}
