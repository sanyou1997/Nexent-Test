import { Routes, Route, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { Button, Result } from 'antd'
import { AuthProvider, useAuth } from './auth'
import Login from './pages/Login'
import QA from './pages/QA'
import Trials from './pages/Trials'
import TrialDashboard from './pages/TrialDashboard'
import TrialData from './pages/TrialData'
import Documents from './pages/Documents'
import Regulations from './pages/Regulations'
import DeptKb from './pages/DeptKb'
import Audit from './pages/Audit'
import Users from './pages/Users'
import Transcripts from './pages/Transcripts'
import Bank from './pages/Bank'
import Verify from './pages/Verify'
import Ocr from './pages/Ocr'
import Supervise from './pages/Supervise'
import CaseKit from './pages/CaseKit'
import CtasMaterials from './pages/CtasMaterials'
import HistoricalReports from './pages/HistoricalReports'
import AgentCenter from './pages/AgentCenter'
import OfficeZone from './pages/OfficeZone'
import NexentSettings from './pages/NexentSettings'
import RecognitionSettings from './pages/RecognitionSettings'
import Workbench from './pages/Workbench'
import Departments from './pages/Departments'
import AdminConsole from './pages/AdminConsole'
import LlmResources from './pages/LlmResources'
import CtasLayout from './components/CtasLayout'
import Petition from './pages/boards/Petition'
import CaseMgmt from './pages/boards/CaseMgmt'
import Conduct from './pages/boards/Conduct'
import Inspection from './pages/boards/Inspection'
import KbTool from './pages/kb/KbTool'
import { KbShell } from './pages/kb/shell'
import Home from './pages/home/Home'
import { BIZ_SECTION } from './nav'
import { Alerts, CaseLedger, Clue, Integrity } from './pages/boards/CaseTools'

function Guard({ children }: { children: React.ReactNode }) {
  const { user } = useAuth()
  return user ? <>{children}</> : <Navigate to="/login" replace />
}

/** 页面级模块把关：部门未开通的模块（含直接输入地址）显示无权访问；接口侧另有 403 兜底。 */
function RequireModule({ mod, children }: { mod: string; children: React.ReactNode }) {
  const { user, can } = useAuth()
  const nav = useNavigate()
  if (can(mod)) return <>{children}</>
  return (
    <Result
      status="403"
      title="无权访问"
      subTitle={`${user?.dept_name || '本部门'}未开通该功能模块。如需使用，请联系平台管理员在「部门与权限」中开通。`}
      extra={<Button type="primary" onClick={() => nav('/workbench')}>返回工作台</Button>}
    />
  )
}

/** 登录后的默认页：业务人员进「清风智鉴」对话框（部门未开通智能体时进工作台）；平台管理员、委领导进工作台 */
function Landing() {
  const { user, can } = useAuth()
  return <Navigate to={user?.role === 'staff' && can('agents') ? '/home' : '/workbench'} replace />
}

/** 本部门业务：进入本部门开通的第一个业务工具（页面顶部可切换其余几个） */
function BizIndex() {
  const { can } = useAuth()
  const nav = useNavigate()
  const first = BIZ_SECTION.find((e) => can(e.mod))
  if (first) return <Navigate to={first.path} replace />
  return (
    <Result status="info" title="本部门暂无业务工具"
      subTitle="信访、案管、党风、巡察、监督审查等业务工具按部门开通。如需使用，请联系平台管理员在「部门与权限」中开通。"
      extra={<Button type="primary" onClick={() => nav('/home')}>返回清风智鉴</Button>} />
  )
}

/** 原智能体广场已收进首页对话框：旧地址 /agents 回首页，带会话参数的进对话模式 */
function AgentsIndex() {
  const loc = useLocation()
  return <Navigate to={loc.search ? `/agents/chat${loc.search}` : '/home'} replace />
}

/** 智能体对话（/agents/chat）；/agents 本身回首页 */
const AGENT_ROUTES = (
  <Routes>
    <Route index element={<AgentsIndex />} />
    <Route path="chat" element={<AgentCenter title="智能体对话" subtitle="与本部门已发布的智能体多轮对话；清风智鉴首页里的对话也都在这里，可以接着追问" />} />
    <Route path="*" element={<Navigate to="/agents" replace />} />
  </Routes>
)

/** 有子页面的板块（地址第二段 = 子页面，与侧边栏同步） */
const NESTED = new Set(['petition', 'case-mgmt', 'conduct', 'inspection', 'kb', 'agents'])

/** 十一个业务板块 + 系统管理；导航按部门开通的模块显示（见 nav.tsx / CtasLayout）。模块键 = 地址第一段。 */
const ROUTES: [string, React.ReactNode][] = [
  ['home', <Home />],
  ['workbench', <Workbench />],
  // 智慧办案 / 智慧监督
  ['clue', <Clue />],
  ['integrity', <Integrity />],
  ['case-ledger', <CaseLedger />],
  ['alerts', <Alerts />],
  // 智慧信访 / 案管 / 党风 / 巡察
  ['petition', <Petition />],
  ['case-mgmt', <CaseMgmt />],
  ['conduct', <Conduct />],
  ['inspection', <Inspection />],
  // 知识库（法规、理论文章、知识参考、本部门资料）
  ['kb', <KbTool />],
  // 审理辅助
  ['trial-dashboard', <TrialDashboard />],
  ['trials', <Trials />],
  ['ctas-materials', <CtasMaterials />],
  ['trial-data', <TrialData />],
  // 材料处理
  ['ocr', <Ocr />],
  ['transcripts', <Transcripts />],
  // 文书工具
  ['documents', <Documents />],
  ['verify', <Verify />],
  // 数据分析
  ['bank', <Bank />],
  ['supervise', <Supervise />],
  ['casekit', <CaseKit />],
  // 知识与智能
  ['agents', AGENT_ROUTES],
  ['office', <OfficeZone />],
  ['qa', <QA />],
  ['regulations', <KbShell embed><Regulations /></KbShell>],
  ['dept-kb', <KbShell embed><DeptKb /></KbShell>],
  ['historical-reports', <HistoricalReports />],
  // 系统管理
  ['admin-console', <AdminConsole />],
  ['llm-resources', <LlmResources />],
  ['departments', <Departments />],
  ['audit', <Audit />],
  ['users', <Users />],
  ['nexent-settings', <NexentSettings />],
  ['recognition-settings', <RecognitionSettings />],
]

/** 已下线的业务办理模块与旧地址：统一回到工作台 */
const REDIRECTS: [string, string][] = [
  ['dashboard', '/workbench'],
  ['ctas-dashboard', '/trial-dashboard'],
  ['screen', '/workbench'],
  ['assistant', '/home'],
  ['education', '/home'],
  ['petitions', '/petition'],
  ['cases', '/case-ledger'],
  ['inspections', '/inspection'],
  ['data-intake', '/workbench'],
  ['archives', '/ocr'],
]

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/" element={<Guard><CtasLayout /></Guard>}>
          <Route index element={<Landing />} />
          <Route path="biz" element={<BizIndex />} />
          {ROUTES.map(([path, el]) => <Route key={path} path={NESTED.has(path) ? `${path}/*` : path} element={<RequireModule mod={path}>{el}</RequireModule>} />)}
          {REDIRECTS.map(([from, to]) => <Route key={from} path={from} element={<Navigate to={to} replace />} />)}
          <Route path="*" element={<Navigate to="/workbench" replace />} />
        </Route>
      </Routes>
    </AuthProvider>
  )
}
