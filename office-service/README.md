# 办公专区 / 办案技能（office-service）

给 ctas 平台提供 Word / Excel / PPT 生成、PDF 预览，以及办案技能包的智能体安装。

## 组成

| 文件 | 作用 |
| --- | --- |
| `app.py` | 服务主体：docx/xlsx/pptx 生成、PDF 转图预览、文件 token、MCP（`/mcp/sse`） |
| `Dockerfile` | python:3.11 + LibreOffice + Noto CJK + poppler |
| `compose.yaml` | 部署定义（接入 `ctas_default` 与 `nexent_network`，数据卷 `office-data`） |
| `start.sh` | 生成密钥与 7 个部门令牌并启动（首次） |
| `patch_ctas.py` | 给 ctas 打「办公专区」补丁：后端路由 + 前端页面 + 导航 |
| `add_filters.py` | 给智能体中心加分类筛选按钮 |
| `office_agents.py` | 在各租户安装 office_word / office_sheet / office_slides |
| `casekit_agents.py` | 在各租户安装 casekit_bank / casekit_wechat / casekit_cdr |
| `make_bundles.sh` | 把办案技能包打成本平台可下载的 zip |

## 部署步骤

1. 构建并启动服务（需要能访问 debian 源；离线环境需自备镜像）：
   ```sh
   cd office-service && docker build -t office-service:1.0 .
   sh start.sh            # 首次：生成 .env 与 tokens.json
   docker compose up -d
   ```
2. 给 ctas 打补丁并重建镜像：
   ```sh
   python3 patch_ctas.py && python3 add_filters.py
   cd ../ctas-system && sh scripts/build_frontend.sh && docker compose build && docker compose up -d
   ```
3. 安装智能体（在 nexent-config 容器内执行，见各脚本头部说明）：
   ```sh
   sh install_office_agents.sh   # 另见 ctas-system/docker/nexent/register_ctas_mcp.py
   ```

## 约定

- 文件下载走 `GET /api/office/download/{短id}`，预览 `GET /api/office/preview/{短id}/{page}`，均为登录 + 部门校验。
- 生成物按部门隔离（MCP 令牌内含部门），链接 7 天有效。
- 办公智能体统一 `office_` 前缀，办案技能统一 `casekit_` 前缀，智能体中心据此分类。
