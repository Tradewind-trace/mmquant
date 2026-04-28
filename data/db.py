# -*- coding: utf-8 -*-
"""
数据库模块
职责：MySQL 存储历史交易数据、账户快照、盘后 K 线、扫描结果
设计原则：
  - 所有写入均 try-except，数据库故障不影响交易主流程
  - 短连接模式（上下文管理器），避免长时间空闲断开
  - 参数化查询，防止 SQL 注入
"""
import pymysql
import time
import json
from datetime import date, datetime
from contextlib import contextmanager

# ===================== 数据库配置 =====================
DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "password": "Mhj985211!",           # ← 改成你的 MySQL 密码
    "database": "tdx_trading",
    "charset": "utf8mb4",
}

# 是否启用 MySQL（False 则所有写入静默跳过）
DB_ENABLED = True


@contextmanager
def get_conn():
    """获取数据库连接（上下文管理器，自动提交/回滚/关闭）"""
    conn = pymysql.connect(**DB_CONFIG)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _safe_call(func, *args, **kwargs):
    """安全调用：DB_ENABLED=False 或异常时静默跳过，返回 None"""
    if not DB_ENABLED:
        return None
    try:
        return func(*args, **kwargs)
    except Exception as e:
        print(f"MySQL({func.__name__})失败（不影响运行）：{str(e)[:80]}")
        return None


# ===================== 交易记录 =====================

def _insert_trade(signal, account, accepted, entrust_no="", strategy_name=""):
    """写入一笔交易记录"""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO trade_log
                (trade_time, strategy, action, code, price, amount, reason,
                 accepted, entrust_no, total_asset, available_cash, position_count)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                time.strftime("%Y-%m-%d %H:%M:%S"),
                strategy_name, signal.action, signal.code,
                signal.price, signal.amount, signal.reason,
                1 if accepted else 0, entrust_no,
                account.total_asset, account.available_cash,
                len(account.positions),
            ))


def insert_trade(signal, account, accepted, entrust_no="", strategy_name=""):
    """安全写入交易记录（对外接口）"""
    _safe_call(_insert_trade, signal, account, accepted, entrust_no, strategy_name)


def _get_today_trades(strategy_name=""):
    """获取今日交易记录"""
    today = time.strftime("%Y-%m-%d")
    with get_conn() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            sql = "SELECT * FROM trade_log WHERE DATE(trade_time) = %s"
            params = [today]
            if strategy_name:
                sql += " AND strategy = %s"
                params.append(strategy_name)
            sql += " ORDER BY trade_time"
            cur.execute(sql, params)
            return cur.fetchall()


def get_today_trades(strategy_name=""):
    return _safe_call(_get_today_trades, strategy_name) or []


def _get_trades_by_range(start_date, end_date, strategy_name=""):
    """按日期范围查询交易记录"""
    with get_conn() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            sql = "SELECT * FROM trade_log WHERE DATE(trade_time) BETWEEN %s AND %s"
            params = [start_date, end_date]
            if strategy_name:
                sql += " AND strategy = %s"
                params.append(strategy_name)
            sql += " ORDER BY trade_time"
            cur.execute(sql, params)
            return cur.fetchall()


def get_trades_by_range(start_date, end_date, strategy_name=""):
    return _safe_call(_get_trades_by_range, start_date, end_date, strategy_name) or []


# ===================== 账户快照 =====================

def _save_account_snapshot(account, strategy_name="", day_pnl=0, day_pnl_pct=0):
    """保存每日账户快照 + 持仓明细（UPSERT）"""
    today = time.strftime("%Y-%m-%d")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO account_snapshot
                (snap_date, strategy, total_asset, available_cash, position_count, day_pnl, day_pnl_pct)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    total_asset = VALUES(total_asset),
                    available_cash = VALUES(available_cash),
                    position_count = VALUES(position_count),
                    day_pnl = VALUES(day_pnl),
                    day_pnl_pct = VALUES(day_pnl_pct)
            """, (today, strategy_name, account.total_asset, account.available_cash,
                  len(account.positions), day_pnl, day_pnl_pct))

            # 同时写入持仓明细（先删后插）
            cur.execute(
                "DELETE FROM position_snapshot WHERE snap_date = %s AND strategy = %s",
                (today, strategy_name)
            )
            for pos in account.positions:
                cur.execute("""
                    INSERT INTO position_snapshot
                    (snap_date, strategy, code, name, amount, sellable,
                     avg_price, market_value, profit, profit_pct)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    today, strategy_name,
                    pos.get("stock_code", ""), pos.get("name", ""),
                    pos.get("amount", 0), pos.get("sellable", 0),
                    pos.get("avg_price", 0), pos.get("market_value", 0),
                    pos.get("profit", 0), pos.get("profit_pct", 0),
                ))


def save_account_snapshot(account, strategy_name="", day_pnl=0, day_pnl_pct=0):
    _safe_call(_save_account_snapshot, account, strategy_name, day_pnl, day_pnl_pct)


def _get_asset_history(strategy_name="", days=30):
    """获取近 N 天资产曲线"""
    with get_conn() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("""
                SELECT snap_date, total_asset, day_pnl, day_pnl_pct
                FROM account_snapshot
                WHERE strategy = %s
                ORDER BY snap_date DESC LIMIT %s
            """, (strategy_name, days))
            return list(reversed(cur.fetchall()))


def get_asset_history(strategy_name="", days=30):
    return _safe_call(_get_asset_history, strategy_name, days) or []


# ===================== 盘后 K 线 =====================

def _save_daily_klines(kline_list):
    """批量写入日 K 线（ON DUPLICATE KEY UPDATE 幂等）"""
    if not kline_list:
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO daily_kline
                (code, trade_date, open, high, low, close, volume, amount, pre_close)
                VALUES (%(code)s, %(trade_date)s, %(open)s, %(high)s, %(low)s,
                        %(close)s, %(volume)s, %(amount)s, %(pre_close)s)
                ON DUPLICATE KEY UPDATE
                    open = VALUES(open), high = VALUES(high), low = VALUES(low),
                    close = VALUES(close), volume = VALUES(volume),
                    amount = VALUES(amount), pre_close = VALUES(pre_close)
            """, kline_list)


def save_daily_klines(kline_list):
    _safe_call(_save_daily_klines, kline_list)


def _get_kline(code, start_date, end_date):
    """查询日 K 线"""
    with get_conn() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("""
                SELECT * FROM daily_kline
                WHERE code = %s AND trade_date BETWEEN %s AND %s
                ORDER BY trade_date
            """, (code, start_date, end_date))
            return cur.fetchall()


def get_kline(code, start_date, end_date):
    return _safe_call(_get_kline, code, start_date, end_date) or []


def _get_latest_kline_date():
    """获取最新 K 线日期（用于增量更新判断）"""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT MAX(trade_date) FROM daily_kline")
            row = cur.fetchone()
            return str(row[0]) if row and row[0] else None


def get_latest_kline_date():
    return _safe_call(_get_latest_kline_date)


def _ensure_market_sync_tables():
    """确保通达信补库所需表存在。"""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS stock_basic_snapshot (
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    snapshot_date DATE NOT NULL,
                    code VARCHAR(10) NOT NULL,
                    name VARCHAR(40) DEFAULT '',
                    listing_date DATE DEFAULT NULL,
                    is_st TINYINT(1) DEFAULT 0,
                    total_shares DECIMAL(20,4) DEFAULT 0,
                    float_shares DECIMAL(20,4) DEFAULT 0,
                    roe DECIMAL(12,6) DEFAULT 0,
                    roa DECIMAL(12,6) DEFAULT 0,
                    fields_json JSON NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_snapshot_code (snapshot_date, code),
                    INDEX idx_code (code)
                ) ENGINE=InnoDB
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS financial_report (
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    code VARCHAR(10) NOT NULL,
                    report_date DATE NOT NULL,
                    announce_date DATE DEFAULT NULL,
                    report_type VARCHAR(20) NOT NULL DEFAULT '',
                    fields_json JSON NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_code_report_announce (code, report_date, announce_date, report_type),
                    INDEX idx_report_date (report_date)
                ) ENGINE=InnoDB
            """)
            cur.execute("SHOW INDEX FROM financial_report WHERE Key_name = 'uk_code_report_announce'")
            index_rows = cur.fetchall()
            index_columns = [row[4] for row in sorted(index_rows, key=lambda item: item[3])] if index_rows else []
            expected_columns = ["code", "report_date", "announce_date", "report_type"]
            if index_columns and index_columns != expected_columns:
                cur.execute("ALTER TABLE financial_report DROP INDEX uk_code_report_announce")
                cur.execute(
                    "ALTER TABLE financial_report ADD UNIQUE KEY uk_code_report_announce "
                    "(code, report_date, announce_date, report_type)"
                )
            cur.execute("""
                CREATE TABLE IF NOT EXISTS share_structure (
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    code VARCHAR(10) NOT NULL,
                    query_date DATE NOT NULL,
                    fields_json JSON NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_code_query_date (code, query_date),
                    INDEX idx_query_date (query_date)
                ) ENGINE=InnoDB
            """)


def ensure_market_sync_tables():
    return _safe_call(_ensure_market_sync_tables)


def _to_sql_date(value):
    if value in (None, "", 0):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    text = text[:10]
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _save_stock_basic_snapshots(records):
    if not records:
        return
    _ensure_market_sync_tables()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO stock_basic_snapshot
                (snapshot_date, code, name, listing_date, is_st, total_shares, float_shares, roe, roa, fields_json)
                VALUES (%(snapshot_date)s, %(code)s, %(name)s, %(listing_date)s, %(is_st)s,
                        %(total_shares)s, %(float_shares)s, %(roe)s, %(roa)s, %(fields_json)s)
                ON DUPLICATE KEY UPDATE
                    name = VALUES(name),
                    listing_date = VALUES(listing_date),
                    is_st = VALUES(is_st),
                    total_shares = VALUES(total_shares),
                    float_shares = VALUES(float_shares),
                    roe = VALUES(roe),
                    roa = VALUES(roa),
                    fields_json = VALUES(fields_json)
            """, records)


def save_stock_basic_snapshots(records):
    _safe_call(_save_stock_basic_snapshots, records)


def _save_financial_reports(records):
    if not records:
        return
    _ensure_market_sync_tables()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO financial_report
                (code, report_date, announce_date, report_type, fields_json)
                VALUES (%(code)s, %(report_date)s, %(announce_date)s, %(report_type)s, %(fields_json)s)
                ON DUPLICATE KEY UPDATE
                    report_type = VALUES(report_type),
                    fields_json = VALUES(fields_json)
            """, records)


def save_financial_reports(records):
    _safe_call(_save_financial_reports, records)


def _save_share_structures(records):
    if not records:
        return
    _ensure_market_sync_tables()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO share_structure
                (code, query_date, fields_json)
                VALUES (%(code)s, %(query_date)s, %(fields_json)s)
                ON DUPLICATE KEY UPDATE
                    fields_json = VALUES(fields_json)
            """, records)


def save_share_structures(records):
    _safe_call(_save_share_structures, records)


# ===================== 扫描结果 =====================

def _save_scan_result(strategy, scan_date, targets, top_industry="", top_code="", is_troublemaker=False):
    """保存策略扫描结果"""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO scan_result
                (scan_date, strategy, top_industry, top_code, is_troublemaker, targets)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (scan_date, strategy, top_industry, top_code,
                  1 if is_troublemaker else 0, json.dumps(targets, ensure_ascii=False)))


def save_scan_result(strategy, scan_date, targets, top_industry="", top_code="", is_troublemaker=False):
    _safe_call(_save_scan_result, strategy, scan_date, targets, top_industry, top_code, is_troublemaker)


def _get_latest_scan(strategy):
    """获取最新扫描结果"""
    with get_conn() as conn:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute("""
                SELECT * FROM scan_result
                WHERE strategy = %s ORDER BY scan_date DESC LIMIT 1
            """, (strategy,))
            row = cur.fetchone()
            if row and row.get("targets"):
                row["targets"] = json.loads(row["targets"])
            return row


def get_latest_scan(strategy):
    return _safe_call(_get_latest_scan, strategy)


# ===================== 委托追踪 =====================

def _upsert_order(entrust_no, code, action, price, amount, status="submitted", strategy_name=""):
    """插入或更新委托记录"""
    today = time.strftime("%Y-%m-%d")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO order_track
                (entrust_no, trade_date, strategy, code, action, price, amount, status, submit_time)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE status = VALUES(status)
            """, (entrust_no, today, strategy_name, code, action, price, amount,
                  status, time.strftime("%Y-%m-%d %H:%M:%S")))


def upsert_order(entrust_no, code, action, price, amount, status="submitted", strategy_name=""):
    _safe_call(_upsert_order, entrust_no, code, action, price, amount, status, strategy_name)


def _update_order_status(entrust_no, status):
    """更新委托状态"""
    today = time.strftime("%Y-%m-%d")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE order_track SET status = %s WHERE entrust_no = %s AND trade_date = %s",
                (status, entrust_no, today)
            )


def update_order_status(entrust_no, status):
    _safe_call(_update_order_status, entrust_no, status)
