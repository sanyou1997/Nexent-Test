"""给 ctas 平台加「办公专区」：后端下载/预览路由 + 前端页面。可重复执行。"""
import sys

ROOT = "/opt/Nexent-Test/ctas-system"


def edit(path, old, new, must=True):
    p = f"{ROOT}/{path}"
    s = open(p, encoding="utf-8").read()
    if new in s and old not in s:
        print(f"  {path}: 已是目标状态")
        return
    if old not in s:
        if must:
            raise SystemExit(f"未找到片段：{path} / {old[:50]}")
        print(f"  {path}: 跳过（片段不存在）")
        return
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
    print(f"  {path}: 已修改")


ROUTER = '''"""办公专区：Word / Excel / PPT 产物的下载与预览（代理到 office-service）。

产物由 office-service 生成，链接自带部门与有效期；这里再做一次登录与部门校验，
避免把链接转发到别的部门。
"""
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import tenancy
from app.database import get_db
from app.deps import get_current_user
from app.models import User

router = APIRouter(prefix="/api/office", tags=["Office"])
BASE = os.getenv("OFFICE_SERVICE_URL", "http://office-service:8098").rstrip("/")


def _dept(db: Session):
    scope = tenancy.current_scope(db)
    return scope.dept_id if scope else None


def _fetch(path: str, dept):
    try:
        with httpx.Client(timeout=180) as c:
            return c.get(BASE + path, headers={"X-Dept-Id": str(dept or 0)})
    except Exception as e:  # 服务未启动 / 网络不通
        raise HTTPException(502, f"办公服务不可用（{type(e).__name__}）")


@router.get("/download/{token}")
def download(token: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    r = _fetch(f"/files/{token}", _dept(db))
    if r.status_code in (403, 404):
        raise HTTPException(r.status_code, "文件不存在或无权访问")
    if r.status_code >= 400:
        raise HTTPException(502, "办公服务返回错误")
    return Response(
        content=r.content,
        media_type=r.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": r.headers.get("content-disposition", 'attachment; filename="office.bin"')},
    )


@router.get("/preview/{token}/{page}")
def preview(token: str, page: int = 1, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    r = _fetch(f"/preview/{token}/{page}", _dept(db))
    if r.status_code in (403, 404):
        raise HTTPException(r.status_code, "预览不存在或无权访问")
    if r.status_code >= 400:
        raise HTTPException(502, "预览生成失败")
    return Response(content=r.content, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})
'''

OFFICE_ZONE = '''import AgentCenter from './AgentCenter'

/** 办公专区：只展示办公类智能体（office_ 前缀）。 */
export default function OfficeZone() {
  return (
    <AgentCenter
      only="office_"
      title="办公专区"
      subtitle="Word / Excel / PPT 写作、表格与演示制作。生成的文件可在对话里直接下载或预览。"
    />
  )
}
'''

print("== 1) 后端路由 ==")
open(f"{ROOT}/backend/app/routers/office.py", "w", encoding="utf-8").write(ROUTER)
print("  backend/app/routers/office.py: 已写入")

edit("backend/app/main.py",
     "nexent, recognition, workbench, trial_materials, trial_admin, departments)",
     "nexent, recognition, workbench, trial_materials, trial_admin, departments, office)")
edit("backend/app/main.py",
     "trial_materials.router, trial_admin.dashboard, trial_admin.router, departments.router):",
     "trial_materials.router, trial_admin.dashboard, trial_admin.router, departments.router, office.router):")

print("== 2) 模块目录 ==")
edit("backend/app/tenancy.py",
     '    {"key": "agents", "label": "智能体中心", "group": "知识与智能", "kind": "knowledge"},',
     '    {"key": "agents", "label": "智能体中心", "group": "知识与智能", "kind": "knowledge"},\n'
     '    {"key": "office", "label": "办公专区", "group": "知识与智能", "kind": "base"},')

print("== 3) 前端页面 ==")
open(f"{ROOT}/frontend/src/pages/OfficeZone.tsx", "w", encoding="utf-8").write(OFFICE_ZONE)
print("  frontend/src/pages/OfficeZone.tsx: 已写入")

edit("frontend/src/App.tsx",
     "import AgentCenter from './pages/AgentCenter'",
     "import AgentCenter from './pages/AgentCenter'\nimport OfficeZone from './pages/OfficeZone'")
edit("frontend/src/App.tsx",
     "  ['agents', <AgentCenter />],",
     "  ['agents', <AgentCenter />],\n  ['office', <OfficeZone />],")

print("== 4) 智能体中心支持按前缀过滤 ==")
edit("frontend/src/pages/AgentCenter.tsx",
     "export default function AgentCenter() {",
     "export default function AgentCenter({ only, title, subtitle }:\n"
     "  { only?: string; title?: string; subtitle?: string } = {}) {")
edit("frontend/src/pages/AgentCenter.tsx",
     "  const [kw, setKw] = useState('')",
     "  const [kw, setKw] = useState('')\n"
     "  const shown = useMemo(() => (only ? agents.filter((a) => a.name.startsWith(only)) : agents), [agents, only])")
edit("frontend/src/pages/AgentCenter.tsx",
     "    if (!agentName && agents.length) setAgentName(defaultAgent && agents.some((a) => a.name === defaultAgent) ? defaultAgent : agents[0].name)\n"
     "  }, [agents, defaultAgent, agentName])",
     "    if (!agentName && shown.length) setAgentName(defaultAgent && shown.some((a) => a.name === defaultAgent) ? defaultAgent : shown[0].name)\n"
     "  }, [shown, defaultAgent, agentName])")
edit("frontend/src/pages/AgentCenter.tsx",
     "    return k ? agents.filter((a) => (a.display_name + a.description + a.name).includes(k)) : agents\n"
     "  }, [agents, kw])",
     "    return k ? shown.filter((a) => (a.display_name + a.description + a.name).includes(k)) : shown\n"
     "  }, [shown, kw])")
edit("frontend/src/pages/AgentCenter.tsx",
     "const agentDesc = agents.find((a) => a.name === agentName)",
     "const agentDesc = shown.find((a) => a.name === agentName)")
edit("frontend/src/pages/AgentCenter.tsx",
     '<Tag className="cx-tag-soft">{agents.length}</Tag>',
     '<Tag className="cx-tag-soft">{shown.length}</Tag>')
edit("frontend/src/pages/AgentCenter.tsx",
     '<div className="cx-page-title"><RobotOutlined /> 智能体中心</div>',
     '<div className="cx-page-title"><RobotOutlined /> {title || \'智能体中心\'}</div>')
edit("frontend/src/pages/AgentCenter.tsx",
     "<div className=\"cx-page-sub\">调用 Nexent 平台已发布的智能体。会话经本系统代理，按人归属、全程留痕。</div>",
     "<div className=\"cx-page-sub\">{subtitle || '调用 Nexent 平台已发布的智能体。会话经本系统代理，按人归属、全程留痕。'}</div>")
edit("frontend/src/pages/AgentCenter.tsx",
     "<ChatPanel\n                agents={agents}",
     "<ChatPanel\n                agents={shown}")

print("== 5) 导航 ==")
edit("frontend/src/workflow.ts",
     """      {
        name: '智能体中心', route: '/agents', goal: '与 Nexent 智能体对话',
        steps: [
          { label: '选择智能体提问', by: 'human' },
          { label: '智能体作答', by: 'ai', note: '经数据凭证只取本部门数据' },
          { label: '存为文书草稿', by: 'human' },
        ],
      },""",
     """      {
        name: '智能体中心', route: '/agents', goal: '与 Nexent 智能体对话',
        steps: [
          { label: '选择智能体提问', by: 'human' },
          { label: '智能体作答', by: 'ai', note: '经数据凭证只取本部门数据' },
          { label: '存为文书草稿', by: 'human' },
        ],
      },
      {
        name: '办公专区', route: '/office', goal: 'Word / Excel / PPT 生成、下载与预览',
        steps: [
          { label: '选择办公智能体', by: 'human' },
          { label: '描述需求或粘贴数据', by: 'human' },
          { label: '生成文档并下载', by: 'ai', note: '产物按部门隔离，链接 7 天有效' },
        ],
      },""")

print("== 6) 语法自检 ==")
import ast
ast.parse(open(f"{ROOT}/backend/app/routers/office.py", encoding="utf-8").read())
ast.parse(open(f"{ROOT}/backend/app/main.py", encoding="utf-8").read())
ast.parse(open(f"{ROOT}/backend/app/tenancy.py", encoding="utf-8").read())
print("  Python 语法 OK")
print("完成")
