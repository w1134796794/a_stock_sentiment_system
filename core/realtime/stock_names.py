"""Small, refreshable local security-name index; never fetches market data."""
import csv
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=8)
def _names(path, modified, size):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        result = {}
        for row in csv.DictReader(handle):
            code = str(row.get("symbol") or row.get("ts_code") or row.get("code") or "").split(".")[0].strip().zfill(6)
            name = str(row.get("name") or row.get("股票名称") or "").strip()
            if len(code) == 6 and code.isdigit() and name and name != code:
                result[code] = name
        return result


def stock_name(code, cache_dir=None):
    if cache_dir is None:
        from config.settings import CACHE_DIR
        cache_dir = CACHE_DIR
    path = Path(cache_dir) / "market" / "stock_basic.csv"
    try:
        stat = path.stat()
        return _names(str(path.resolve()), stat.st_mtime_ns, stat.st_size).get(code, "")
    except (OSError, UnicodeError, csv.Error):
        return ""
