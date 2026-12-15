# 知识库成品

Nexent 知识库「纪检监察业务平台法规库」的内容（123 部，每部一个 Markdown，按条分小节；`manifest.json` 是各部的同步指纹与条文数）。

**法规全文不放在公开仓库里**：这个目录里的 `.md`、`manifest.json`，以及平台法规夹具 `backend/app/fixtures/regulations.json`、`regulations_ccdi.json`、语料 `backend/data/corpus/` 都被 `.gitignore` 排除，单独保存在「法规数据包」（`法规数据包_YYYYMMDD.zip`，在 Nexent-Test 根目录解压即回到原位置）。

- 正常部署不用这些成品文件：`scripts/deploy.sh` 从平台法规库直接同步到平台租户和各部门租户的知识库。
- 在本机构建业务平台镜像前要先解压法规数据包（镜像里的法规库靠上面两个夹具初始化）；`deploy.sh --no-build` 用已有镜像时不需要。
- 需要成品文件时：运行 `sh scripts/export_kb.sh` 从当前法规库导出到这里，或解压法规数据包。
- 脚本不能用时，在 Nexent「知识库配置」新建同名知识库，把这些 `.md`（不含本说明）全部上传，再给场景智能体绑定。
- 请勿直接改成品文件：在平台「法规库」维护后重新导出。
