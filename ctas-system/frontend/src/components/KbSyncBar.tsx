import { useState } from 'react'
import { Button, Popover, Tag, Tooltip, Typography, message } from 'antd'
import { ApiOutlined, CheckCircleFilled, ClockCircleFilled, CloudSyncOutlined, CopyOutlined, DownOutlined, UpOutlined, ReloadOutlined, WarningFilled } from '@ant-design/icons'
import { api, errMsg } from '../api/client'

export interface KbSyncItem { regulation_id: number; title: string; file: string; articles: number; status: 'synced' | 'changed' | 'new' }
export interface KbSyncTenant {
  dept_id: number; code: string; name: string; synced_at: string; in_sync: boolean; synced: number
  pending: number; mode: '' | 'copy' | 'upload'; error: string; ever: boolean
}
export interface KbSync {
  configured: boolean; kb: string; synced_at: string; total: number; synced: number; changed: number; new: number
  removed: string[]; in_sync: boolean; items: KbSyncItem[]; sync_command: string; still_processing: string[]
  tenants?: KbSyncTenant[]; tenants_in_sync?: number; all_in_sync?: boolean
  request?: { at: string; by: string; stale: boolean } | null; cron?: string
}

export const KB_STATUS: Record<string, { label: string; color: string }> = {
  synced: { label: '已同步', color: 'green' },
  changed: { label: '有更新待同步', color: 'orange' },
  new: { label: '未同步', color: 'default' },
}

const MONO = { margin: '6px 0', padding: '6px 8px', background: '#f6f8fb', borderRadius: 6, fontFamily: 'Consolas, monospace', fontSize: 12, wordBreak: 'break-all' as const }

/** 法规库 ↔ Nexent 知识库 联动状态条：平台租户与各部门租户的同步情况、待同步清单、同步到全部租户。 */
export default function KbSyncBar({ data, isAdmin, onRefresh }: { data: KbSync | null; isAdmin: boolean; onRefresh: () => void }) {
  const [open, setOpen] = useState(false)
  const [openTenants, setOpenTenants] = useState(false)
  const [asking, setAsking] = useState(false)
  if (!data) return null
  const pending = data.items.filter((i) => i.status !== 'synced')
  const pendingCount = pending.length + data.removed.length
  const tenants = data.tenants || []
  const tenantsLag = tenants.filter((t) => !t.in_sync)
  const allOk = data.configured && data.in_sync && tenantsLag.length === 0
  const state = !data.configured ? 'none' : allOk ? 'ok' : 'pending'
  const req = data.request

  const copy = (text: string, what: string) => {
    navigator.clipboard?.writeText(text).then(() => message.success(`已复制${what}`))
  }
  const ask = () => {
    setAsking(true)
    api.post('/regulations/kb-sync/request')
      .then(() => { message.success('已请求同步到全部租户：部署机上的定时同步会在下一轮执行'); onRefresh() })
      .catch((e) => message.error(errMsg(e)))
      .finally(() => setAsking(false))
  }
  const howTo = (
    <div style={{ maxWidth: 420, fontSize: 12.5, lineHeight: 1.7 }}>
      平台法规库是主本，各 Nexent 租户里的知识库是它的检索副本。入库必须走 Nexent 自身流水线，由部署机执行：
      平台租户入库一次（算向量），再复制到每个部门租户（同一向量模型不重算），只处理有变化的法规，下架的自动删除。
      <div style={{ marginTop: 6, fontWeight: 600 }}>立即同步到全部租户</div>
      <div style={MONO}>{data.sync_command}</div>
      <Button size="small" icon={<CopyOutlined />} onClick={() => copy(data.sync_command, '同步命令')}>复制命令</Button>
      {data.cron && <>
        <div style={{ marginTop: 10, fontWeight: 600 }}>定时同步（推荐）</div>
        法规库有改动、或在这里点「同步到全部租户」后，5 分钟内自动执行：
        <div style={MONO}>{data.cron}</div>
        <Button size="small" icon={<CopyOutlined />} onClick={() => copy(data.cron!, '定时任务配置')}>复制定时任务</Button>
      </>}
    </div>
  )

  return (
    <div className="cx-card" style={{ padding: '12px 16px', marginBottom: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <span style={{ width: 32, height: 32, borderRadius: 8, background: '#eef3ff', color: '#1d4ed8',
          display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 16 }}><ApiOutlined /></span>
        <div style={{ minWidth: 240, flex: 1 }}>
          <div style={{ fontWeight: 600, color: '#0f172a' }}>
            Nexent 知识库联动 <Typography.Text type="secondary" style={{ fontWeight: 400, fontSize: 12.5 }}>「{data.kb}」</Typography.Text>
            {state === 'ok' && <Tag color="green" icon={<CheckCircleFilled />} bordered={false} style={{ marginLeft: 8 }}>
              {tenants.length ? '全部租户已同步' : '已同步'}</Tag>}
            {state === 'pending' && <Tag color="orange" icon={<ClockCircleFilled />} bordered={false} style={{ marginLeft: 8 }}>
              {pendingCount ? `${pendingCount} 项待同步` : `${tenantsLag.length} 个部门租户待同步`}</Tag>}
            {state === 'none' && <Tag bordered={false} style={{ marginLeft: 8 }}>尚未建立同步</Tag>}
            {req && <Tooltip title={req.stale
              ? '请求已超过 15 分钟仍未执行：部署机上多半没有配置定时同步，请运维执行同步命令（见「如何同步」）'
              : '部署机上的定时同步会在下一轮执行，完成后自动清除'}>
              <Tag color={req.stale ? 'red' : 'blue'} icon={req.stale ? <WarningFilled /> : <CloudSyncOutlined />} bordered={false}>
                {req.stale ? '同步请求未执行' : '已请求同步'} · {req.at}
              </Tag>
            </Tooltip>}
          </div>
          <div style={{ fontSize: 12.5, color: '#475569', marginTop: 2 }}>
            {data.configured
              ? <>平台租户 {data.synced_at} 同步 · 已同步 {data.synced}/{data.total} 部{data.still_processing.length ? ` · ${data.still_processing.length} 部仍在入库处理` : ''}
                {tenants.length > 0 && <> · 部门租户 {data.tenants_in_sync ?? 0}/{tenants.length} 已同步</>}</>
              : <>平台法规库尚未同步到 Nexent 知识库，智能体检索不到平台法规</>}
            <span style={{ color: '#64748b' }}> ｜ 智能体按条号取条文原文直接读取本库，无需等待同步</span>
          </div>
        </div>
        {pendingCount > 0 && (
          <Button size="small" type="link" onClick={() => setOpen(!open)} icon={open ? <UpOutlined /> : <DownOutlined />}>
            待同步清单
          </Button>
        )}
        {tenants.length > 0 && (
          <Button size="small" type="link" onClick={() => setOpenTenants(!openTenants)} icon={openTenants ? <UpOutlined /> : <DownOutlined />}>
            各部门租户
          </Button>
        )}
        {isAdmin && <Tooltip title="平台租户入库一次，再复制到每个部门租户；由部署机上的定时同步执行">
          <Button size="small" type="primary" ghost icon={<CloudSyncOutlined />} loading={asking} onClick={ask}
            disabled={!!req && !req.stale}>同步到全部租户</Button>
        </Tooltip>}
        {isAdmin && <Popover content={howTo} title="如何同步到 Nexent 知识库" trigger="click" placement="bottomRight">
          <Button size="small">如何同步</Button>
        </Popover>}
        <Button size="small" icon={<ReloadOutlined />} onClick={onRefresh}>刷新状态</Button>
      </div>
      {open && pendingCount > 0 && (
        <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid #eef1f5', display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {pending.map((i) => (
            <Tag key={i.file} color={KB_STATUS[i.status].color} bordered={false}>{KB_STATUS[i.status].label} · {i.title}</Tag>
          ))}
          {data.removed.map((f) => <Tag key={f} color="red" bordered={false}>已下架待从知识库移除 · {f.replace(/\.md$/, '')}</Tag>)}
        </div>
      )}
      {openTenants && tenants.length > 0 && (
        <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid #eef1f5', display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {tenants.map((t) => {
            const tip = t.error ? `上次同步失败：${t.error}` : t.ever
              ? `${t.synced_at} 同步（${t.mode === 'copy' ? '复制平台租户的入库结果' : '按标准流水线入库'}）· 已同步 ${t.synced}/${data.total} 部`
              : '尚未同步'
            return (
              <Tooltip key={t.dept_id} title={tip}>
                <Tag bordered={false} color={t.error ? 'red' : t.in_sync ? 'green' : t.ever ? 'orange' : 'default'}>
                  {t.name} · {t.error ? '同步失败' : t.in_sync ? '已同步' : t.ever ? `${t.pending} 项待同步` : '未同步'}
                </Tag>
              </Tooltip>
            )
          })}
        </div>
      )}
    </div>
  )
}
