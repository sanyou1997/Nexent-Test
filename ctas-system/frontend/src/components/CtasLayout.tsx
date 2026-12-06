import { useEffect, useMemo, useState } from 'react'
import { Button, Dropdown, Menu, Tooltip } from 'antd'
import {
  DashboardOutlined, FileDoneOutlined, ApartmentOutlined, FileTextOutlined, RedoOutlined, BarChartOutlined,
  QuestionCircleOutlined, FileSearchOutlined, FileImageOutlined, AudioOutlined, BookOutlined,
  SafetyCertificateOutlined, AuditOutlined, TeamOutlined, ApiOutlined, RobotOutlined, LogoutOutlined,
  MenuFoldOutlined, MenuUnfoldOutlined, UserOutlined, DownOutlined, ScanOutlined,
  ExperimentOutlined, BankOutlined, HistoryOutlined, ClusterOutlined, LockOutlined, DatabaseOutlined,
  ControlOutlined, DeploymentUnitOutlined, FileWordOutlined, ToolOutlined, FolderOpenOutlined,
} from '@ant-design/icons'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth, ROLE_NAMES, canUseModule } from '../auth'
import { SystemIntroButton } from './SystemIntroModal'
import { useNexentStatus } from '../api/nexent'
import './CtasLayout.css'

/** 导航项按所属部门开通的功能模块显示（模块键 = 路由首段，见后端 tenancy.MODULES）；系统管理仅平台管理员。 */
interface NavItem { key: string; label: string; icon: React.ReactNode; badge?: string }
interface NavGroup { key: string; label: string; items: NavItem[] }

/** 平台导航：工作台 → 审理辅助（原 CTAS）→ 工具 → 知识与智能 → 系统管理。业务办理模块已下线。 */
const NAV: NavGroup[] = [
  {
    key: 'home', label: '工作台', items: [
      { key: '/workbench', label: '我的工作台', icon: <DashboardOutlined /> },
    ],
  },
  {
    key: 'ctas', label: '审理辅助（CTAS）', items: [
      { key: '/trial-dashboard', label: '审理统计面板', icon: <BarChartOutlined /> },
      { key: '/trials', label: '审理台账', icon: <FileDoneOutlined /> },
      { key: '/ctas-materials', label: '送审材料', icon: <ApartmentOutlined /> },
      { key: '/trials?view=appeal', label: '申诉复查', icon: <RedoOutlined /> },
      { key: '/trial-data', label: '审理数据管理', icon: <DatabaseOutlined /> },
    ],
  },
  {
    key: 'mat', label: '材料处理', items: [
      { key: '/ocr', label: '材料识别', icon: <FileImageOutlined /> },
      { key: '/transcripts', label: '录音转写', icon: <AudioOutlined /> },
    ],
  },
  {
    key: 'doc', label: '文书工具', items: [
      { key: '/documents', label: '文书起草', icon: <FileTextOutlined /> },
      { key: '/verify', label: '文书校验', icon: <FileSearchOutlined /> },
    ],
  },
  {
    key: 'ana', label: '数据分析', items: [
      { key: '/bank', label: '资金流水分析', icon: <BankOutlined /> },
      { key: '/supervise', label: '数据碰撞', icon: <ExperimentOutlined /> },
      { key: '/casekit', label: '办案技能包', icon: <ToolOutlined /> },
    ],
  },
  {
    key: 'kb', label: '知识与智能', items: [
      { key: '/agents', label: '智能体中心', icon: <RobotOutlined />, badge: 'Nexent' },
      { key: '/office', label: '办公专区', icon: <FileWordOutlined /> },
      { key: '/qa', label: '法规问答', icon: <QuestionCircleOutlined /> },
      { key: '/regulations', label: '法规库', icon: <BookOutlined /> },
      { key: '/dept-kb', label: '本部门资料库', icon: <FolderOpenOutlined /> },
      { key: '/historical-reports', label: '历史报告库', icon: <HistoryOutlined /> },
    ],
  },
  {
    key: 'sys', label: '系统管理', items: [
      { key: '/admin-console', label: '管理控制台', icon: <ControlOutlined /> },
      { key: '/llm-resources', label: '大模型资源', icon: <DeploymentUnitOutlined /> },
      { key: '/departments', label: '部门与权限', icon: <ClusterOutlined /> },
      { key: '/users', label: '用户管理', icon: <TeamOutlined /> },
      { key: '/audit', label: '审计日志', icon: <AuditOutlined /> },
      { key: '/nexent-settings', label: 'Nexent 接入', icon: <ApiOutlined /> },
      { key: '/recognition-settings', label: '识别服务', icon: <ScanOutlined /> },
    ],
  },
]

const COLLAPSE_KEY = 'ctas.nav.collapsed'

function NexentPill() {
  const nav = useNavigate()
  const { status, loading } = useNexentStatus()
  const state = loading && !status ? 'pending' : status?.authorized ? 'ok' : status?.configured ? 'err' : 'off'
  const text = state === 'ok' ? `Nexent 已连接 · ${status?.agent_count} 个智能体`
    : state === 'pending' ? 'Nexent 检测中' : state === 'err' ? 'Nexent 连接异常' : 'Nexent 未配置'
  return (
    <Tooltip title={status?.error || (state === 'ok' ? '点击进入智能体中心' : '')}>
      <button className={`cx-pill cx-pill-${state}`} onClick={() => nav('/agents')}>
        <span className="cx-pill-dot" />{text}
      </button>
    </Tooltip>
  )
}

export default function CtasLayout() {
  const { user, logout } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try { return localStorage.getItem(COLLAPSE_KEY) === '1' } catch { return false }
  })
  useEffect(() => { try { localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0') } catch { /* ignore */ } }, [collapsed])

  const groups = useMemo(() => NAV.map((g) => ({
    ...g, items: g.items.filter((i) => canUseModule(user, i.key.slice(1).split('?')[0])),
  })).filter((g) => g.items.length), [user])

  const current = useMemo(() => {
    // 带查询参数的入口（同一页面的不同视图）优先按「路径 + 参数」匹配
    const view = new URLSearchParams(loc.search).get('view')
    const full = view ? `${loc.pathname}?view=${view}` : ''
    for (const g of groups) for (const i of g.items) if (full && i.key === full) return { g, i }
    for (const g of groups) for (const i of g.items) if (loc.pathname === i.key || loc.pathname.startsWith(i.key + '/')) return { g, i }
    return null
  }, [groups, loc.pathname, loc.search])

  const menuItems = groups.map((g) => ({
    type: 'group' as const,
    key: g.key,
    label: collapsed ? null : g.label,
    children: g.items.map((i) => ({
      key: i.key,
      icon: i.icon,
      label: (
        <span className="cx-nav-label">
          {i.label}
          {i.badge && <span className="cx-nav-badge">{i.badge}</span>}
        </span>
      ),
    })),
  }))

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
      { key: 'logout', icon: <LogoutOutlined />, label: '退出登录', onClick: () => { logout(); nav('/login') } },
    ],
  }

  return (
    <div className={`cx-shell${collapsed ? ' collapsed' : ''}`}>
      <div className="demo-watermark cx-watermark">
        {Array.from({ length: 48 }).map((_, i) => <span key={i}>演示环境 · 模拟数据 · 非涉密</span>)}
      </div>

      <aside className="cx-side">
        <div className="cx-brand" onClick={() => nav('/workbench')}>
          <div className="cx-brand-logo"><SafetyCertificateOutlined /></div>
          {!collapsed && (
            <div className="cx-brand-text">
              <div className="cx-brand-title">纪检监察业务辅助平台</div>
              <div className="cx-brand-sub">工具平台 · 审理辅助</div>
            </div>
          )}
        </div>
        <div className="cx-side-scroll">
          <Menu
            mode="inline" theme="dark" className="cx-nav" inlineCollapsed={collapsed}
            selectedKeys={current ? [current.i.key] : []}
            items={menuItems}
            onClick={(e) => nav(e.key)}
          />
        </div>
        <div className="cx-side-foot">
          <Button type="text" className="cx-collapse-btn" icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed(!collapsed)}>{collapsed ? null : '收起导航'}</Button>
        </div>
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
          <div className="route-view cx-route" key={loc.pathname}>
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
