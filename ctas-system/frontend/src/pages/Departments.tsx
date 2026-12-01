import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Alert, Button, Card, Checkbox, Drawer, Empty, Form, Input, InputNumber, Popconfirm, Space,
  Switch, Table, Tabs, Tag, Tooltip, Typography, message,
} from 'antd'
import {
  ApiOutlined, ClusterOutlined, KeyOutlined, LockOutlined, PlusOutlined, ReloadOutlined, SettingOutlined, TeamOutlined,
} from '@ant-design/icons'
import { api, errMsg } from '../api/client'
import { ROLE_NAMES } from '../auth'
import PageHeader from '../components/PageHeader'

interface ModuleDef { key: string; label: string; group: string; kind: 'base' | 'ctas' | 'tool' | 'knowledge' | 'system' }
interface Catalog {
  modules: ModuleDef[]
  assignable: string[]
  kinds: Record<string, string>
  summary: { key: string; label: string }[]
}
interface Dept {
  id: number; code: string; name: string; description: string
  modules: string[]
  is_system: boolean; enabled: boolean; sort: number
  members: number; data: Record<string, number>; mcp_token: boolean; updated_at: string
}

/** 部门之间数据完全隔离（v3）：没有数据范围配置，也没有移交授权 */
const ISOLATION_NOTE = '部门之间数据完全隔离：每个部门只看得到本部门上传的数据，以及由它产生的识别、分析、生成结果和操作轨迹；'
  + '法规库、平台模板与平台报告语料为平台共享内容，各部门只读。平台管理员只看到各部门的数据量，看不到数据内容；'
  + '唯一例外是审理数据：委领导与平台管理员可只读查看案件审理室的审理事项、送审材料与审理文书。'

function deptBody(d: Dept, patch: Partial<Dept> = {}) {
  const x = { ...d, ...patch }
  return { code: x.code, name: x.name, description: x.description, modules: x.modules, enabled: x.enabled, sort: x.sort }
}

export default function Departments() {
  const nav = useNavigate()
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [depts, setDepts] = useState<Dept[]>([])
  const [loading, setLoading] = useState(false)
  const [tab, setTab] = useState('list')
  const [editing, setEditing] = useState<Dept | 'new' | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [{ data: c }, { data: d }] = await Promise.all([api.get('/departments/catalog'), api.get('/departments')])
      setCatalog(c)
      setDepts(d.items)
    } catch (e) { message.error(errMsg(e)) } finally { setLoading(false) }
  }, [])
  useEffect(() => { load() }, [load])

  const modLabel = useMemo(() => Object.fromEntries((catalog?.modules || []).map((m) => [m.key, m.label])), [catalog])
  const assignable = useMemo(() => (catalog?.modules || []).filter((m) => catalog?.assignable.includes(m.key)), [catalog])

  const save = async (d: Dept, patch: Partial<Dept>, ok = '已保存') => {
    try {
      await api.put(`/departments/${d.id}`, deptBody(d, patch))
      message.success(ok)
      await load()
    } catch (e) { message.error(errMsg(e)) }
  }

  const remove = async (d: Dept) => {
    try { await api.delete(`/departments/${d.id}`); message.success('已删除'); load() } catch (e) { message.error(errMsg(e)) }
  }

  const columns = [
    {
      title: '部门', dataIndex: 'name', width: 230,
      render: (_: any, d: Dept) => (
        <div>
          <Space size={6} wrap>
            <b>{d.name}</b>
            <Tag style={{ marginInlineEnd: 0 }}>{d.code}</Tag>
            {d.is_system && <Tag color="purple" style={{ marginInlineEnd: 0 }}>平台管理</Tag>}
            {!d.enabled && <Tag color="red" style={{ marginInlineEnd: 0 }}>已停用</Tag>}
          </Space>
          {d.description && <div style={{ color: '#64748b', fontSize: 12, marginTop: 4 }}>{d.description}</div>}
        </div>
      ),
    },
    {
      title: '账号', dataIndex: 'members', width: 70, align: 'center' as const,
      render: (n: number, d: Dept) => <Button type="link" size="small" onClick={() => nav(`/users?dept=${d.id}`)}>{n}</Button>,
    },
    {
      title: '功能模块', dataIndex: 'modules',
      render: (mods: string[], d: Dept) => d.is_system ? <span style={{ color: '#64748b' }}>系统管理（平台管理员）</span> : (
        <Tooltip title={mods.map((k) => modLabel[k] || k).join('、')}>
          <span>
            <b>{mods.length}</b><span style={{ color: '#64748b' }}> / {assignable.length} 个</span>
            {mods.length < assignable.length && (
              <span style={{ color: '#94a3b8', fontSize: 12 }}> · 未开通 {assignable.filter((m) => !mods.includes(m.key)).map((m) => m.label).join('、')}</span>
            )}
          </span>
        </Tooltip>
      ),
    },
    {
      title: '数据隔离', width: 110,
      render: (_: any, d: Dept) => d.is_system
        ? <Tooltip title={ISOLATION_NOTE}><Tag color="purple">审理数据只读</Tag></Tooltip>
        : <Tooltip title={ISOLATION_NOTE}><Tag color="green" icon={<LockOutlined />}>仅本部门</Tag></Tooltip>,
    },
    {
      title: '名下数据（条数）', dataIndex: 'data', width: 240,
      render: (data: Record<string, number>) => {
        const parts = (catalog?.summary || []).filter((s) => data[s.key]).map((s) => `${s.label} ${data[s.key]}`)
        return parts.length ? <span style={{ fontSize: 12, color: '#334155' }}>{parts.join(' · ')}</span> : <span style={{ color: '#94a3b8' }}>暂无</span>
      },
    },
    {
      title: 'MCP 令牌', dataIndex: 'mcp_token', width: 90,
      render: (v: boolean) => v ? <Tag color="green">已配置</Tag> : <span style={{ color: '#94a3b8' }}>未配置</span>,
    },
    {
      title: '操作', width: 170,
      render: (_: any, d: Dept) => (
        <Space size={4}>
          <Button size="small" type="link" icon={<SettingOutlined />} onClick={() => setEditing(d)}>配置</Button>
          {!d.is_system && (
            <Popconfirm title={d.enabled ? '停用后该部门账号将无法登录，确定停用？' : '确定启用该部门？'}
              onConfirm={() => save(d, { enabled: !d.enabled }, d.enabled ? '已停用' : '已启用')}>
              <Button size="small" type="link" danger={d.enabled}>{d.enabled ? '停用' : '启用'}</Button>
            </Popconfirm>
          )}
          {!d.is_system && (
            <Popconfirm title="仅能删除没有账号和数据的部门，确定删除？" onConfirm={() => remove(d)}>
              <Button size="small" type="link" danger>删除</Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        icon={<ClusterOutlined />}
        title="部门与权限"
        subtitle="部门决定开通哪些工具；部门之间数据完全隔离，每个部门只看得到本部门上传的数据及其过程、结果数据。"
        extra={<Space>
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing('new')}>新建部门</Button>
        </Space>}
      />
      <Alert type="success" showIcon icon={<LockOutlined />} style={{ marginBottom: 12 }} message={ISOLATION_NOTE} />
      <Card styles={{ body: { paddingTop: 4 } }}>
        <Tabs activeKey={tab} onChange={setTab} items={[
          {
            key: 'list', label: `部门（${depts.length}）`,
            children: <Table rowKey="id" size="middle" loading={loading} dataSource={depts} columns={columns} pagination={false}
              scroll={{ x: 1100 }} />,
          },
          {
            key: 'matrix', label: '模块权限矩阵',
            children: <ModuleMatrix depts={depts.filter((d) => !d.is_system)} modules={assignable} onSave={save} />,
          },
        ]} />
      </Card>
      {catalog && (
        <DeptDrawer
          open={!!editing} dept={editing === 'new' || !editing ? null : (depts.find((d) => d.id === editing.id) || editing)}
          depts={depts} catalog={catalog}
          onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load() }} onReload={load}
        />
      )}
    </>
  )
}

/** 模块 × 部门矩阵：直接勾选开通 / 关闭 */
function ModuleMatrix({ depts, modules, onSave }: {
  depts: Dept[]; modules: ModuleDef[]; onSave: (d: Dept, patch: Partial<Dept>, ok?: string) => Promise<void>
}) {
  const [busy, setBusy] = useState('')
  if (!depts.length) return <Empty description="暂无业务部门" />
  const toggle = async (d: Dept, key: string, on: boolean) => {
    setBusy(`${d.id}:${key}`)
    const mods = on ? [...d.modules, key] : d.modules.filter((k) => k !== key)
    await onSave(d, { modules: mods }, `${d.name}：已${on ? '开通' : '关闭'}「${modules.find((m) => m.key === key)?.label}」`)
    setBusy('')
  }
  let lastGroup = ''
  const rows = modules.map((m) => {
    const first = m.group !== lastGroup
    lastGroup = m.group
    return { ...m, first, span: first ? modules.filter((x) => x.group === m.group).length : 0 }
  })
  return (
    <>
      <Alert type="info" showIcon style={{ marginBottom: 12 }}
        message="勾选即开通，立即生效（该部门账号刷新页面后导航随之变化，未开通模块的接口直接拒绝访问）。工作台对所有部门开放；系统管理仅平台管理员可用。" />
      <Table rowKey="key" size="small" pagination={false} dataSource={rows} scroll={{ x: 300 + depts.length * 130 }}
        columns={[
          {
            title: '分组', dataIndex: 'group', width: 100, fixed: 'left' as const,
            onCell: (r: any) => ({ rowSpan: r.span }),
            render: (g: string) => <b style={{ color: '#334155' }}>{g}</b>,
          },
          {
            title: '功能模块', dataIndex: 'label', width: 170, fixed: 'left' as const,
            render: (l: string) => <Space size={6}>{l}</Space>,
          },
          ...depts.map((d) => ({
            title: (
              <div style={{ lineHeight: 1.3 }}>
                <div style={{ fontWeight: 600 }}>{d.name}</div>
              </div>
            ),
            key: `d${d.id}`, width: 130, align: 'center' as const,
            render: (_: any, m: ModuleDef) => (
              <Checkbox checked={d.modules.includes(m.key)} disabled={!d.enabled || busy === `${d.id}:${m.key}`}
                onChange={(e) => toggle(d, m.key, e.target.checked)} />
            ),
          })),
        ]} />
    </>
  )
}

/** 部门配置抽屉：基本信息 / 功能模块 / MCP 令牌 / 部门账号 */
function DeptDrawer({ open, dept, depts, catalog, onClose, onSaved, onReload }: {
  open: boolean; dept: Dept | null; depts: Dept[]; catalog: Catalog
  onClose: () => void; onSaved: () => void; onReload: () => void
}) {
  const nav = useNavigate()
  const [form] = Form.useForm()
  const [saving, setSaving] = useState(false)
  const [members, setMembers] = useState<any[]>([])
  const [token, setToken] = useState('')
  const mods: string[] = Form.useWatch('modules', form) || []

  useEffect(() => {
    if (!open) return
    setToken('')
    form.setFieldsValue(dept ? {
      name: dept.name, code: dept.code, description: dept.description, sort: dept.sort, enabled: dept.enabled,
      modules: dept.modules,
    } : {
      name: '', code: '', description: '', sort: (depts.length + 1) * 10, enabled: true,
      modules: catalog.assignable,
    })
    if (dept) api.get('/users', { params: { dept_id: dept.id } }).then(({ data }) => setMembers(data)).catch(() => setMembers([]))
    else setMembers([])
    // 只在打开 / 切换部门时重置表单（刷新列表后不覆盖未保存的修改）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, dept?.id])

  const groups = useMemo(() => {
    const out: { group: string; items: ModuleDef[] }[] = []
    for (const m of catalog.modules.filter((x) => catalog.assignable.includes(x.key))) {
      const g = out.find((x) => x.group === m.group)
      if (g) g.items.push(m)
      else out.push({ group: m.group, items: [m] })
    }
    return out
  }, [catalog])

  const setGroup = (items: ModuleDef[], on: boolean) => {
    const keys = items.map((i) => i.key)
    const next = on ? Array.from(new Set([...mods, ...keys])) : mods.filter((k) => !keys.includes(k))
    form.setFieldValue('modules', next)
  }

  const submit = async () => {
    const v = await form.validateFields()
    setSaving(true)
    try {
      const body = { ...v }
      if (dept) await api.put(`/departments/${dept.id}`, body)
      else await api.post('/departments', body)
      message.success(dept ? '部门配置已保存' : '部门已创建')
      onSaved()
    } catch (e) { message.error(errMsg(e)) } finally { setSaving(false) }
  }

  const issueToken = async () => {
    if (!dept) return
    try {
      const { data } = await api.post(`/departments/${dept.id}/mcp-token`)
      setToken(data.token)
      onReload()
    } catch (e) { message.error(errMsg(e)) }
  }
  const revokeToken = async () => {
    if (!dept) return
    try { await api.delete(`/departments/${dept.id}/mcp-token`); message.success('令牌已撤销'); setToken(''); onReload() }
    catch (e) { message.error(errMsg(e)) }
  }

  const isSystem = !!dept?.is_system

  return (
    <Drawer
      open={open} onClose={onClose} width={760} destroyOnClose
      title={dept ? `配置部门：${dept.name}` : '新建部门'}
      footer={<div style={{ textAlign: 'right' }}><Space>
        <Button onClick={onClose}>取消</Button>
        <Button type="primary" loading={saving} onClick={submit}>保存</Button>
      </Space></div>}
    >
      <Form form={form} layout="vertical" requiredMark="optional">
        <SectionTitle>基本信息</SectionTitle>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', columnGap: 16 }}>
          <Form.Item name="name" label="部门名称" rules={[{ required: true, message: '请填写部门名称' }]}><Input maxLength={80} /></Form.Item>
          <Form.Item name="code" label="部门编码" rules={[{ required: true, message: '请填写编码' }, { pattern: /^[A-Za-z0-9_-]+$/, message: '字母、数字、下划线或短横线' }]}
            tooltip="用于对接与审计，保存时转为大写"><Input maxLength={30} disabled={isSystem} /></Form.Item>
        </div>
        <Form.Item name="description" label="职责说明"><Input.TextArea rows={2} maxLength={300} /></Form.Item>
        <Space size={32}>
          <Form.Item name="sort" label="排序"><InputNumber min={0} max={9999} /></Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked"><Switch disabled={isSystem} /></Form.Item>
        </Space>

        <SectionTitle extra={<span style={{ color: '#64748b', fontWeight: 400 }}>已开通 {mods.length} 个</span>}>功能模块</SectionTitle>
        {isSystem ? (
          <Alert type="info" showIcon message="系统管理部门放平台管理员与委领导账号：管理员做系统管理，委领导没有系统管理权限；两者都只读查看审理数据，看不到其他部门的数据。" style={{ marginBottom: 12 }} />
        ) : (
          <div style={{ color: '#64748b', fontSize: 12, marginBottom: 8 }}>
            工作台对所有部门开放；系统管理仅平台管理员可用。开通哪个工具，都只能处理和查看本部门的数据。
          </div>
        )}
        <Form.Item name="modules" noStyle>
          <Checkbox.Group style={{ width: '100%' }}>
            <div style={{ display: 'grid', gap: 10, width: '100%' }}>
              {groups.map((g) => {
                const keys = g.items.map((i) => i.key)
                const n = keys.filter((k) => mods.includes(k)).length
                return (
                  <div key={g.group} style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: '8px 12px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', marginBottom: 6 }}>
                      <b style={{ color: '#334155' }}>{g.group}</b>
                      <span style={{ color: '#94a3b8', fontSize: 12, marginLeft: 8 }}>{n}/{keys.length}</span>
                      <span style={{ flex: 1 }} />
                      <Button size="small" type="link" onClick={() => setGroup(g.items, n < keys.length)}>{n < keys.length ? '全选' : '清空'}</Button>
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 18px' }}>
                      {g.items.map((m) => (
                        <Checkbox key={m.key} value={m.key}>
                          {m.label}
                        </Checkbox>
                      ))}
                    </div>
                  </div>
                )
              })}
            </div>
          </Checkbox.Group>
        </Form.Item>

        <SectionTitle><LockOutlined /> 数据隔离</SectionTitle>
        <div style={{ background: '#f0fdf4', border: '1px solid #bbf7d0', borderRadius: 8, padding: '10px 12px', fontSize: 12.5, color: '#166534' }}>
          {ISOLATION_NOTE}
        </div>
      </Form>

      {dept && (
        <>
          <SectionTitle><ApiOutlined /> MCP 服务令牌</SectionTitle>
          <div style={{ color: '#64748b', fontSize: 12, marginBottom: 8 }}>
            为本部门单独部署 Nexent 租户时，在该租户注册业务平台 MCP（ctas-tools）填写此令牌，智能体经 MCP 只能查到本部门的数据。
            共用一个 Nexent 租户时无需配置：平台在每轮对话里附带本部门的数据凭证。令牌只显示一次，重新生成即作废旧令牌。
          </div>
          <Space>
            <Tag color={dept.mcp_token ? 'green' : 'default'}>{dept.mcp_token ? '已配置' : '未配置'}</Tag>
            <Popconfirm title={dept.mcp_token ? '重新生成将使旧令牌立即失效，确定？' : '生成部门 MCP 令牌？'} onConfirm={issueToken}>
              <Button size="small" icon={<KeyOutlined />}>{dept.mcp_token ? '重新生成' : '生成令牌'}</Button>
            </Popconfirm>
            {dept.mcp_token && <Popconfirm title="撤销后使用该令牌的 MCP 连接立即失效，确定？" onConfirm={revokeToken}>
              <Button size="small" danger>撤销</Button>
            </Popconfirm>}
          </Space>
          {token && (
            <Alert style={{ marginTop: 10 }} type="warning" showIcon icon={<LockOutlined />}
              message="请立即复制保存，关闭后无法再次查看"
              description={<Typography.Paragraph copyable={{ text: token }} style={{ marginBottom: 0, fontFamily: 'monospace', wordBreak: 'break-all' }}>{token}</Typography.Paragraph>} />
          )}

          <SectionTitle extra={<Button size="small" type="link" icon={<TeamOutlined />} onClick={() => { onClose(); nav(`/users?dept=${dept.id}`) }}>管理账号</Button>}>
            部门账号（{members.length}）
          </SectionTitle>
          {members.length ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {members.map((u) => (
                <Tag key={u.id} color={u.is_active ? 'blue' : 'default'} style={{ padding: '2px 8px' }}>
                  {u.real_name || u.username}<span style={{ opacity: 0.7 }}> · {ROLE_NAMES[u.role] || u.role}{u.is_active ? '' : ' · 停用'}</span>
                </Tag>
              ))}
            </div>
          ) : <span style={{ color: '#94a3b8' }}>暂无账号，可在「用户管理」中新建或调整账号所属部门。</span>}
        </>
      )}
    </Drawer>
  )
}

function SectionTitle({ children, extra }: { children: React.ReactNode; extra?: React.ReactNode }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', margin: '18px 0 10px', paddingBottom: 6, borderBottom: '1px solid #f1f5f9' }}>
      <span style={{ fontWeight: 600, color: '#0f172a', fontSize: 14 }}>{children}</span>
      <span style={{ flex: 1 }} />
      {extra}
    </div>
  )
}

