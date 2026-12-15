# 纪检监察业务辅助平台 · Docker 部署说明

平台以容器方式与已部署的 Nexent 同机运行，单应用、单库：

| 容器 | 作用 | 端口 / 网络 |
|---|---|---|
| `ctas` | 业务平台（FastAPI + 前端），全部业务模块 | 宿主 `127.0.0.1:8090`；`default` + `nexent_network` + `nexent_local_ocr` |
| `ctas-db` | PostgreSQL 15，业务数据库 | 仅容器网络 |
| `ctas-mcp` | 业务平台 MCP 服务 `ctas_tools`：把案件 / 信访 / 审理查询与量纪、证据链、程序合规、法规条文、类案检索开放给 Nexent 智能体（只读，令牌鉴权） | 仅容器网络（`http://ctas-mcp:8097/sse`） |

与 Nexent 的关系（**平台不做模型路由，大模型能力全部复用 Nexent**）：

- **场景智能体**：平台内所有生成 / 抽取 / 审查类调用按场景交给 Nexent 智能体（要素抽取、文书起草、文书审查、法规问答、会议纪要、研判分析，以及材料识别、录音转写、文书、数据分析四个页面助手）。用哪个模型、挂哪些知识库和工具，在 Nexent 里给智能体配置；开发环境用线上 API，部署到内网后只需在 Nexent 里把智能体的模型换成本地模型，平台无需改动。
- **知识库**：平台法规库是主本（结构化到条），单向同步为 Nexent 知识库「纪检监察业务平台法规库」，场景智能体检索同一份语料。进入知识库的是 123 部：现行有效 114 部，加带标注的业务指引 5 部（证据指引，不作定性量纪依据）、待核对 2 部（衔接文件，引用前核对原件）、参考资料 2 部（实务整理，不得作为依据）。不完整的 1997 年《刑法》（历史文本）不进。现行有效的 114 部中，19 部是平台精校文本，95 部来自客户法规包（中央纪委国家监委网站党纪法规库全文，2026-12-04 逐部核对为现行有效、建议用途「问答库 + 清风智鉴」；拆到条，意见、决定类按段；平台已有的 16 部保留平台文本不重复导入，核对结果见 `客户问题处理20261204/法规有效性核对表.xlsx`）。法规全文（123 部成品文件、法规夹具与语料）不放在公开仓库里，单独保存在「法规数据包」中（见第二节）；已有的法规库升级时自动补齐缺的法规（各补一次），已有条文和管理员调整过的状态不动。管理员可在「法规库」调整每部的状态；精确条文由 MCP 工具 `get_regulation_article` 从主本取。
  知识库分两层：**公共库**就是上面这份法规库（平台管理员维护，各部门只读，业务指引、参考资料也在这里带标注维护）；**本部门资料库**是各部门在平台「知识与智能 → 本部门资料库」上传的工作资料（制度、指引、典型案例、会议纪要等），只对本部门可见。部门租户模式下，本部门资料只同步进本部门自己的 Nexent 租户「本部门资料库」，场景智能体同时检索公共库和本部门资料库，别的部门的租户里没有这份资料（见第四节）。
- **业务工具**：`ctas-mcp` 注册为 Nexent 的 MCP 服务，「纪检研判助手」等智能体可直接查案件、跑量纪说理与证据链校验。
- **识别服务**：OCR、扫描版 PDF、谈话录音复用 Nexent 的 MinerU / Umi-OCR / Paraformer / Qwen3-ASR（只部署 MinerU 也可以：没有 Umi-OCR 时图片自动用 MinerU），默认跟随 Nexent 租户「文件解析」配置。

## 一、前置条件

1. Nexent 已用 Docker 部署并在运行（`docker network ls` 能看到 `nexent_network`、`nexent_local_ocr`）。
2. 前端已构建并复制到 `backend/web/`（仓库里已是最新产物；改了前端代码才需要重新构建）：

```powershell
cd ctas-system\frontend
npm run build
Remove-Item -Recurse -Force ..\backend\web; Copy-Item -Recurse dist ..\backend\web
```

   宿主机没有 Node.js 时用容器构建（依赖装在独立卷 `ctas-fe-node-modules`，不动宿主机 `node_modules`，产物自动同步到 `backend/web`）：`sh scripts/build_frontend.sh`

3. 在 `ctas-system/` 下由 `.env.docker.example` 复制出 `.env`，至少设置 `CTAS_SECRET_KEY`、`CTAS_DB_PASSWORD`、`CTAS_MCP_TOKEN`（均为随机长字符串）。

## 二、构建与启动

法规全文不在公开仓库里。在本机构建镜像前，先把「法规数据包」（`法规数据包_YYYYMMDD.zip`）解压到 Nexent-Test 根目录，`ctas-system/backend/app/fixtures/regulations*.json`、`ctas-system/backend/data/corpus/`、`ctas-system/knowledge_base/` 和 `review/` 下的法规原件会回到原位置（都已被 `.gitignore` 排除，不会被提交）；缺了它 `deploy.sh` 会提示后退出。用已有镜像（`--no-build`）时不需要。运行 `restore.py` 部署或更新 Nexent 前也要先解压（案件审理用的 9 部法规原件在里面）。

```powershell
cd ctas-system
docker compose up -d --build
```

- 访问 `http://127.0.0.1:8090`（避开 Higress 控制台与内网方案中 vLLM 模型服务占用的 8001–8005；可用 `.env` 的 `CTAS_PORT` 修改）。允许内网其他机器访问时，在 `.env` 中设 `CTAS_BIND=0.0.0.0`。
- 首次启动自动建表并加载演示数据（20 部法规 / 1535 条、演示案件与审理事项、历史报告语料），之后幂等不重复加载。
- 国内或内网构建可加镜像源：`.env` 中设 `CTAS_PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`。
- 开发调试需要直连数据库时：`docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d`（PostgreSQL 映射到 `127.0.0.1:15432`）。

常用命令：

```powershell
docker compose logs -f ctas          # 查看日志
docker compose restart ctas          # 重启
docker compose down                  # 停止（数据卷保留）
sh scripts/run_checks.sh             # 全模块功能检查 + 审理引擎自检（一次性克隆库上运行，见第六节）
```

## 三、接入 Nexent（管理员，首次部署做一次）

以下 `<邮箱>` 为 Nexent 中放置业务智能体的租户管理员账号。脚本均在 `nexent-config` 容器内运行，调用 Nexent 自身的服务函数，幂等可重复执行。Windows Git Bash 下在命令前加 `MSYS_NO_PATHCONV=1`。

1. **API Key**：Nexent「个人信息 → 生成 API 密钥」生成后，在平台「系统管理 → Nexent 接入」粘贴 → 测试连接 → 保存。全系统共用一个 Key，平台按用户登记会话归属。
2. **法规库同步到 Nexent 知识库**（平台法规库有更新时重跑，增量：只处理有变化的法规，下架的自动删除）：

```sh
sh docker/nexent/sync_regulations_kb.sh --all
```

   平台租户（`.env` 的 `CTAS_NEXENT_EMAIL`，即部署时给的 Nexent 账号）按 Nexent 标准流水线入库，向量只在这里算一次；部门租户模式下再把入库结果直接复制到每个已开通的部门租户（同一向量模型不重算向量；某个租户的向量模型不同时，自动改为按标准流水线给它单独入库）。部门租户里复制来的条文只在该租户删改，不会动平台租户的原件。只同步一个租户：`sh docker/nexent/sync_regulations_kb.sh <邮箱>`。

   **入库进度与速度**：入库时逐部显示进度（第几部、用时、累计条数、预计还需多久）。同时入库的法规数自动调节：从 1 部起步，满载 2 分钟测一次入库速度，比上一档快 15% 以上才加 1 部，否则退回并保持；连续 3 分钟没有新条文入库（向量模型在超时重试）或有法规入库失败时减半，失败的法规排到最后重试一次。上限默认 6 部，内存紧张时调小（`CTAS_KB_BATCH=2`）；连续 10 分钟（`CTAS_KB_WAIT` 秒）没有任何进展才停止等待，没入库完的下次同步补齐。向量模型跑在 CPU 上会很慢：提示「同时入库数已是 1 部」后仍没有进展，在 Nexent 把向量模型的「单次请求切片量」调小（如 1）后重跑。

   **定时同步（推荐）**：部署机加一条 crontab。法规库有改动、或平台管理员在页面上点了「同步到全部租户」时，5 分钟内自动执行；都已同步时几秒内结束，上一轮没跑完自动跳过：

```sh
*/5 * * * * cd /opt/ctas-system && sh docker/nexent/sync_regulations_kb.sh --all --if-needed >> /var/log/ctas_kb.log 2>&1
```

   脚本结束时把各租户的同步记录回写到平台，并按租户各输出一行摘要（复制 / 上传 / 未变 / 移除）；有租户失败时退出码为 4，失败的租户保留上次记录、标出原因，下一轮自动重试。「法规库」页和「管理控制台」顶部的「Nexent 知识库联动」据此显示平台租户与各部门租户的情况：已同步 / 有更新待同步 / 未同步 / 已下架待移除 / 同步失败，以及最近同步时间；平台新增或修改法规后立即显示为「待同步」。平台管理员可点「同步到全部租户」：平台进程无权直接写 Nexent 知识库，这里只登记请求，由定时同步执行，执行完自动清除；超过 15 分钟没执行时页面提示部署机多半没配定时同步，请运维手动执行上面的命令。智能体按条号取条文（MCP `get_regulation_article`）直接读平台主本，不受同步延迟影响。

3. **注册业务平台 MCP 服务**（令牌与 `.env` 中 `CTAS_MCP_TOKEN` 一致；平台新增工具后重跑即可刷新工具清单）：

```sh
docker cp docker/nexent/register_ctas_mcp.py nexent-config:/tmp/
docker exec -w /opt/backend -e PYTHONPATH=/opt/backend -e CTAS_MCP_TOKEN=<令牌> \
  nexent-config python /tmp/register_ctas_mcp.py --email <邮箱>
```

4. **安装 / 更新场景智能体**（共 11 个：要素抽取、文书起草、党纪法规问答、纪检研判、文书助手、数据分析、办案技能包、材料识别、录音转写，以及服务清风智鉴首页技能的办公助手 ctas_office、宣教写作助手 ctas_edu_writer；绑定上一步的知识库与 MCP 工具并发布）：

```sh
docker cp docker/nexent/install_scene_agents.py nexent-config:/tmp/
docker exec -w /opt/backend -e PYTHONPATH=/opt/backend nexent-config \
  python /tmp/install_scene_agents.py --email <邮箱>
```

   安装后在平台「Nexent 接入 → 场景智能体」逐个点「实测」确认。模型取租户默认 LLM，可在 Nexent 中按智能体单独改。

   只改了智能体清单或提示词（如版本升级新增了智能体）时，不必重跑整个部署，一条命令更新平台租户和全部已开通的部门租户（几十秒）：`sh docker/nexent/update_scene_agents.sh`（加 `--reset` 恢复默认模型与提示词）。装完可运行 `sh scripts/agents_check.sh`，逐个租户核对 11 个智能体都在、都能回答，并各走一次法规库检索 + 取条文。

5. **识别服务「跟随 Nexent」**（可选，未配置时按手动配置运行）：Nexent 的识别配置接口只接受网页登录，平台通过一个只读数据库账号读取。由 Nexent 数据库管理员执行一次：

```powershell
Get-Content docker/nexent-readonly-role.sql -Raw | docker exec -i nexent-postgresql psql -U root -d nexent -v pw=<强密码>
```

   再在 `.env` 中加入 `NEXENT_DB_DSN=postgresql://ctas_reader:<强密码>@nexent-postgresql:5432/nexent`，执行 `docker compose up -d`。该账号只能读 `nexent.document_parser_settings`，并通过函数按 API Key 查所属租户。

## 四、部门与数据隔离

平台是工具平台（工具 + 智慧审理），部门为第一 / 第二 / 第三监督检查室、审查调查室、案件审理室，另有放平台管理员与委领导账号的系统管理部门。平台管理员在「系统管理 → 部门与权限」维护部门与功能模块。

- **数据隔离**：每个部门只看得到本部门上传的数据，以及由它产生的过程与结果数据（识别 / 转写 / 抽取结果、碰撞命中、文书草稿与版本、送审材料、导入批次、智能体会话、操作轨迹）。没有跨部门数据范围，也没有移交授权。隔离在 ORM 层统一施加（`app/tenancy.py`），覆盖列表、详情、统计、批量更新 / 删除。
- **平台共享内容**：法规库、平台文书模板、平台校验规则与白名单、平台报告语料由平台管理员维护，各部门只读；部门新建的同类内容只对本部门可见。
- **智慧审理**（原「审理辅助」）：统计面板、审理台账、送审材料、申诉复查、数据管理只归案件审理室办理；其他业务部门没有这些模块，接口返回 403。委领导与平台管理员可只读查看案件审理室的审理事项、送审材料、申诉与审理文书（看不到该室的其他文书），不能办理、修改或导入，也不开放 AI 协审（审理内容只在案件审理室自己的 Nexent 租户里使用）。
- **平台管理员**：做平台管理；除审理数据只读外，看不到各部门的数据内容（只看数据量与审计链）。
- **委领导**：建在系统管理部门、角色选「委领导（审理数据只读）」，没有系统管理权限。领导也可以直接用平台管理员账号，但那样会同时拥有账号、部门、接入配置的管理权限，且操作记录分不清是谁，建议单独建委领导账号。
- **账号**：角色为平台管理员、委领导（都只能在系统管理部门）与业务人员（只能在业务部门）。演示账号 jc1 / jc2 / jc3 / scdc / shenli 各属一个部门，口令见 `backend/app/seed.py`，正式使用前须修改或停用；平台管理员能查看审理数据，admin 的默认口令必须改。升级不会新增默认口令账号：库里没有 shenli 的，由管理员在「用户管理」为案件审理室建账号。
- **升级**：从旧版（信访室 / 审查调查室 / 案件审理室）升级时，首次启动自动执行一次：信访室、案件审理室撤销，账号与数据并入审查调查室，清除移交授权，岗位并为业务人员。
- **审理收归案件审理室**（首次启动自动执行一次，标记 `platform_meta.trial_office`）：建案件审理室；其他业务部门关闭审理模块；已有审理事项、送审材料、申诉、审理文书、关联案件与流程轨迹移交案件审理室，`origin_dept_id` 记原部门，另写一条审计记录；两个部门申诉编号相同的，后者加原部门编码后缀。移交失败会整体回滚并在日志提示（`trial_office_error`），不影响启动，下次启动重试。

### 智能体与 Nexent 租户

所有 AI 调用都经平台后端转发。智能体经 MCP（ctas-tools）回查平台数据时只能查到发起部门的数据：平台在每轮对话里附带部门数据凭证，部门租户模式下各租户的 MCP 还使用部门级令牌。平台管理员的凭证绑定系统管理部门：能用平台共享内容（文书模板等），看不到各部门数据。

| 模式 | Nexent 侧 | 开通 |
|---|---|---|
| 共用一个租户（默认） | 全平台一个账号；部门隔离由平台保证，Nexent 里的会话记在同一账号下 | `sh scripts/deploy.sh` |
| 每个部门一个租户 | 每个部门一个服务账号与租户；同一份智能体定义装进各租户，会话、附件、调用记录按部门分开；平台管理员与系统任务用平台租户 | `sh scripts/deploy.sh --dept-tenants` |

`--dept-tenants` 记入 `.env`（`CTAS_NEXENT_TENANT_MODE=per_dept`），以后重跑部署会自动更新各部门租户：建账号与租户（`docker/nexent/dept_tenant.py`，从平台账号所在租户复制对话 / 向量 / 视觉模型配置）、写入 Key、关闭记忆、复制公共法规库（平台租户入库一次，复制到各部门租户，不重复计算向量）、注册部门级 MCP、安装场景智能体。服务账号邮箱为 `ctas-<部门编码>@<CTAS_DEPT_EMAIL_DOMAIN>`（默认 `ctas.local`，只作账号名）；口令随机生成、不输出，不需要有人登录 Nexent 界面。新增部门后重跑部署即可为其开通（部门编码须为英文字母，内网服务器加 `--no-build`）。改回共用：`sh scripts/deploy.sh --shared-tenant`。状态见「系统管理 → Nexent 接入 → 部门租户」。

部门租户模式下，某部门的租户未开通时该部门的智能体功能不可用，不会回落到平台租户；切换前创建的会话仍可查看，但不能续聊。

### 本部门资料库（部门私有知识库）

- 平台是主本：各部门在「本部门资料库」上传 Word / PDF / 文本，正文在平台本机抽取，原件放 `data/dept_kb/<部门 id>/`；按部门隔离，平台管理员也看不到内容（管理员页面只显示各部门的份数与同步情况）。新模块首次启动时给已有业务部门一次性开通（`platform_meta.dept_kb_module`），之后由管理员在「部门与权限」调整。
- 同步进 Nexent：只在本部门 Nexent 租户已开通时同步，资料只进本部门租户的「本部门资料库」，每段带「本部门资料，不是法规依据」的标注。部署脚本开通部门租户时会建好这个库并绑定给场景智能体（与公共法规库一起检索）。之后的增删改由同步脚本增量处理（只重传有变化的、删掉的自动移除）：

```sh
sh docker/nexent/sync_dept_kb.sh            # 只同步有变化的部门，没有变化几秒内结束
sh docker/nexent/sync_dept_kb.sh --all      # 全部已开通租户的部门
```

- 建议在部署机加定时任务（入库必须走 Nexent 自身流水线，平台进程无权直接写 Nexent 知识库，所以不是上传即生效；上一轮没跑完会自动跳过）：

```sh
*/5 * * * * cd /opt/ctas-system && sh docker/nexent/sync_dept_kb.sh >> /var/log/ctas_dept_kb.log 2>&1
```

- 共享租户模式下不同步：共享租户里的智能体所有部门都在用，私有资料放进去就不再私有。页面会提示「资料只在平台内可查」。

## 五、开发环境 → 内网部署

| 项 | 开发环境（当前） | 内网部署 |
|---|---|---|
| 场景智能体的模型 | Nexent 中的线上 API 模型 | 在 Nexent 里把场景智能体的模型改为本地模型（如 910B4 上的 vLLM），平台不改；重跑部署会保留所选模型和在 Nexent 里改过的提示词，并同步到各部门租户（`--reset-agents` 才恢复默认） |
| 知识库向量模型 | Nexent 租户 Embedding 配置 | 知识库的向量模型在创建时固定，增量同步会因内容未变全部跳过。换模型后：① 在 Nexent 切换租户 Embedding；② 同步到一个**新**知识库 `sync_regulations_kb.sh <邮箱> 纪检监察业务平台法规库v2`；③ `install_scene_agents.py --kb 纪检监察业务平台法规库v2` 改绑场景智能体；④ 确认无误后在 Nexent 删除旧库。部门租户里的「本部门资料库」同理：在 Nexent 删除各部门旧的「本部门资料库」后运行 `sh docker/nexent/sync_dept_kb.sh --all`，会用新向量模型重建并重新绑定 |
| 识别服务 | 跟随 Nexent | 跟随 Nexent（Nexent 切到本地 OCR / ASR 即生效） |
| 镜像 | 本机构建 | 联网机器 `docker save ctas-system:2.0 postgres:15-alpine -o ctas.tar`，内网 `docker load -i ctas.tar` 后 `sh scripts/deploy.sh --no-build`（或 `docker compose up -d`，不加 `--build`） |

## 六、数据与备份

| 内容 | 位置 |
|---|---|
| 业务数据库 | Docker 卷 `ctas_ctas-pgdata`（PostgreSQL） |
| 上传原件、录音（旧版档案附件也在这里，档案数字化已下线、数据保留），Nexent 接入 / 识别服务设置 | Docker 卷 `ctas_ctas-data`（容器内 `/app/data`） |
| 法规语料、演示夹具 | 镜像内 `/app/data/corpus`、`/app/app/fixtures`（法规部分来自法规数据包，不在公开仓库里） |

备份：

```powershell
docker exec ctas-db pg_dump -U ctas -Fc -f /tmp/ctas-db.dump ctas
docker cp ctas-db:/tmp/ctas-db.dump .
docker run --rm -v ctas_ctas-data:/data -v ${PWD}:/backup alpine tar czf /backup/ctas-data.tgz -C /data .
```

也可在「系统管理 → 管理控制台 → 数据库管理」做在线备份：备份文件在 `ctas_ctas-data` 卷的 `backups/db/` 下（上面的 `tar` 会一并带走），页面给出恢复到新库 `ctas_restore` 的命令，核对无误后再切换。备份含各部门数据，不提供网页下载。

恢复数据库（先在容器内转储，避免 PowerShell 重定向损坏二进制文件）：

```powershell
docker cp ctas-db.dump ctas-db:/tmp/ctas-db.dump
docker exec ctas-db pg_restore -U ctas -d ctas --clean --if-exists /tmp/ctas-db.dump
```

## 七、功能检查

`sh scripts/run_checks.sh` 会：在 `ctas-db` 内把业务库克隆为一次性的 `ctas_check` → 拷入 `testdata/`（客户提供的各模块仿真样本）→ 运行 `platform_check.py`（全模块，真实调用 OCR / ASR / Nexent 场景智能体）、`ctas_selfcheck.py`（审理引擎 107 项）与 `tenancy_check.py`（部门隔离）、`stability_check.py`（并发闸门、断线续跑、报错说明）→ 删除克隆库。结果写入 `scripts/platform_check.json`。前三个脚本都拒绝在业务库 `ctas` 上直接运行。

`sh scripts/scenario_check.sh`（部门租户模式下）是场景测试：克隆库 + 临时容器里由信访室、案件监督管理室、巡察工作办公室、党风政风监督室各自上传仿真资料（`testdata/10_本部门资料`，Word / GBK 文本 / PDF），同步进各自的 Nexent「本部门资料库」，再按 `testdata/11_场景问题/场景问题.json` 的 18 个问题走法规问答和智能体对话（含对话附件、跨部门隔离）并判分；结束时按业务库重新同步这几个部门，仿真资料随之移除。会调用 Nexent 智能体（约 4 分钟），结果写入 `scripts/scenario_check.json`。

## 八、并发与现场诊断

多个部门共用一套模型服务时，平台限制同时运行的智能体数量，超出的排队（页面显示前面还有几个请求），避免把推理服务的显存挤爆。在 `.env` 调整后 `docker compose up -d` 生效，当前运行 / 排队数见「系统管理 → Nexent 接入」：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CTAS_AGENT_MAX_CONCURRENT` | 32 | 全平台同时运行数，0 = 不限；不要大于模型服务的 `--max-num-seqs` |
| `CTAS_AGENT_MAX_PER_DEPT` | 12 | 单个部门同时运行数，避免一个部门占满名额 |
| `CTAS_AGENT_QUEUE_TIMEOUT` | 180 | 排队最长等待（秒） |
| `CTAS_MINERU_MAX_INFLIGHT` | 8 | 平台同时提交给 MinerU 的任务数，其余等待；MinerU 一般一次只处理一两个 |
| `CTAS_SLOW_MS` | 3000 | 接口耗时超过此值（毫秒）记为慢请求，见「系统管理 → 管理控制台 → 数据库管理 → 性能面板」（只存内存，重启清空） |

出现 `network error`、识别失败、卡顿时，在服务器上运行只读诊断（不改配置、不重启容器，输出已脱敏）：

```sh
sh ctas-system/scripts/diagnose.sh 24 > diagnose.txt 2>&1
```

## 九、注意

- 涉密材料只能发往内网部署、使用本地模型的 Nexent 与识别服务；开发环境的线上 API 只用于仿真数据。
- `ctas-mcp` 不映射宿主端口，仅 Nexent 容器网络可达；令牌泄露时在 `.env` 中更换 `CTAS_MCP_TOKEN`，`docker compose up -d` 后重跑第三节第 3 步。
- MCP 工具只读、只返回摘要级数据（不含原件与附件），每次调用写入平台审计日志（操作人 `nexent-mcp`）。


## 十、在已有 Nexent 的环境上部署 / 升级（git pull 之后）

**一条命令（推荐）**：部署机上，在 Nexent-Test 根目录执行：

```sh
git pull --ff-only
sh ctas-system/scripts/deploy.sh <Nexent 账号邮箱>     # 首次；邮箱记入 .env，以后升级可省略
```

脚本可重复执行，已完成的步骤自动跳过，下面第 1–6、8 步中能自动化的部分都由它完成：
- 检查 Docker、Nexent 容器与网络；
- 首次生成 `.env`（随机密钥，`CTAS_BIND=0.0.0.0`）；
- 升级前把业务库备份到 `backups/`（保留最近 10 份）；
- 构建并启动；
- 接入 Nexent：
  - 把该账号已有的 API Key 写入平台，没有才新建；Key 不显示，也不会作废该账号的其他 Key；
  - 关闭该账号的智能体记忆；
  - 建识别服务只读账号；
  - 同步法规知识库，注册 MCP，安装场景智能体；
  - 部门租户模式下，为每个部门同步「本部门资料库」并绑定给该部门的场景智能体。

接入在 `nexent-config` 容器内按邮箱调用 Nexent 自身的服务函数，不需要账号密码。该账号须已在 Nexent 配好对话模型和向量模型。

- Nexent 覆盖文件有更新时加 `--nexent`，先运行 `restore.py start`；
- 加 `--check` 跑全模块功能检查；
- 加 `--keep-memory` 保留智能体记忆；
- 内网服务器下载不了 Python 依赖时加 `--no-build`：不构建镜像，直接用本机已有的 `ctas-system` 镜像。适合开通新部门、同步模型配置等不改代码的重跑；更新代码须先按第五节导入新镜像。

脚本完成后只剩人工操作：admin 登录改密码、调整部门与账号（第 7 步）、在「Nexent 接入 → 场景智能体」逐个实测。

以下为手动步骤，用于脚本失败时排查或单独执行某一步。按顺序检查，已做过的步骤跳过即可（脚本均幂等）。

**0. 取得代码**：业务平台随 Nexent 部署仓库 [Nexent-Test](https://gitcode.com/sanyou19972026/Nexent-Test) 的 `ctas-system/` 子目录发布。

- 开发机：在本仓库提交后运行 `sh scripts/publish_to_nexent_test.sh`，把已提交的代码同步到本机 Nexent-Test 克隆的 `ctas-system/` 并提交（不带本仓库的提交历史与作者信息），检查后在 Nexent-Test 中 `git push`。
- 部署机：在 Nexent-Test 根目录 `git pull --ff-only`，以下命令都在 `Nexent-Test/ctas-system` 下执行。`.env` 不入库，`git pull` 不会覆盖它。Nexent 本身照 Nexent-Test 的 README 用 `restore.py start` 更新，两者互不影响（业务平台的 Compose 项目名固定为 `ctas`）。

**1. 前置确认**

| 检查 | 命令 | 不满足时 |
|---|---|---|
| Nexent 为 2.8.5（`docker/nexent/*.py` 调用的是 2.8.5 的内部模块） | `docker inspect nexent-config -f '{{.Config.Image}}'` | 其他版本先在测试机跑通第三节脚本 |
| 网络 `nexent_network` 存在 | `docker network ls` | Nexent 未启动或不是 Docker 部署 |
| 网络 `nexent_local_ocr` 存在 | 同上 | 这是本地 Umi-OCR / Qwen3-ASR 用的网络，原版 Nexent 没有；没有时先 `docker network create nexent_local_ocr`，否则 compose 启动报错 |
| 构建镜像能访问 PyPI | — | `.env` 设 `CTAS_PIP_INDEX_URL` 为内网源，或在联网机器 `docker save` 后拷入（第五节）；本机已有镜像且不改代码时，部署加 `--no-build` |

前端产物 `backend/web/` 已随代码提交，部署机不需要 Node.js。

**2. `.env`**

- 该环境**从未部署过平台**：`cp .env.docker.example .env`，设置 `CTAS_SECRET_KEY`、`CTAS_DB_PASSWORD`、`CTAS_MCP_TOKEN`（各自随机长字符串）；需要内网其他机器访问时设 `CTAS_BIND=0.0.0.0`。
- **已部署过（升级）**：保留原 `.env`，不要重新生成 `CTAS_DB_PASSWORD`（数据库卷里已用旧密码初始化）和 `CTAS_SECRET_KEY`（换了所有人需重新登录）。

**3. 备份（升级时）**：见第六节 `pg_dump`。

**4. 构建并启动**：`docker compose up -d --build`，然后 `docker logs ctas | grep -E "tenancy|demo-data"` 查看启动迁移：
- 新库：建立 10 个部门（系统管理部门 + 九个业务部门：第一 / 二 / 三监督检查室、审查调查室、案件审理室、信访室、案件监督管理室、党风政风监督室、巡察工作办公室）与演示账号、法规库（夹具）、示范案件（归案件审理室）；各部门开通哪些功能模块由平台管理员在「部门与权限」中调整；
- 升级：自动补列、编号与词条改为部门内唯一；已有平台缺哪个默认部门就补建哪个（同名部门沿用、不重复建），新补的四个业务部门（信访室、案件监督管理室、党风政风监督室、巡察工作办公室）同时补建演示账号（只执行一次，管理员之后删掉的账号不会再建）；部门租户模式下重跑 `deploy.sh` 即为新部门开通 Nexent 租户；从旧版升级时撤销信访室 / 案件审理室并入审查调查室、清除移交授权（只执行一次）；审理数据收归案件审理室（只执行一次）。法规库不会被夹具覆盖；缺的法规只补入 / 改标一次（见第二节）。

新库的演示账号为默认密码（见登录页），用于正式环境前在「用户管理」逐个重置或停用。

**5. 接入 Nexent（该环境首次部署时做；按第三节）**：`<邮箱>` 用该环境 Nexent 中放业务智能体的租户管理员账号。
1. 平台「系统管理 → Nexent 接入」填 API Key，测试并保存；
2. `sh docker/nexent/sync_regulations_kb.sh <邮箱>`（Nexent 租户须已配置 Embedding 模型）；部门租户模式下用 `--all`（平台租户取 `.env` 的 `CTAS_NEXENT_EMAIL`），并配上第三节的定时同步；
3. 注册 MCP：`register_ctas_mcp.py`，令牌用 `.env` 的 `CTAS_MCP_TOKEN`；
4. 安装场景智能体：`install_scene_agents.py`，装完在「Nexent 接入 → 场景智能体」逐个实测。

**6. 识别服务**：OCR / 扫描 PDF / 录音转写依赖 Umi-OCR、MinerU、Paraformer / Qwen3-ASR，这些是本地另行部署的服务，不在本仓库。
- 该环境的 Nexent 有「文件解析」设置页（库中有 `nexent.document_parser_settings` 表）时，可按第三节第 5 步配置「跟随 Nexent」；
- 否则在 `.env` 中按实际可用的服务设置 `CTAS_OCR_PROVIDER` / `CTAS_PDF_MODE` / `CTAS_ASR_PROVIDER` 与对应地址，或在「系统管理 → 识别服务」中配置并测试。服务不可用时相关功能会提示失败，其余模块不受影响。

**7. 部门与账号**：管理员登录 →「系统管理 → 部门与权限」按实际机构调整部门（名称、开通的模块），在「用户管理」建各部门账号（第四节）。需要 Nexent 侧也按部门分开存放时，用 `sh scripts/deploy.sh --dept-tenants` 为每个部门开通独立租户（第四节「智能体与 Nexent 租户」）。

**8. 验证**：`sh scripts/run_checks.sh`。`tenancy_check`（部门隔离）与 `ctas_selfcheck`（审理引擎）不依赖外部服务，应全部通过；`platform_check` 会真实调用 OCR / ASR / Nexent，未部署的识别服务对应项显示「部分可用 / 不可用」属预期。
