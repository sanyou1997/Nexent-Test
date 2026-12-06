"""办案技能包：批量导入 → 一键转换 → 按原工具模板出 Excel + 星链云图（目前开放银行流水；微信、话单随后）。

- 上传即建批次、后台转换（同时最多 2 个批次在转），前端轮询进度；
- 原件与结果放在 data/casekit/<批次号>/，只经由批次记录访问，批次按部门隔离；
- 全部为确定性计算，不调用大模型。
"""
from __future__ import annotations

import logging
import re
import threading
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pandas as pd
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.audit import write_log
from app.casekit import bank, excel, graph, store
from app.database import get_db
from app.deps import get_current_user
from app.models import CaseKitBatch, User

log = logging.getLogger("ctas.casekit")
router = APIRouter(prefix="/api/casekit", tags=["办案技能包"])

KINDS = {"bank": "银行流水"}
ALLOWED = (".xlsx", ".xls", ".xlsm", ".csv")
MAX_FILES = 300
MAX_FILE_MB = 200
MAX_TOTAL_MB = 1024
DONE, FAILED, RUNNING, QUEUED = "完成", "失败", "转换中", "排队中"

_sem = threading.Semaphore(2)
_active: set[int] = set()          # 本进程里排队 / 正在转的批次（服务重启后据此识别中断的批次）
_active_lock = threading.Lock()


# ----------------------------- 上传 -----------------------------

def _zip_name(info: zipfile.ZipInfo) -> str:
    n = info.filename
    if not info.flag_bits & 0x800:
        try:
            n = n.encode("cp437").decode("gbk")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return n.replace("\\", "/")


def _safe(name: str) -> str:
    base = Path(name).name
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base).strip(". ") or "file"
    return base[-120:]


class _Saver:
    def __init__(self, bid: int):
        self.dir = store.input_dir(bid)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.items: list[dict] = []
        self.total = 0
        self.skipped: list[str] = []

    def add(self, display: str, data_iter) -> None:
        if len(self.items) >= MAX_FILES:
            raise HTTPException(413, f"一批最多 {MAX_FILES} 个文件，请分批导入")
        path = self.dir / f"{len(self.items) + 1:04d}_{_safe(display)}"
        size = 0
        try:
            with open(path, "wb") as f:
                for chunk in data_iter:
                    size += len(chunk)
                    self.total += len(chunk)
                    if size > MAX_FILE_MB * 1024 * 1024:
                        raise HTTPException(413, f"{display} 超过 {MAX_FILE_MB}MB")
                    if self.total > MAX_TOTAL_MB * 1024 * 1024:
                        raise HTTPException(413, f"本批文件合计超过 {MAX_TOTAL_MB}MB，请分批导入")
                    f.write(chunk)
        except HTTPException:
            path.unlink(missing_ok=True)
            raise
        if size == 0:
            path.unlink(missing_ok=True)
            self.skipped.append(f"{display}（空文件）")
            return
        self.items.append({"name": display, "path": path.name, "size": size})

    def add_upload(self, up: UploadFile) -> None:
        name = up.filename or "file"
        low = name.lower()
        if low.endswith(".zip"):
            tmp = self.dir / f"_upload_{len(self.items)}.zip"
            with open(tmp, "wb") as f:
                while chunk := up.file.read(1024 * 1024):
                    f.write(chunk)
            try:
                self._add_zip(tmp, name)
            finally:
                tmp.unlink(missing_ok=True)
            return
        if not low.endswith(ALLOWED):
            self.skipped.append(f"{name}（不支持的类型）")
            return
        self.add(name, iter(lambda: up.file.read(1024 * 1024), b""))

    def _add_zip(self, path: Path, zname: str) -> None:
        try:
            z = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise HTTPException(422, f"{zname} 不是有效的 zip 压缩包")
        with z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                rel = _zip_name(info)
                parts = [p for p in rel.split("/") if p]
                if not parts or any(p.startswith(("__MACOSX", ".")) or p == ".." for p in parts):
                    continue
                if not parts[-1].lower().endswith(ALLOWED) or parts[-1].startswith("~$"):
                    self.skipped.append(f"{rel}（不支持的类型）")
                    continue
                if info.file_size > MAX_FILE_MB * 1024 * 1024:
                    raise HTTPException(413, f"{rel} 超过 {MAX_FILE_MB}MB")
                with z.open(info) as src:
                    self.add(rel, iter(lambda: src.read(1024 * 1024), b""))


# ----------------------------- 后台转换 -----------------------------

def _run(bid: int) -> None:
    from app.database import SessionLocal
    with _sem:
        db = SessionLocal()           # 系统上下文：批次已在上传时归属部门
        try:
            b = db.get(CaseKitBatch, bid)
            if not b:
                return
            b.status, b.progress, b.stage, b.error = RUNNING, 2, "开始转换", ""
            db.commit()
            last = [0.0, 0]

            def progress(stage: str, pct: int):
                now = datetime.utcnow().timestamp()
                if now - last[0] < 0.8 and pct - last[1] < 3:     # 逐个文件的小步进度限频；阶段切换照常写
                    return
                last[0], last[1] = now, pct
                b.stage, b.progress = stage[:200], max(2, min(99, int(pct)))
                db.commit()

            files = [(store.input_dir(bid) / f["path"], f["name"]) for f in (b.files or []) if f.get("path")]
            res = bank.run(files, lambda st, p: progress(st, p * 45 // 100))   # 计算 0–45%
            progress("保存结果表", 47)
            store.save_tables(bid, res["tables"])
            excel.write(store.result_path(bid), res, b.name, progress)        # Excel 50–95%
            by_name = {r["name"]: r for r in res["reports"]}
            b.files = [{**f, **by_name.get(f["name"], {})} for f in (b.files or [])]
            b.summary = res["summary"]
            b.status, b.progress, b.stage, b.finished_at = DONE, 100, "完成", datetime.utcnow()
            db.commit()
        except bank.KitError as e:
            db.rollback()
            _fail(db, bid, str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("casekit batch %s failed", bid)
            db.rollback()
            _fail(db, bid, f"转换出错（{type(e).__name__}）：{str(e)[:200]}")
        finally:
            db.close()
            with _active_lock:
                _active.discard(bid)


def _fail(db: Session, bid: int, msg: str) -> None:
    b = db.get(CaseKitBatch, bid)
    if b:
        b.status, b.error, b.stage, b.finished_at = FAILED, msg[:500], "失败", datetime.utcnow()
        db.commit()


def _schedule(background: BackgroundTasks, bid: int) -> None:
    with _active_lock:
        _active.add(bid)
    background.add_task(_run, bid)


def _check_interrupted(db: Session, b: CaseKitBatch) -> None:
    if b.status in (QUEUED, RUNNING):
        with _active_lock:
            alive = b.id in _active
        if not alive:
            b.status, b.error, b.stage = FAILED, "服务重启，转换被中断：请点「重新转换」", "中断"
            db.commit()


# ----------------------------- 输出 -----------------------------

def _local(ts: datetime | None) -> str:
    """库里存的是 UTC（datetime.utcnow），页面显示本地时间，与按本地时间生成的批次名一致。"""
    if not ts:
        return ""
    off = datetime.now() - datetime.utcnow()
    return (ts + off).strftime("%Y-%m-%d %H:%M")


def _out(b: CaseKitBatch, detail: bool = False) -> dict:
    s = b.summary or {}
    d = {
        "id": b.id, "kind": b.kind, "kind_label": KINDS.get(b.kind, b.kind), "name": b.name, "status": b.status,
        "progress": b.progress or 0, "stage": b.stage or "", "error": b.error or "",
        "file_count": len(b.files or []), "rows": s.get("rows", 0),
        "persons": [p["name"] for p in (s.get("persons") or [])][:12], "common": s.get("common", 0),
        "pairs": s.get("pairs", 0), "date_min": s.get("date_min"), "date_max": s.get("date_max"),
        "created_at": _local(b.created_at), "finished_at": _local(b.finished_at),
        "has_result": b.status == DONE and store.result_path(b.id).exists(),
    }
    if detail:
        d["files"] = [{k: v for k, v in f.items() if k != "path"} for f in (b.files or [])]
        d["summary"] = s
        d["tables"] = [{"key": k, "label": label, "rows": (s.get("counts") or {}).get(k, 0)}
                       for k, label in bank.SHEETS + bank.EXTRA_TABLES
                       if k in (s.get("counts") or {}) and (k != "ysz_accounts" or s["counts"][k])]
    return d


def _get(db: Session, bid: int) -> CaseKitBatch:
    b = db.get(CaseKitBatch, bid)
    if not b:
        raise HTTPException(404, "批次不存在")
    _check_interrupted(db, b)
    return b


def _records(df: pd.DataFrame) -> list[list]:
    if df.empty:
        return []
    return df.astype(object).where(pd.notna(df), None).values.tolist()


# ----------------------------- 接口 -----------------------------

@router.post("/bank")
def upload_bank(background: BackgroundTasks, files: list[UploadFile] = File(...), name: str = Form(""),
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not files:
        raise HTTPException(400, "请选择要导入的流水文件")
    b = CaseKitBatch(kind="bank", name=(name or "").strip()[:120], status=QUEUED, stage="上传完成，等待转换",
                     created_by=user.id)
    db.add(b)
    db.commit()
    db.refresh(b)
    saver = _Saver(b.id)
    try:
        for up in files:
            saver.add_upload(up)
    except HTTPException:
        db.delete(b)
        db.commit()
        store.remove(b.id)
        raise
    if not saver.items:
        db.delete(b)
        db.commit()
        store.remove(b.id)
        raise HTTPException(422, "没有可导入的文件（支持 .xlsx / .xls / .csv，或打包成 .zip）"
                            + (f"：{'；'.join(saver.skipped[:5])}" if saver.skipped else ""))
    if not b.name:
        persons = []
        for it in saver.items:
            n = re.split(r"[-_－—（(]", Path(it["name"]).stem)[0].strip()
            if n and n not in persons:
                persons.append(n)
        b.name = (f"{'、'.join(persons[:3])}{'等' if len(persons) > 3 else ''}"
                  f" {len(saver.items)} 个文件 {datetime.now():%m-%d %H:%M}")[:120]
    b.files = saver.items
    b.summary = {"skipped": saver.skipped}
    db.commit()
    write_log(db, user_id=user.id, username=user.username, action="casekit_upload", resource_type="casekit",
              resource_id=b.id, detail={"kind": "bank", "files": len(saver.items), "skipped": len(saver.skipped)})
    _schedule(background, b.id)
    return {**_out(b), "skipped": saver.skipped}


@router.get("/batches")
def list_batches(kind: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(CaseKitBatch)
    if kind:
        q = q.filter(CaseKitBatch.kind == kind)
    items = q.order_by(CaseKitBatch.id.desc()).limit(200).all()
    for b in items:
        _check_interrupted(db, b)
    return [_out(b) for b in items]


@router.get("/batches/{bid}")
def get_batch(bid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _out(_get(db, bid), detail=True)


@router.post("/batches/{bid}/rerun")
def rerun(bid: int, background: BackgroundTasks, db: Session = Depends(get_db),
          user: User = Depends(get_current_user)):
    b = _get(db, bid)
    if b.status in (QUEUED, RUNNING):
        raise HTTPException(409, "该批次正在转换")
    if not any((store.input_dir(bid) / f.get("path", "")).is_file() for f in (b.files or [])):
        raise HTTPException(410, "原始文件已不存在，请重新导入")
    b.status, b.progress, b.stage, b.error = QUEUED, 0, "等待重新转换", ""
    db.commit()
    write_log(db, user_id=user.id, username=user.username, action="casekit_rerun", resource_type="casekit",
              resource_id=b.id, detail={})
    _schedule(background, b.id)
    return _out(b)


@router.delete("/batches/{bid}")
def remove(bid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    b = _get(db, bid)
    if b.status in (QUEUED, RUNNING):
        raise HTTPException(409, "该批次正在转换，请等转换结束后再删除")
    name = b.name
    db.delete(b)
    db.commit()
    store.remove(bid)
    write_log(db, user_id=user.id, username=user.username, action="casekit_delete", resource_type="casekit",
              resource_id=bid, detail={"name": name})
    return {"ok": True}


@router.get("/batches/{bid}/download")
def download(bid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    b = _get(db, bid)
    path = store.result_path(bid)
    if b.status != DONE or not path.exists():
        raise HTTPException(404, "结果尚未生成")
    write_log(db, user_id=user.id, username=user.username, action="casekit_download", resource_type="casekit",
              resource_id=bid, detail={"name": b.name})
    fname = f"【央地清洗】{_safe(b.name) or bid}.xlsx"
    return FileResponse(path, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"})


def _done(db: Session, bid: int) -> CaseKitBatch:
    b = _get(db, bid)
    if b.status != DONE:
        raise HTTPException(409, "该批次还没有转换完成")
    return b


@router.get("/batches/{bid}/table/{key}")
def table(bid: int, key: str, page: int = 1, size: int = 50, q: str = "", person: str = "",
          counterparty: str = "", sort: str = "", order: str = "desc",
          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _done(db, bid)
    if key not in bank.TABLE_LABEL:
        raise HTTPException(404, "没有这张表")
    df = store.load_table(bid, key)
    if df is None:
        raise HTTPException(404, "结果表不存在，请重新转换")
    total_all = len(df)
    if person and "本方户名" in df.columns:
        df = df[df["本方户名"] == person]
    if counterparty and "对方户名" in df.columns:
        df = df[df["对方户名"].astype(str).str.contains(counterparty, regex=False, na=False)]
    if q:
        text_cols = [c for c in df.columns if df[c].dtype == object or pd.api.types.is_string_dtype(df[c])]
        if text_cols:
            mask = pd.Series(False, index=df.index)
            for c in text_cols:
                mask |= df[c].astype(str).str.contains(q, regex=False, na=False)
            df = df[mask]
    if sort and sort in df.columns:
        col = df[sort]
        if col.dtype == object:
            key_fn = pd.to_numeric(col, errors="coerce")
            df = df.assign(_k=key_fn).sort_values("_k", ascending=order == "asc", kind="mergesort",
                                                   na_position="last").drop(columns="_k")
        else:
            df = df.sort_values(sort, ascending=order == "asc", kind="mergesort", na_position="last")
    size = max(10, min(int(size or 50), 500))
    page = max(1, int(page or 1))
    part = df.iloc[(page - 1) * size: page * size]
    return {"key": key, "label": bank.TABLE_LABEL[key], "columns": list(df.columns), "total": len(df),
            "total_all": total_all, "page": page, "size": size, "rows": _records(part)}


@router.get("/batches/{bid}/graph")
def relation_graph(bid: int, min_amount: float = 0, limit: int = 200, mode: str = "all", focus: str = "",
                   with_ids: str = Query("", description="合并其他批次一起看，逗号分隔"),
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ids = [bid] + [int(x) for x in re.findall(r"\d+", with_ids or "") if int(x) != bid][:9]
    frames = []
    for i in ids:
        _done(db, i)
        p = store.load_table(i, "pairs")
        if p is not None:
            frames.append(p)
    g = graph.build(frames, min_amount=min_amount, limit=limit, mode=mode, focus=focus.strip())
    g["batch_ids"] = ids
    return g


@router.get("/batches/{bid}/curve")
def curve(bid: int, person: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _done(db, bid)
    df = store.load_table(bid, "monthly")
    if df is None:
        raise HTTPException(404, "结果表不存在，请重新转换")
    persons = list(dict.fromkeys(df["本方户名"])) if len(df) else []
    if person:
        df = df[df["本方户名"] == person]
    return {"persons": persons, "columns": list(df.columns), "rows": _records(df)}
