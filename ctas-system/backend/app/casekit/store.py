"""批次目录：data/casekit/<批次号>/ 下放上传原件（input/）、各结果表（tables/*.csv.gz）与结果 Excel。

只经由批次记录访问（批次表按部门隔离），目录本身不暴露给前端。"""
from __future__ import annotations

import json
import os
import shutil
import threading
from collections import OrderedDict
from pathlib import Path

import pandas as pd

from app.config import BASE_DIR

# MCP 服务容器以只读方式挂载平台数据卷到别的路径，经 CTAS_CASEKIT_DIR 指过来
ROOT = Path(os.getenv("CTAS_CASEKIT_DIR") or (BASE_DIR / "data" / "casekit"))
_cache: "OrderedDict[tuple, pd.DataFrame]" = OrderedDict()
_lock = threading.Lock()
CACHE_SIZE = 6


def batch_dir(bid: int) -> Path:
    return ROOT / str(int(bid))


def input_dir(bid: int) -> Path:
    return batch_dir(bid) / "input"


def result_path(bid: int) -> Path:
    return batch_dir(bid) / "result.xlsx"


def _kind(s: pd.Series) -> str:
    if pd.api.types.is_integer_dtype(s) or pd.api.types.is_bool_dtype(s):
        return "int"
    if pd.api.types.is_float_dtype(s):
        return "float"
    if s.map(lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)).any():
        return "mixed"
    return "str"


def save_tables(bid: int, tables: dict[str, pd.DataFrame]) -> None:
    d = batch_dir(bid) / "tables"
    d.mkdir(parents=True, exist_ok=True)
    for key, df in tables.items():
        if df is None:
            continue
        kinds = {c: _kind(df[c]) for c in df.columns}
        df.to_csv(d / f"{key}.csv.gz", index=False, compression="gzip")
        (d / f"{key}.json").write_text(json.dumps({"columns": list(df.columns), "kinds": kinds},
                                                  ensure_ascii=False), encoding="utf-8")
    with _lock:
        for k in [k for k in _cache if k[0] == bid]:
            _cache.pop(k, None)


def _num(v: str):
    if v == "":
        return None
    try:
        f = float(v)
        return int(f) if f.is_integer() and "." not in v and "e" not in v.lower() else f
    except ValueError:
        return v


def load_table(bid: int, key: str) -> pd.DataFrame | None:
    d = batch_dir(bid) / "tables"
    path, meta_path = d / f"{key}.csv.gz", d / f"{key}.json"
    if not path.exists() or not meta_path.exists():
        return None
    stamp = (bid, key, path.stat().st_mtime_ns)
    with _lock:
        if stamp in _cache:
            _cache.move_to_end(stamp)
            return _cache[stamp]
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not meta["columns"]:
        df = pd.DataFrame()
    else:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, compression="gzip")
        for c, k in meta["kinds"].items():
            if c not in df.columns:
                continue
            if k == "int":
                df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype("int64")
            elif k == "float":
                df[c] = pd.to_numeric(df[c], errors="coerce")
            elif k == "mixed":
                df[c] = df[c].map(_num).astype(object)
    with _lock:
        _cache[stamp] = df
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return df


def remove(bid: int) -> None:
    with _lock:
        for k in [k for k in _cache if k[0] == bid]:
            _cache.pop(k, None)
    shutil.rmtree(batch_dir(bid), ignore_errors=True)
