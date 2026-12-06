# 办公专区 / 办案技能（office-service）

给 ctas 平台提供 Word / Excel / PPT 生成、PDF 预览、办公智能体的安装，以及办案随身技能包（原 Excel 宏）的下载。

## 组成

| 文件 | 作用 |
| --- | --- |
| `app.py` | 服务主体：docx/xlsx/pptx 生成、PDF 转图预览、文件 token、MCP（`/mcp/sse`） |
| `Dockerfile` | python:3.11 + LibreOffice + Noto CJK + poppler |
| `compose.yaml` | 部署定义（接入 `ctas_default` 与 `nexent_network`，数据卷 `office-data`） |
| `start.sh` | 生成密钥与 7 个部门令牌并启动（首次） |
| `patch_ctas.py` | 给 ctas 打「办公专区」补丁：后端路由 + 前端页面 + 导航（平台已并入，通常不必再跑） |
| `add_filters.py` | 给智能体中心加分类筛选按钮（平台已并入，通常不必再跑） |
| `install_agents.sh` | 一条命令在全部租户安装 `office_*` 智能体（部门编号从平台库读取，令牌按编号 + 编码双重核对） |
| `office_agents.py` | 办公智能体定义：`office_word` / `office_sheet` / `office_slides` |
| `make_bundles.sh` | 把办案随身技能包（.xlsm）打成本平台可下载的 zip |

## 部署步骤

1. 构建并启动服务（需要能访问 debian 源；离线环境需自备镜像）：
   ```sh
   cd office-service && docker build -t office-service:1.0 .
   sh start.sh            # 首次：生成 .env 与 tokens.json
   docker compose up -d
   ```
2. 安装智能体：
   ```sh
   sh office-service/install_agents.sh
   ```
3. 办案技能包（可选，供平台内下载）：
   ```sh
   sh office-service/make_bundles.sh   # 输出到 /opt/case-kit/bundles，映射为容器 /kit
   ```

## 智能体

| 名称 | 显示名 | 工具 |
| --- | --- | --- |
| `office_word` | 办公 · Word 写作 | `mcp:office_make_docx` |
| `office_sheet` | 办公 · Excel 表格 | `mcp:office_make_xlsx` |
| `office_slides` | 办公 · PPT 制作 | `mcp:office_make_pptx` |

命名约定：`office_` 前缀归入智能体中心「办公」分类与「办公专区」页，`casekit_` 前缀归入「办案」分类。
办案方面原来的 `casekit_bank` / `casekit_wechat` / `casekit_cdr` 三个智能体已合并为平台的「办案技能包」（`casekit_skillpack`，平台内直接导入数据、一键转换），由 ctas-system 的 `deploy.sh` 安装，部署时会自动删除旧的三个；本服务只保留原宏工具包的下载。

## 约定

- 文件下载 `GET /api/office/download/{短id}`，预览 `GET /api/office/preview/{短id}/{page}`，均为登录 + 部门校验；请求不带部门（`X-Dept-Id`）一律拒绝。
- 生成物按部门隔离（MCP 令牌内含部门），链接 7 天有效；短 id 便于模型在回答里原样复述。
- 技能包下载 `GET /api/office/kit/{name}`（登录即可，非部门数据）。
