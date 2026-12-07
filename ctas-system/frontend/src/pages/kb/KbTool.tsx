import { Navigate, useLocation } from 'react-router-dom'
import { KbShell } from './shell'
import { Dash, Govern, Import, Settings, Work } from './pages'

/** 知识库管理工具（/kb/*）：总览、知识库工作台、导入整理、数据治理、设置；旧地址 /kb/workbench、/kb/governance 仍可用 */
export default function KbTool() {
  const loc = useLocation()
  const sub = loc.pathname.replace(/^\/kb\/?/, '').replace(/\/+$/, '').split('/')[0]
  if (sub === 'workbench') return <Navigate to={`/kb/work${loc.search}`} replace />
  if (sub === 'governance') return <Navigate to="/kb/govern" replace />
  return (
    <KbShell>
      {sub === '' && <Dash />}
      {sub === 'work' && <Work />}
      {sub === 'import' && <Import />}
      {sub === 'govern' && <Govern />}
      {sub === 'settings' && <Settings />}
      {!['', 'work', 'import', 'govern', 'settings'].includes(sub) && <Navigate to="/kb" replace />}
    </KbShell>
  )
}
