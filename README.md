# Nexent 本地部署与纪委案件审理辅助

在 Nexent v2.8.5 基础上提供按租户配置的本地文件解析、审理意见四段式输出、法规原件预览和引用标黄。项目以覆盖文件配合固定的上游版本发布。首次恢复需要 Git、Python 3.10+、Docker Compose v2，以及拉取 GitHub、Docker 镜像和构建依赖的网络。Windows 使用 Docker Desktop 的 Linux 容器和 Git for Windows，并预留 Nexent 服务端口。

## 新电脑首次安装

新电脑只需取得本仓库。审理智能体模板、9 份法规原文和法规 MCP 都在 Git 中。10.4 GB 的旧机本地服务包是可选备份，可以跳过。若要带走在界面里另行修改过的提示词或工具设置，额外复制最新导出的智能体 JSON。以下命令在 PowerShell 执行。首次使用先克隆项目。

```powershell
git clone https://gitcode.com/sanyou19972026/Nexent-Test.git
cd Nexent-Test
python -X utf8 restore.py prepare
```

准备命令将校验过版本的上游源码放在 `.local/nexent`，应用覆盖文件，校验九份法规原件及其索引。打开 `.local/nexent/deploy/env/.env`，按上游部署说明配置这台机器的基础设施凭据、访问地址及端口。先启动 Docker Desktop，再执行：

```powershell
python -X utf8 restore.py start
```

首次启动会部署基础服务，构建本项目的前端和后端镜像，再启动法规 MCP。工作台默认在 [本机 Nexent](http://127.0.0.1:3000)。本流程面向干净的测试机，默认 Compose 项目名为 `nexent`，服务使用固定容器名。如果这台机器已经运行另一个 Nexent 实例，先确认更新的是哪一套部署。

### 恢复账号内的配置

1. 在新系统注册并登录目标账号。在“模型配置”添加新环境可用的对话模型和向量模型，分别测试连通。对话模型供智能体调用，向量模型用于建立法规知识库。按需要在“文件解析”配置本机或内网的 OCR、ASR 服务。

2. 在“知识库配置”创建 **纪检审理本地法规库**，选择刚配置的向量模型。上传 `review/本地法规库/入库文档` 中全部 **9 个 TXT**，等待全部处理完成。文件名和原始字节用于核验，请保留原版。法规全文不在公开仓库里：这些 TXT 和 `review/本地法规库/articles.json`、`review/法规快照/articles.json` 单独保存在「法规数据包」中，先在仓库根目录解压（`unzip -o 法规数据包_YYYYMMDD.zip`），`restore.py` 缺少它们时会提示。

3. 在仓库根目录生成该账号的智能体导入文件。程序逐份验证目标账号可读取的原件，写入该系统的法规原件位置和检索索引，供站内定位、标黄使用。若知识库改了名字，在命令后追加 `--kb "新名称"`。

   ```powershell
   $account = Read-Host "新系统的账号邮箱"
   python -X utf8 restore.py agent --account $account
   ```

   如果带了最新的智能体导出 JSON，可将上一条 Python 命令替换为下面这条。两种方式都在目标系统的导入向导里选择对话模型，推理参数使用新环境的设置。

   ```powershell
   python -X utf8 restore.py agent --account $account --agent-export "D:/迁移/纪委案件审理辅助.json"
   ```

4. 在“MCP 仓库”添加 SSE 服务，名称填 **review_rules**，地址填 `http://review-rules:8096/sse`，刷新后应看见 `get_rule` 和 `review_report`。在“智能体配置”导入 `.local/agent.json`。在导入向导选择新电脑的对话模型，确认知识库和两项 MCP 工具均选中，在目标租户将分类标签设为 **纪检监察**，如使用 DeepSeek 并希望启用审理思考，在该智能体所选模型的参数中开启思考，再发布“纪委案件审理辅助”。首次导入使用原始智能体名称。用该账号在“记忆配置”的“基础设置”关闭“记忆能力”，并保持“自动 Dreaming”未开启，这两项按账号保存，关闭后审理不会带入此前对话的记忆。
5. 绑定已发布版本，让审理流程使用本账号的法规 MCP。目标机选用官方 DeepSeek Flash 时，可按下方“已安装电脑更新”应用同一组审理参数。

   ```powershell
   python -X utf8 restore.py bind --account $account
   ```

6. 先将 [购物卡案例](examples/购物卡案.txt) 的全文粘贴到智能体对话，检查审理意见及法规链接能否定位并标黄。需要审理 PDF 时，在“文件解析”验证目标服务并为该智能体启用 PDF 解析，再上传 [8 页工程结算样例](examples/02_工程变更结算与关联服务转款.pdf)，输入“请帮我审理下这份报告并出具意见”。默认显示总览、分项审理意见和办理建议。每个事项列出报告原文、审理判断和本项法规依据。检查流水去重为 6 笔、66,000 元，扣除 5,400 元退款后净流入 60,600 元。点击总览或分项审理意见下的报告摘录，核对是否打开原附件对应的 PDF 页；点击法规名称，核对法规版本、条号及标黄段落。需要逐笔来源时，随报告明确要求“逐笔核验明细”。

### 可选备份：复用旧电脑的本地推理服务

仅在需要复用旧电脑的 5 个 OCR、ASR 和向量服务镜像时，才单独复制 `Nexent-Local-Services-20261123-linux-amd64.zip`。仓库附有逐文件 SHA-256 清单和导入程序。在项目根目录执行以下命令，路径换成实际位置。

```powershell
python -X utf8 offline/import_bundle.py "D:/迁移/Nexent-Local-Services-20261123-linux-amd64.zip"
docker compose -p nexent-models -f restore/local-services.yaml up -d --pull never
```

导入程序校验全部文件，将权重和镜像归档写入 `.local/offline/20261123/`，并向 Docker 导入缺少的镜像。同标签已存在其他镜像时会提示冲突。已有同一套服务运行的电脑只需核验压缩包，可在第一条命令末尾加 `--verify-only`。

第二条命令适用于可将 NVIDIA GPU 分配给 Linux 容器的 x86-64 电脑，启动 MinerU、BGE-M3 和 Paraformer（含 FSMN-VAD、CT-Punc），宿主机端口分别为 18001、11435、18095。仅运行 CPU 语音服务时，在命令末尾加 `paraformer`。包内也有 Qwen3-ASR 和 Umi-OCR 镜像，按下方各自说明启用 Compose 服务即可跳过单独的镜像导入步骤。DeepSeek 和视觉模型沿用客户可访问的推理接口，需在新租户填写地址和凭据。Nexent 基础镜像及首次构建依赖按上方安装步骤获取。

旧环境示例中的 MinerU、Paraformer ASR 使用宿主机端口 18001、18095。目标电脑需部署相应服务，或在“文件解析”中选用可访问的内网提供方。使用其他地址时，在目标部署中同步配置相应服务允许访问的来源。项目提供 Qwen ASR 适配和服务源码，另附 [Qwen ASR 部署说明](offline/Qwen3-ASR本地部署.md) 和 [Umi-OCR 部署说明](offline/Umi-OCR本地部署.md)。使用本次配套 ZIP 可一次转移这些本地服务的镜像与权重，校验文件在 `offline/`。

生成意见时，正文按普通对话的步骤展示正在读取的材料范围、比对批次和已完成的核验数量。法规 MCP 查询可以展开查看实参及结果。输入框上方的“案件审理进度”会显示当前核验阶段；打开原会话可查看最近一次审理的阶段状态。审理时，对话输入框应显示“纪检审理本地法规库”。如果“分项审理意见”提示未读取到法规原件，可在当前对话的“知识库”中选择该库或跟随智能体默认，再重新审理。报告摘录来自上传的附件，可以独立预览。

## 已安装电脑更新

在本项目根目录运行：

```powershell
git pull --ff-only
python -X utf8 restore.py start
```

该命令重新应用覆盖文件并更新本项目服务。已生成的 `.env`、租户映射和法规文件地址保存在该电脑的 `.local/`，数据库与索引保存在相应的本机持久化存储。日常更新同一账号无需重复导入智能体。若九份法规文件发生变化，应在知识库更新对应原件、完成索引并重新运行 `agent`。若智能体、模型或知识库被重建，应重新核对目标绑定并发布。

使用官方 DeepSeek Flash 的审理智能体，可用创建该智能体的账号运行下面的命令。脚本按本机模型 ID 写入审理草稿，开启思考，设置输入上限 65,536、单次输出上限 32,768、上下文窗口 98,304 tokens。出现 `Review draft ready` 后，到“智能体配置”核对草稿并点击“发布”，再新建对话测试。出现 `already published` 表示这组参数已经生效。模型接口、密钥和文件解析均由目标机管理。其他模型可在智能体编辑页按实际服务容量设置。

```powershell
python -X utf8 restore.py review-settings --account $account
```

## 纪检监察业务辅助平台（ctas-system）

`ctas-system/` 是与本机 Nexent 同机运行的工具平台：材料识别、录音转写、文书起草与校验（含公文规范化）、资金流水分析、数据碰撞、法规问答、历史报告库，以及审理辅助系统（统计面板、台账、送审材料、申诉复查、数据管理）。材料识别、录音转写、文书工具和数据分析页面右侧常驻对应的助手。部门为第一、第二、第三监督检查室、审查调查室和案件审理室，部门之间数据完全隔离，每个部门只看得到本部门上传的数据及其处理过程和结果；审理辅助只归案件审理室，委领导与平台管理员只读查看。平台用独立的 Compose 项目 `ctas` 部署，默认端口 8090，`restore.py` 不会改动它。完整说明见 [ctas-system/Docker部署说明.md](ctas-system/Docker部署说明.md)。

### 新电脑首次部署

需要 Git、Python 3.10+、Docker Compose v2，以及访问 GitHub、拉取镜像的网络；Windows 使用 Docker Desktop 的 Linux 容器和 Git for Windows。

1. 启动本仓库自带的 Nexent。Nexent 不用另外下载安装：本仓库带有改动后的部分（`overlay/`），`restore.py prepare` 按固定版本取得上游 v2.8.5 源码并应用这些改动，`restore.py start` 构建并启动。业务平台的部署脚本要用到正在运行的 Nexent，所以新电脑上先做这一步（与上文“新电脑首次安装”相同）；已经在运行本仓库 Nexent 的电脑跳过第 1、2 步，直接从第 3 步开始。

   | 项目 | 地址 / 位置 |
   | --- | --- |
   | Nexent 上游源码 | <https://github.com/ModelEngine-Group/nexent>，固定为 v2.8.5（提交 `628b53d`），由 `restore.py prepare` 自动克隆，无需手动下载 |
   | 本机安装位置 | `.local/nexent`（上游源码 + `overlay/` 中的改动）；部署配置 `.local/nexent/deploy/env/.env` |
   | 启动后的访问地址 | Nexent 工作台 <http://127.0.0.1:3000>；业务平台 <http://127.0.0.1:8090>（第 3 步之后） |

   ```powershell
   git clone https://gitcode.com/sanyou19972026/Nexent-Test.git
   cd Nexent-Test
   python -X utf8 restore.py prepare
   ```

   编辑 `.local/nexent/deploy/env/.env` 填好本机的凭据、访问地址和端口，启动 Docker Desktop 后运行：

   ```powershell
   python -X utf8 restore.py start
   ```

2. 打开 [本机 Nexent](http://127.0.0.1:3000)，注册并登录放业务智能体的账号（即平台租户），在“模型配置”添加对话模型和向量模型并分别测试连通。部门租户的模型配置从这个账号复制，缺少任一模型部署都会失败。“文件解析”里的 OCR、ASR 服务按需配置。上文导入“纪委案件审理辅助”智能体的步骤与业务平台无关，可以不做。

3. 在本项目根目录部署业务平台并为每个部门开通 Nexent 租户。Linux 在终端运行，Windows 在 Git Bash 中运行：

   ```sh
   sh ctas-system/scripts/deploy.sh <Nexent 账号邮箱> --dept-tenants
   ```

   脚本可重复运行，不需要账号密码。它首次生成带随机密钥的 `ctas-system/.env`，构建并启动平台，再接入平台租户：写入 API Key、关闭智能体记忆、让识别服务跟随“文件解析”、同步法规知识库、注册 MCP、安装场景智能体。`--dept-tenants` 为每个业务部门建 Nexent 服务账号与租户（`ctas-<部门编码>@ctas.local`，口令随机且不输出，只供平台调用），复制模型配置，再分别装好法规知识库、部门级 MCP 和同一套场景智能体，各部门在 Nexent 中的会话、附件和调用记录分开存放。邮箱和 `--dept-tenants` 首次填写后记入 `.env`，以后可省略；`--shared-tenant` 改回全平台共用一个租户。加 `--check` 会在最后运行全模块功能检查（约 5–10 分钟）。

4. 打开 [业务平台](http://127.0.0.1:8090)，用 admin 登录后立即修改口令；演示账号 jc1、jc2、jc3、scdc、shenli 的口令是公开的，在“用户管理”重置或停用，再为各部门建正式账号；委领导账号建在系统管理部门，角色选“委领导（审理数据只读）”。在“系统管理 → Nexent 接入 → 部门租户”确认五个部门都显示“已接入 · 智能体 8 个”。

### 已部署电脑更新

在本项目根目录先拉取更新，再重跑部署脚本。部署前会自动备份业务库到 `ctas-system/backups/`；若 Nexent 也有更新，加 `--nexent`，脚本会先运行 `restore.py start`。

```powershell
git pull --ff-only
```

```sh
sh ctas-system/scripts/deploy.sh
```

从旧版更新时，首次启动会把已有审理数据移交案件审理室（保留原部门信息），并补齐法规库；重跑部署会把 28 部法规同步到各租户的知识库。知识库成品放在 [ctas-system/knowledge_base](ctas-system/knowledge_base)，用于核对或手工上传。服务器内存紧张时可分小批同步：`CTAS_KB_BATCH=2 sh ctas-system/scripts/deploy.sh`。新增部门后重跑部署即可为其开通 Nexent 租户。`ctas-system/.env` 保存数据库密码等密钥，请勿删除或重新生成。此目录的代码由开发仓库的 `scripts/publish_to_nexent_test.sh` 同步，请在开发仓库修改，不要直接改这里。

## 数据库与账号的关系

单独导出的智能体 JSON 可以备份界面里的智能体配置。法条原件、检索索引、引用预览所用的对象地址、MCP 服务程序和模型权重分别保存在其他位置。迁移本项目时先恢复原件和服务，再生成目标租户的智能体 JSON。导入后的最后一步是发布并运行 `bind`。如果只更新同一部署的代码，原有账号和数据卷可以继续使用。

| 内容 | 随 Git 交付 | 还原位置 |
| --- | --- | --- |
| 系统改动、数据库迁移、测试用例 | `overlay/` 和固定上游版本 | `.local/nexent` |
| 对话模型、向量模型、推理参数、文件解析 | 在新机按现场环境配置 | 新账号的“模型配置”和“文件解析”；常规迁移跳过旧环境的 `seed` 命令 |
| 智能体提示词、工具、开场白 | `review/agent.template.json` | 按目标 ID 生成后在平台导入并发布 |
| 法规快照、条文和文件校验值 | `review/本地法规库` | 目标 MinIO 原件、Elasticsearch 索引及本地法规 MCP |
| 验收材料 | `examples/` | 新账号可重新发起审理 |
| 密码、令牌、接口密钥、聊天记录、其余租户和 Docker 数据卷 | 仅在原部署 | 若需要原样迁机，另行私下备份业务 PostgreSQL、Supabase Auth、MinIO、搜索索引和部署密钥 |

每台 Nexent 的用户、租户、模型、智能体和知识库均有自己的标识；使用与旧系统相同的邮箱也要重新绑定。本恢复包为单个目标测试租户提供专用法规 MCP。多个租户分别配置各自的原件映射与 MCP 实例。`.local/` 含目标环境私有配置，Git 已忽略。

法规快照记录的是归档当日的来源、版本和施行日期。源文件哈希用于确认两台机器使用相同原文。法规时效需要随业务知识库维护。
