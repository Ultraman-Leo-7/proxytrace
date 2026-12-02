"""SQLite 存储：建表（WAL）、批量 UPSERT、按维度查询、保留期清理。"""

import datetime
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS traffic (
  date     TEXT    NOT NULL,
  host     TEXT    NOT NULL,
  process  TEXT    NOT NULL,
  node     TEXT    NOT NULL,
  policy   TEXT    NOT NULL DEFAULT '',
  proxied  INTEGER NOT NULL DEFAULT 0,
  upload   INTEGER NOT NULL DEFAULT 0,
  download INTEGER NOT NULL DEFAULT 0,
  conns    INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (date, host, process, node)
);
CREATE INDEX IF NOT EXISTS idx_traffic_date ON traffic(date);
CREATE TABLE IF NOT EXISTS traffic_slots (
  date     TEXT    NOT NULL,
  slot     INTEGER NOT NULL,
  host     TEXT    NOT NULL,
  process  TEXT    NOT NULL,
  node     TEXT    NOT NULL,
  policy   TEXT    NOT NULL DEFAULT '',
  proxied  INTEGER NOT NULL DEFAULT 0,
  upload   INTEGER NOT NULL DEFAULT 0,
  download INTEGER NOT NULL DEFAULT 0,
  conns    INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (date, slot, host, process, node)
);
CREATE INDEX IF NOT EXISTS idx_traffic_slots_date ON traffic_slots(date);
"""

_COLS = ["date", "host", "process", "node", "policy", "proxied", "upload", "download", "conns"]
_DIMS = ("host", "process", "node", "policy")


class Storage:
    def __init__(self, db_path):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def upsert_batch(self, rows):
        """rows: 可迭代的 (date, host, process, node, policy, proxied, upload, download, conns)。"""
        rows = list(rows)
        if not rows:
            return
        self.conn.executemany(
            """
            INSERT INTO traffic (date, host, process, node, policy, proxied, upload, download, conns)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date, host, process, node) DO UPDATE SET
              upload   = upload   + excluded.upload,
              download = download + excluded.download,
              conns    = conns    + excluded.conns,
              policy   = excluded.policy,
              proxied  = excluded.proxied
            """,
            rows,
        )
        self.conn.commit()

    def upsert_slots_batch(self, rows):
        """rows: 可迭代的 (date, slot, host, process, node, policy, proxied, upload, download, conns)。

        slot = 当日第几个 5 分钟槽（分钟计，0/5/10/.../1435）。
        """
        rows = list(rows)
        if not rows:
            return
        self.conn.executemany(
            """
            INSERT INTO traffic_slots (date, slot, host, process, node, policy, proxied, upload, download, conns)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date, slot, host, process, node) DO UPDATE SET
              upload   = upload   + excluded.upload,
              download = download + excluded.download,
              conns    = conns    + excluded.conns,
              policy   = excluded.policy,
              proxied  = excluded.proxied
            """,
            rows,
        )
        self.conn.commit()

    def query_trend(self, date_from, date_to, bucket="day", proxied=None):
        """走势序列。bucket: slot(单日288个5分钟点)/day(逐日)/month(逐月)。

        返回 [{"t": 刻度标签, "upload": int, "download": int}]，区间内缺数据的桶补零。
        """
        if proxied is True:
            where_p = " AND proxied = 1"
        elif proxied is False:
            where_p = " AND proxied = 0"
        else:
            where_p = ""

        points = {}
        if bucket == "slot":
            for s, up, down in self.conn.execute(
                "SELECT slot, SUM(upload), SUM(download) FROM traffic_slots "
                "WHERE date = ?" + where_p + " GROUP BY slot", (date_from,)):
                points[s] = [up or 0, down or 0]
            keys = list(range(0, 1440, 5))
            labels = {k: f"{k // 60:02d}:{k % 60:02d}" for k in keys}
        elif bucket == "month":
            for m, up, down in self.conn.execute(
                "SELECT substr(date,1,7) AS m, SUM(upload), SUM(download) FROM traffic "
                "WHERE date >= ? AND date <= ?" + where_p + " GROUP BY m",
                (date_from, date_to)):
                points[m] = [up or 0, down or 0]
            y, mo = int(date_from[:4]), int(date_from[5:7])
            y2, mo2 = int(date_to[:4]), int(date_to[5:7])
            keys = []
            while (y, mo) <= (y2, mo2):
                keys.append(f"{y:04d}-{mo:02d}")
                mo += 1
                if mo > 12:
                    y, mo = y + 1, 1
            labels = {k: f"{int(k[5:7])}月" for k in keys}
        else:  # day
            for d, up, down in self.conn.execute(
                "SELECT date, SUM(upload), SUM(download) FROM traffic "
                "WHERE date >= ? AND date <= ?" + where_p + " GROUP BY date",
                (date_from, date_to)):
                points[d] = [up or 0, down or 0]
            d0 = datetime.date.fromisoformat(date_from)
            d1 = datetime.date.fromisoformat(date_to)
            keys = []
            d = d0
            while d <= d1:
                keys.append(d.isoformat())
                d += datetime.timedelta(days=1)
            labels = {k: f"{int(k[5:7])}/{int(k[8:10])}" for k in keys}

        return [{"t": labels[k], "upload": points.get(k, [0, 0])[0],
                 "download": points.get(k, [0, 0])[1]} for k in keys]

    def slots_covered(self, date):
        """该日期是否有 5 分钟级记录（早于功能上线的日期永远为 False）。"""
        return self.conn.execute(
            "SELECT 1 FROM traffic_slots WHERE date = ? LIMIT 1", (date,)).fetchone() is not None

    def _fetch_rows(self, date_from, date_to, proxied=None):
        where = ["date >= ?", "date <= ?"]
        params = [date_from, date_to]
        if proxied is True:
            where.append("proxied = 1")
        elif proxied is False:
            where.append("proxied = 0")
        sql = ("SELECT date, host, process, node, policy, proxied, upload, download, conns "
               "FROM traffic WHERE " + " AND ".join(where))
        return self.conn.execute(sql, params).fetchall()

    def query_top(self, date_from, date_to, dim="host", top_n=20, proxied=None):
        """按某维度聚合并返回 top N（在内存聚合，便于附带代表性出口节点）。"""
        if dim not in _DIMS:
            dim = "host"
        key_idx = _COLS.index(dim)
        agg = {}          # key -> dict
        node_bytes = {}   # key -> {node: total}
        for r in self._fetch_rows(date_from, date_to, proxied):
            key = r[key_idx]
            up, down, cn, is_proxied, node = r[6], r[7], r[8], r[5], r[3]
            a = agg.get(key)
            if a is None:
                a = {"key": key, "upload": 0, "download": 0, "conns": 0,
                     "proxied_bytes": 0, "direct_bytes": 0}
                agg[key] = a
            a["upload"] += up
            a["download"] += down
            a["conns"] += cn
            if is_proxied:
                a["proxied_bytes"] += up + down
            else:
                a["direct_bytes"] += up + down
            nb = node_bytes.setdefault(key, {})
            nb[node] = nb.get(node, 0) + up + down
        out = []
        for key, a in agg.items():
            nb = node_bytes.get(key)
            rep_node = max(nb.items(), key=lambda kv: kv[1])[0] if nb else ""
            out.append({
                "key": key,
                "upload": a["upload"],
                "download": a["download"],
                "total": a["upload"] + a["download"],
                "conns": a["conns"],
                "node": rep_node,
                "proxied_bytes": a["proxied_bytes"],
                "direct_bytes": a["direct_bytes"],
            })
        out.sort(key=lambda x: x["total"], reverse=True)
        return out[:top_n] if top_n else out

    def query_summary(self, date_from, date_to):
        r = self.conn.execute(
            """
            SELECT
              COALESCE(SUM(CASE WHEN proxied=1 THEN download+upload ELSE 0 END), 0),
              COALESCE(SUM(CASE WHEN proxied=0 THEN download+upload ELSE 0 END), 0),
              COALESCE(SUM(download), 0),
              COALESCE(SUM(upload), 0),
              COUNT(DISTINCT host)
            FROM traffic WHERE date >= ? AND date <= ?
            """,
            (date_from, date_to),
        ).fetchone()
        return {
            "proxied_total": r[0],
            "direct_total": r[1],
            "download": r[2],
            "upload": r[3],
            "hosts": r[4],
        }

    def available_dates(self):
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT date FROM traffic ORDER BY date DESC").fetchall()]

    def prune(self, before_date):
        self.conn.execute("DELETE FROM traffic WHERE date < ?", (before_date,))
        self.conn.commit()

    def close(self):
        self.conn.close()
