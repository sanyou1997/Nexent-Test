set +e
echo "===== 打包三套工具 ====="
mkdir -p /opt/case-kit/bundles
cd "/opt/case-kit/【办案随身技能包】"
which zip >/dev/null 2>&1 || echo "(无 zip，用 python 打包)"

python3 - <<'PY'
import os
import zipfile
base = "/opt/case-kit/【办案随身技能包】"
out = "/opt/case-kit/bundles"
os.makedirs(out, exist_ok=True)
jobs = {
    "casekit-bank.zip": ["【央地银行格式一键转换工具】"],
    "casekit-wechat.zip": ["【微信数据清洗工具】"],
    "casekit-cdr.zip": ["【省平台话单清洗分析工具】"],
    "casekit-all.zip": ["【央地银行格式一键转换工具】", "【微信数据清洗工具】", "【省平台话单清洗分析工具】"],
}
meta = os.path.join(base, "使用环境说明.txt")
for name, dirs in jobs.items():
    with zipfile.ZipFile(os.path.join(out, name), "w", zipfile.ZIP_DEFLATED) as z:
        if os.path.exists(meta):
            z.write(meta, "使用环境说明.txt")
        for d in dirs:
            root = os.path.join(base, d)
            for dirpath, _, files in os.walk(root):
                for f in files:
                    full = os.path.join(dirpath, f)
                    rel = os.path.relpath(full, base)
                    z.write(full, rel)
    print(name, round(os.path.getsize(os.path.join(out, name)) / 1024 / 1024, 1), "MB")
PY
ls -lh /opt/case-kit/bundles
