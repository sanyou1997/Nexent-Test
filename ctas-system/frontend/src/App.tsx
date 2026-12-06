import { Routes, Route, Navigate, useNavigate } from 'react-router-dom'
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

/** 工具化平台：审理辅助（原 CTAS）+ 工具 + 知识与智能 + 系统管理；导航按部门开通的模块显示（见 CtasLayout）。 */
const ROUTES: [string, React.ReactNode][] = [
  ['workbench', <Workbench />],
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
  ['agents', <AgentCenter />],
  ['office', <OfficeZone />],
  ['qa', <QA />],
  ['regulations', <Regulations />],
  ['dept-kb', <DeptKb />],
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
  ['assistant', '/agents'],
  ['education', '/agents'],
  ['petitions', '/workbench'],
  ['clue', '/workbench'],
  ['cases', '/workbench'],
  ['conduct', '/workbench'],
  ['inspections', '/workbench'],
  ['alerts', '/supervise'],
  ['integrity', '/workbench'],
  ['data-intake', '/workbench'],
  ['archives', '/ocr'],
]

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/" element={<Guard><CtasLayout /></Guard>}>
          <Route index element={<Navigate to="/workbench" replace />} />
          {ROUTES.map(([path, el]) => <Route key={path} path={path} element={<RequireModule mod={path}>{el}</RequireModule>} />)}
          {REDIRECTS.map(([from, to]) => <Route key={from} path={from} element={<Navigate to={to} replace />} />)}
          <Route path="*" element={<Navigate to="/workbench" replace />} />
        </Route>
      </Routes>
    </AuthProvider>
  )
}
