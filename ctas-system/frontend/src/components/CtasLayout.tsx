import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, Dropdown, Tooltip, message } from 'antd'
import {
  SafetyCertificateOutlined, LogoutOutlined, MenuFoldOutlined, MenuUnfoldOutlined, UserOutlined, DownOutlined,
  LockOutlined, UndoOutlined,
} from '@ant-design/icons'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth, ROLE_NAMES, canUseModule } from '../auth'
import { SystemIntroButton } from './SystemIntroModal'
import { useNexentStatus } from '../api/nexent'
import { BIZ_GROUP, BIZ_MODULES, NAV, moduleOf, onPath, type NavGroup, type NavItem } from '../nav'
import SideNav, { resetNavPrefs } from './SideNav'
import './CtasLayout.css'

/** 导航按 11 个业务板块分组（见 nav.tsx），条目按所属部门开通的功能模块显示；系统管理仅平台管理员。 */
const COLLAPSE_KEY = 'ctas.nav.collapsed'
const WIDTH_KEY = 'ctas.nav.width'
const LAST_GROUP_KEY = 'ctas.nav.lastGroup'
const W_MIN = 200
const W_MAX = 380
const W_DEFAULT = 232

function NexentPill() {
  const nav = useNavigate()
  const { status, loading } = useNexentStatus()
  const state = loading && !status ? 'pending' : status?.authorized ? 'ok' : status?.configured ? 'err' : 'off'
  const text = state === 'ok' ? `Nexent 已连接 · ${status?.agent_count} 个智能体`
    : state === 'pending' ? 'Nexent 检测中' : state === 'err' ? 'Nexent 连接异常' : 'Nexent 未配置'
  return (
    <Tooltip title={status?.error || (state === 'ok' ? '点击进入清风智鉴' : '')}>
      <button className={`cx-pill cx-pill-${state}`} onClick={() => nav('/home')}>
        <span className="cx-pill-dot" />{text}
      </button>
    </Tooltip>
  )
}

function readNum(k: string, d: number) {
  try { const v = Number(localStorage.getItem(k)); return v >= W_MIN && v <= W_MAX ? v : d } catch { return d }
}

export default function CtasLayout() {
  const { user, logout } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try { return localStorage.getItem(COLLAPSE_KEY) === '1' } catch { return false }
  })
  useEffect(() => { try { localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0') } catch { /* ignore */ } }, [collapsed])
  const [width, setWidth] = useState(() => readNum(WIDTH_KEY, W_DEFAULT))
  const [resizing, setResizing] = useState(false)
  const [navVer, setNavVer] = useState(0)
  const lastGroup = useRef<string>(sessionStorage.getItem(LAST_GROUP_KEY) || '')

  // 菜单：平台管理员（及委领导）每个业务模块一个一级菜单；业务人员把本部门开通的功能合成「本部门业务」，不显示「我的工作台」
  const groups = useMemo(() => {
    const ok = (i: NavItem) => (i.section ? i.section.some((e) => canUseModule(user, e.mod)) : canUseModule(user, moduleOf(i.path)))
    const staff = user?.role === 'staff'
    const biz = BIZ_MODULES.map((g) => ({ ...g, items: g.items.filter(ok) })).filter((g) => g.items.length)
    const bizGroups: NavGroup[] = !staff ? biz
      : biz.length ? [{ ...BIZ_GROUP, items: biz.flatMap((g) => g.items.map((i) => ({ ...i, key: `biz:${i.path}` }))) }] : []
    const admin = user?.role === 'admin'
    const maintainer = admin || (staff && !!user?.dept_id)        // 能维护知识库资料：平台管理员（公共库）、有部门的业务人员（本部门）
    const rest = NAV.map((g) => ({
      ...g,
      items: g.items.filter((i) => ok(i) && !(staff && i.path === '/workbench') && !(i.maint && !maintainer))
        // 平台管理员看各部门资料库的概况（只有份数与同步状态）
        .map((i) => (admin && i.path === '/dept-kb' ? { ...i, label: '各部门资料库', desc: '各部门私有库的份数与同步状态' } : i)),
    })).filter((g) => g.items.length)
    const home = rest.filter((g) => g.key === 'home')
    return [...home, ...bizGroups, ...rest.filter((g) => g.key !== 'home')]
  }, [user])

  // 当前页面：按「路径 + view 参数」取最长匹配；同一页面出现在多个板块时优先最近点过的板块
  const current = useMemo(() => {
    const view = new URLSearchParams(loc.search).get('view')
    const here = loc.pathname + (view ? `?view=${view}` : '')
    let best: { g: NavGroup; i: NavItem; score: number } | null = null
    for (const g of groups) {
      for (const i of g.items) {
        const p = i.path
        const hit = p.includes('?') ? here === p
          : onPath(loc.pathname, p) || !!i.section?.some((e) => onPath(loc.pathname, e.path))
        if (!hit) continue
        const score = p.length * 10 + (g.key === lastGroup.current ? 1 : 0)
        if (!best || score > best.score) best = { g, i, score }
      }
    }
    return best
  }, [groups, loc.pathname, loc.search])

  // 一个菜单项对应多个页面（本部门业务、知识库）：页面顶部的切换条，只列本部门开通的
  const secEntries = useMemo(() => (current?.i.section || []).filter((e) => canUseModule(user, e.mod)), [current, user])
  const secCur = useMemo(() => secEntries.map((e) => e.path).filter((p) => onPath(loc.pathname, p))
    .sort((a, b) => b.length - a.length)[0] || '', [secEntries, loc.pathname])

  const go = useCallback((i: NavItem, g: NavGroup) => {
    lastGroup.current = g.key
    try { sessionStorage.setItem(LAST_GROUP_KEY, g.key) } catch { /* ignore */ }
    nav(i.section?.find((e) => canUseModule(user, e.mod))?.path || i.path)
  }, [nav, user])

  // 拖拽调整侧边栏宽度（双击把手恢复默认）
  const startResize = (e: React.MouseEvent) => {
    if (collapsed) return
    e.preventDefault()
    const x0 = e.clientX
    const w0 = width
    setResizing(true)
    const move = (ev: MouseEvent) => setWidth(Math.max(W_MIN, Math.min(W_MAX, w0 + ev.clientX - x0)))
    const up = () => {
      setResizing(false)
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }
  useEffect(() => { if (!resizing) try { localStorage.setItem(WIDTH_KEY, String(width)) } catch { /* ignore */ } }, [resizing, width])

  const storeKey = `ctas.nav.${user?.username || 'anon'}`
  const resetNav = () => {
    resetNavPrefs(storeKey)
    setWidth(W_DEFAULT)
    setNavVer((v) => v + 1)
    message.success('导航已恢复默认顺序和宽度')
  }

  const userMenu = {
    items: [
      {
        key: 'me', disabled: true,
        label: (
          <div style={{ padding: '2px 0' }}>
            <div style={{ fontWeight: 600, color: '#0f172a' }}>{user?.real_name || user?.username}</div>
            <div style={{ fontSize: 12, color: '#64748b' }}>{ROLE_NAMES[user?.role || ''] || user?.role} · {user?.username}</div>
            {user?.dept_name && (
              <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
                {user.dept_name} · {user.data_scope_label || '本部门'}
              </div>
            )}
          </div>
        ),
      },
      { type: 'divider' as const },
      { key: 'reset', icon: <UndoOutlined />, label: '恢复默认导航', onClick: resetNav },
      { key: 'logout', icon: <LogoutOutlined />, label: '退出登录', onClick: () => { logout(); nav('/login') } },
    ],
  }

  const sideStyle = collapsed ? undefined : { width, flexBasis: width }

  return (
    <div className={`cx-shell${collapsed ? ' collapsed' : ''}${resizing ? ' resizing' : ''}`}>
      <div className="demo-watermark cx-watermark">
        {Array.from({ length: 48 }).map((_, i) => <span key={i}>演示环境 · 模拟数据 · 非涉密</span>)}
      </div>

      <aside className="cx-side" style={sideStyle}>
        <div className="cx-brand" onClick={() => nav('/workbench')}>
          <div className="cx-brand-logo"><SafetyCertificateOutlined /></div>
          {!collapsed && (
            <div className="cx-brand-text">
              <div className="cx-brand-title">纪检监察业务辅助平台</div>
              <div className="cx-brand-sub">部门租户 · 数据隔离</div>
            </div>
          )}
        </div>
        <div className="cx-side-scroll">
          <SideNav key={navVer} groups={groups} activeKey={current?.i.key || ''} collapsed={collapsed}
            storeKey={storeKey} onNavigate={go} />
        </div>
        <div className="cx-side-foot">
          <Button type="text" className="cx-collapse-btn" icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed(!collapsed)}>{collapsed ? null : '收起导航'}</Button>
        </div>
        {!collapsed && (
          <Tooltip title="拖动调整宽度，双击恢复默认" placement="right" mouseEnterDelay={0.6}>
            <div className={`cx-resizer${resizing ? ' dragging' : ''}`} onMouseDown={startResize} onDoubleClick={() => setWidth(W_DEFAULT)} />
          </Tooltip>
        )}
      </aside>

      <div className="cx-main">
        <header className="cx-top">
          <div className="cx-crumb">
            {current ? (
              <>
                <span className="cx-crumb-group">{current.g.label}</span>
                <span className="cx-crumb-sep">/</span>
                <span className="cx-crumb-page">{current.i.label}</span>
              </>
            ) : <span className="cx-crumb-page">纪检监察业务辅助平台</span>}
          </div>
          <div className="cx-top-actions">
            {user?.dept_name && (
              <Tooltip title={user.trial_readonly ? '只读查看案件审理室的审理数据；看不到其他部门的数据' : '部门之间数据完全隔离：只看得到本部门上传的数据及其过程、结果'}>
                <span className="cx-dept-pill"><LockOutlined /> {user.dept_name}</span>
              </Tooltip>
            )}
            <NexentPill />
            <SystemIntroButton iconOnly />
            <Dropdown menu={userMenu} trigger={['click']} placement="bottomRight">
              <button className="cx-user">
                <span className="cx-user-avatar"><UserOutlined /></span>
                <span className="cx-user-name">{user?.real_name || user?.username}</span>
                <DownOutlined style={{ fontSize: 10, color: '#94a3b8' }} />
              </button>
            </Dropdown>
          </div>
        </header>
        <main className="cx-content">
          {/* 同一板块内切换子页面（如信访的抽取 / 比对 / 质检）不重建页面，输入的材料保留 */}
          {secEntries.length > 1 && !current?.i.noBar && (
            <div className="cx-secbar">
              {secEntries.map((e) => (
                <button key={e.path} className={`cx-sec${e.path === secCur ? ' on' : ''}`} onClick={() => nav(e.path)}>{e.label}</button>
              ))}
            </div>
          )}
          <div className="route-view cx-route" key={moduleOf(loc.pathname)}>
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
