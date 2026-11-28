import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Popconfirm, Space, Table, Tag, Tooltip, message } from 'antd'
import { ApartmentOutlined, ReloadOutlined } from '@ant-design/icons'
import { api, errMsg } from '../../api/client'
import { invalidateNexentCache } from '../../api/nexent'

interface Row {
  dept_id: number; code: string; name: string; is_system: boolean; email: string; tenant: string
  configured: boolean; authorized: boolean; agent_count: number; error: string; updated_at: string
}

/** 部门租户：每个部门一个 Nexent 租户（同一份智能体定义装进各租户），Nexent 里的会话、附件、调用记录按部门分开。
 *  开通由部署脚本完成（sh scripts/deploy.sh --dept-tenants），这里只看状态、切换模式。 */
export default function DeptTenantsCard() {
  const [mode, setMode] = useState('shared')
  const [rows, setRows] = useState<Row[]>([])
  const [loading, setLoading] = useState(false)

  const load = useCallback(async (refresh = false) => {
    setLoading(true)
    try {
      const { data } = await api.get('/nexent/tenants', { params: { refresh } })
      setMode(data.tenant_mode); setRows(data.items)
    } catch (e) { message.error(errMsg(e)) } finally { setLoading(false) }
  }, [])
  useEffect(() => { load() }, [load])

  const depts = rows.filter((r) => !r.is_system)
  const ready = depts.filter((r) => r.authorized).length
  const switchMode = async (m: string) => {
    try {
      await api.put('/nexent/settings', { tenant_mode: m })
      invalidateNexentCache()
      message.success(m === 'per_dept' ? '已切换为每个部门一个 Nexent 租户' : '已切换为全平台共用一个 Nexent 租户')
      load(true)
    } catch (e) { message.error(errMsg(e)) }
  }

  return (
    <div className="cx-card" style={{ padding: 16, marginTop: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', marginBottom: 10 }}>
        <div className="cx-section-title" style={{ margin: 0 }}><ApartmentOutlined /> 部门租户</div>
        <Tag color={mode === 'per_dept' ? 'green' : 'default'} style={{ marginLeft: 10 }}>
          {mode === 'per_dept' ? '每个部门一个租户' : '全平台共用一个租户'}
        </Tag>
        <span style={{ flex: 1 }} />
        <Space>
          <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={() => load(true)}>检测</Button>
          {mode === 'per_dept' ? (
            <Popconfirm title="改回共用一个租户后，各部门的新会话都记在平台租户里，确定？" onConfirm={() => switchMode('shared')}>
              <Button size="small">改回共用</Button>
            </Popconfirm>
          ) : (
            <Popconfirm title={ready < depts.length ? `只有 ${ready}/${depts.length} 个部门已开通租户，未开通的部门切换后智能体不可用，确定？` : '切换为每个部门一个 Nexent 租户？'}
              onConfirm={() => switchMode('per_dept')}>
              <Button size="small" type="primary" disabled={!ready}>启用部门租户</Button>
            </Popconfirm>
          )}
        </Space>
      </div>
      <Alert type="info" showIcon style={{ marginBottom: 10 }} message={
        mode === 'per_dept'
          ? '各部门的智能体调用、会话、附件都在本部门的 Nexent 租户里，部门之间在 Nexent 中也互不可见；平台管理员与系统任务用平台租户。智能体由同一份脚本装进各租户，定义只有一份。'
          : '目前全平台共用一个 Nexent 租户：部门隔离由平台保证（会话归属、数据凭证、附件签名），但 Nexent 里的会话记在同一个账号下。'
      } description={<span style={{ fontSize: 12 }}>开通 / 更新部门租户：在部署机运行 <code>sh scripts/deploy.sh --dept-tenants</code>（为每个部门建服务账号与租户、复制模型配置，并各装一套场景智能体、法规知识库与部门级 MCP）。</span>} />
      <Table rowKey="dept_id" size="small" pagination={false} loading={loading} dataSource={rows}
        columns={[
          { title: '部门', dataIndex: 'name', render: (n: string, r: Row) => <Space size={4}>{n}{r.is_system && <Tag>平台租户</Tag>}</Space> },
          { title: 'Nexent 账号', dataIndex: 'email', render: (e: string) => e || <span style={{ color: '#94a3b8' }}>未开通</span> },
          {
            title: '状态', width: 220, render: (_: any, r: Row) => r.authorized
              ? <Tag color="green">已接入 · 智能体 {r.agent_count} 个</Tag>
              : <Tooltip title={r.error}><Tag color={r.configured ? 'red' : 'default'}>{r.configured ? '连接异常' : '未开通'}</Tag></Tooltip>,
          },
          { title: '更新时间', dataIndex: 'updated_at', width: 150 },
        ]} />
    </div>
  )
}
