"""Akses database (read-only SELECT): ClickHouse dan PostgreSQL (+ SSH tunnel)."""
from __future__ import annotations

import re
import select
import socket
import threading
import time
from datetime import date, timedelta
from urllib.parse import urlsplit

import clickhouse_connect
import urllib3

from .engine import Period, SideResult
from .log import log

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
PG_STATEMENT_TIMEOUT_MS = 180_000  # batalkan query Postgres yang lebih dari 3 menit
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str, quote: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"Identifier tidak aman: {name!r}")
    return f"{quote}{name}{quote}"


def conn_kind(cfg: dict) -> str:
    """'pg' bila port 5432 / jdbc:postgresql, selain itu 'ch'."""
    url = cfg["url"]
    if url.startswith("jdbc:postgresql") or re.search(r":5432\b", url):
        return "pg"
    return "ch"


def host_port(url: str) -> tuple[str, int]:
    m = re.search(r"//([^:/]+):(\d+)", url)
    if not m:
        raise ValueError("URL koneksi tidak dikenali")
    return m.group(1), int(m.group(2))


class RateLimiter:
    def __init__(self, per_minute: float | None):
        self.interval = 60.0 / per_minute if per_minute else 0.0
        self._last = 0.0

    def wait(self):
        if self.interval:
            delta = time.monotonic() - self._last
            if delta < self.interval:
                time.sleep(self.interval - delta)
            self._last = time.monotonic()


def _week_list(periods: list[Period]) -> str:
    return ",".join(str(int(p)) for p in periods)


def _range(periods: list[Period]) -> tuple[date, date]:
    return min(periods), max(periods)


class ClickHouseBackend:
    def __init__(self, alias: str, cfg: dict, per_minute: float | None, verify: bool,
                 batch_size: int = 5, pause: float = 0.0, max_threads: int | None = 2):
        self.alias = alias
        self.limiter = RateLimiter(per_minute)
        self.batch_size, self.pause = max(1, batch_size), pause
        self.settings = {"max_threads": max_threads} if max_threads else None
        u = urlsplit(cfg["url"])
        self.limiter.wait()
        self.client = clickhouse_connect.get_client(
            host=u.hostname, port=u.port, secure=u.scheme == "https", verify=verify,
            username=cfg["username"], password=cfg["password"],
            connect_timeout=15, send_receive_timeout=300,
        )

    def _run(self, sql: str, params: dict | None = None):
        last = None
        for attempt in range(8):
            self.limiter.wait()
            try:
                return self.client.query(sql, parameters=params, settings=self.settings).result_rows
            except Exception as exc:  # noqa: BLE001
                last = exc
                msg = str(exc)
                if self.settings and ("Code: 164" in msg or "Code: 452" in msg or "readonly" in msg.lower()):
                    log.info("[%s] setting max_threads ditolak server, lanjut tanpa setting", self.alias)
                    self.settings = None
                    continue
                if "429" in msg or "rate limit" in msg.lower():
                    log.info("[%s] kena rate limit, menunggu %ss", self.alias, 15 * (attempt + 1))
                    time.sleep(15 * (attempt + 1))
                    continue
                raise
        raise last

    # ---- satu tabel (dipakai sebagai fallback batch)
    def counts(self, ref: str, column: str, weekly: bool, periods: list[Period]) -> SideResult:
        try:
            db, table = ref.split(".", 1)
            full = f"{_ident(db, '`')}.{_ident(table, '`')}"
            try:
                return self._single(full, column, weekly, periods)
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if "Code: 47" in msg or "Code: 16" in msg:  # kolom tidak ketemu -> coba beda huruf besar/kecil
                    names = [r[0] for r in self._run(
                        "SELECT name FROM system.columns WHERE database={d:String} AND table={t:String}",
                        {"d": db, "t": table})]
                    match = next((n for n in names if n.lower() == column.lower()), None)
                    if match and match != column:
                        return self._single(full, match, weekly, periods)
                    return SideResult("error", message=f"kolom '{column}' tidak ada di {ref}")
                raise
        except Exception as exc:  # noqa: BLE001
            return _classify_error(exc)

    def _single(self, full, column, weekly, periods) -> SideResult:
        try:
            return self._to_result(self._run(self._select(0, full, column, weekly, periods, "toDate")), 0)
        except Exception as exc:  # noqa: BLE001
            if any(f"Code: {c}." in str(exc) for c in (6, 38, 41, 53)):  # nilai bukan tanggal valid
                return self._to_result(self._run(self._select(0, full, column, weekly, periods, "toDateOrNull")), 0)
            raise

    @staticmethod
    def _select(k: int, full: str, column: str, weekly: bool, periods: list[Period], fn: str) -> str:
        col = _ident(column, "`")
        if weekly:
            return (f"SELECT {k} AS k, toUInt32OrZero(toString({col})) AS p, count() AS c FROM {full} "
                    f"WHERE p IN ({_week_list(periods)}) GROUP BY p")
        lo, hi = _range(periods)
        return (f"SELECT {k} AS k, {fn}({col}) AS p, count() AS c FROM {full} "
                f"WHERE p BETWEEN toDate('{lo.isoformat()}') AND toDate('{hi.isoformat()}') GROUP BY p")

    @staticmethod
    def _to_result(rows, k) -> SideResult:
        return SideResult("ok", {r[1]: int(r[2]) for r in rows if r[0] == k and r[1] is not None})

    # ---- banyak tabel sekaligus
    def counts_many(self, tasks: list, weekly: bool, periods: list[Period], on_done=None) -> dict:
        """tasks: objek dengan .key .ref .column. Return {key: SideResult}. Satu request per batch."""
        out: dict = {}
        total = len(tasks)
        batches = [tasks[i:i + self.batch_size] for i in range(0, total, self.batch_size)]
        for n, chunk in enumerate(batches, start=1):
            log.info("[%s] batch %d/%d (%d tabel): %s", self.alias, n, len(batches), len(chunk),
                     ", ".join(t.ref for t in chunk))
            t0 = time.monotonic()
            self._batch(chunk, weekly, periods, out)
            log.info("[%s] batch %d/%d selesai %.1fs -> %s", self.alias, n, len(batches), time.monotonic() - t0,
                     ", ".join(f"{t.ref.split('.')[-1]}={out[t.key].state}" for t in chunk))
            if on_done:
                on_done(len(chunk))
            if self.pause and n < len(batches):
                time.sleep(self.pause)
        return out

    def _batch(self, chunk, weekly, periods, out):
        selects, order = [], []
        for t in chunk:
            try:
                db, table = t.ref.split(".", 1)
                full = f"{_ident(db, '`')}.{_ident(table, '`')}"
                selects.append(self._select(len(order), full, t.column, weekly, periods, "toDate"))
                order.append(t)
            except Exception as exc:  # noqa: BLE001
                out[t.key] = SideResult("error", message=str(exc)[:150])
        if not order:
            return
        try:
            rows = self._run(" UNION ALL ".join(selects))
            for i, t in enumerate(order):
                out[t.key] = self._to_result(rows, i)
        except Exception as exc:  # noqa: BLE001
            if len(order) == 1:
                log.info("[%s] %s: query batch gagal (%s), cek tabel tunggal", self.alias, order[0].ref,
                         type(exc).__name__)
                out[order[0].key] = self.counts(order[0].ref, order[0].column, weekly, periods)
            else:  # ada tabel bermasalah -> pecah dua untuk mengisolasi
                mid = len(order) // 2
                log.info("[%s] batch gagal, dipecah %d + %d", self.alias, mid, len(order) - mid)
                self._batch(order[:mid], weekly, periods, out)
                self._batch(order[mid:], weekly, periods, out)

    def close(self):
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass


def _classify_error(exc: Exception) -> SideResult:
    msg = str(exc)
    low = msg.lower()
    if "column" in low and ("does not exist" in low or "doesn't exist" in low):
        return SideResult("error", message="kolom tanggal tidak ada di table")
    if ("Code: 60" in msg or "Code: 81" in msg or "UNKNOWN_TABLE" in msg or "UNKNOWN_DATABASE" in msg
            or "undefinedtable" in type(exc).__name__.lower() or "does not exist" in low
            or "doesn't exist" in low):
        return SideResult("missing", message="table tidak ditemukan")
    return SideResult("error", message=(type(exc).__name__ + ": " + msg)[:200].replace("\n", " "))


class SSHTunnel:
    """Forward port lokal -> host:port tujuan lewat SSH (paramiko)."""

    def __init__(self, ssh: dict, dest_host: str, dest_port: int):
        import paramiko

        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.client.connect(ssh["host"], ssh.get("port", 22), ssh["username"], ssh["password"],
                            timeout=15, look_for_keys=False, allow_agent=False)
        self.transport = self.client.get_transport()
        self.dest = (dest_host, dest_port)
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(5)
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            try:
                chan = self.transport.open_channel("direct-tcpip", self.dest, sock.getpeername())
            except Exception:  # noqa: BLE001
                sock.close()
                continue
            threading.Thread(target=self._pump, args=(sock, chan), daemon=True).start()

    @staticmethod
    def _pump(sock, chan):
        try:
            while True:
                r, _, _ = select.select([sock, chan], [], [], 5)
                if sock in r:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chan.sendall(data)
                if chan in r:
                    data = chan.recv(65536)
                    if not data:
                        break
                    sock.sendall(data)
        except Exception:  # noqa: BLE001
            pass
        finally:
            sock.close()
            chan.close()

    def close(self):
        try:
            self.server.close()
            self.client.close()
        except Exception:  # noqa: BLE001
            pass


class PostgresBackend:
    def __init__(self, alias: str, cfg: dict):
        self.alias, self.cfg = alias, cfg
        self.tunnel = None
        self.host, self.port = host_port(cfg["url"])
        if cfg.get("ssh"):
            self.tunnel = SSHTunnel(cfg["ssh"], self.host, self.port)
            self.host, self.port = "127.0.0.1", self.tunnel.port
        self._conns: dict = {}

    def _conn(self, dbname: str):
        import psycopg

        if dbname not in self._conns:
            cn = psycopg.connect(host=self.host, port=self.port, user=self.cfg["username"],
                                 password=self.cfg["password"], dbname=dbname, connect_timeout=15,
                                 autocommit=True,
                                 options=f"-c statement_timeout={PG_STATEMENT_TIMEOUT_MS}")
            cn.read_only = True
            self._conns[dbname] = cn
        return self._conns[dbname]

    def counts(self, ref: str, column: str, weekly: bool, periods: list[Period]) -> SideResult:
        """ref = 'schema.table' atau 'database.schema.table'."""
        try:
            parts = ref.split(".")
            if len(parts) == 3:
                dbname, schema, table = parts
            elif len(parts) == 2:
                dbname, (schema, table) = self.cfg["db"], parts
            else:
                return SideResult("error", message=f"format source tidak dikenali: {ref}")
            full = f"{_ident(schema, chr(34))}.{_ident(table, chr(34))}"
            col = _ident(column, '"')
            cn = self._conn(dbname)
            if weekly:
                sql = (f"SELECT CAST({col} AS bigint) AS p, count(*) FROM {full} "
                       f"WHERE CAST({col} AS bigint) IN ({_week_list(periods)}) GROUP BY 1")
                rows = cn.execute(sql).fetchall()
            else:
                lo, hi = _range(periods)
                nxt = hi + timedelta(days=1)
                # predikat pada kolom asli (bisa memakai index); literal ISO dibuat dari objek date -> aman
                sql = (f"SELECT CAST({col} AS date) AS p, count(*) FROM {full} "
                       f"WHERE {col} >= '{lo.isoformat()}' AND {col} < '{nxt.isoformat()}' GROUP BY 1")
                rows = cn.execute(sql).fetchall()
            return SideResult("ok", {r[0]: int(r[1]) for r in rows if r[0] is not None})
        except Exception as exc:  # noqa: BLE001
            return _classify_error(exc)

    def counts_many(self, tasks: list, weekly: bool, periods: list[Period], on_done=None) -> dict:
        out = {}
        for n, t in enumerate(tasks, start=1):
            log.info("[%s] (%d/%d) mengeksekusi %s", self.alias, n, len(tasks), t.ref)
            out[t.key] = self.counts(t.ref, t.column, weekly, periods)
            log.info("[%s] (%d/%d) %s -> %s", self.alias, n, len(tasks), t.ref, out[t.key].state)
            if on_done:
                on_done(1)
        return out

    def close(self):
        for cn in self._conns.values():
            try:
                cn.close()
            except Exception:  # noqa: BLE001
                pass
        if self.tunnel:
            self.tunnel.close()
