-- =====================================================
-- TDX Auto Trading System — MySQL 初始化脚本
-- 执行方式：mysql -u root -p < init_db.sql
-- =====================================================

CREATE DATABASE IF NOT EXISTS tdx_trading
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE tdx_trading;

-- 1. 交易记录（永久保留，替代 trade_log.json 的 7 天滚动）
CREATE TABLE IF NOT EXISTS trade_log (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY,
    trade_time     DATETIME      NOT NULL,
    strategy       VARCHAR(50)   NOT NULL DEFAULT '',
    action         VARCHAR(10)   NOT NULL COMMENT 'buy / sell',
    code           VARCHAR(10)   NOT NULL,
    price          DECIMAL(10,4) NOT NULL,
    amount         INT           NOT NULL,
    reason         VARCHAR(200)  DEFAULT '',
    accepted       TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '委托是否被接受',
    entrust_no     VARCHAR(50)   DEFAULT '' COMMENT '委托编号',
    total_asset    DECIMAL(14,2) DEFAULT 0,
    available_cash DECIMAL(14,2) DEFAULT 0,
    position_count INT           DEFAULT 0,
    INDEX idx_time (trade_time),
    INDEX idx_code (code),
    INDEX idx_strategy_time (strategy, trade_time)
) ENGINE=InnoDB;

-- 2. 每日账户快照（收盘后写入，每日每策略一条）
CREATE TABLE IF NOT EXISTS account_snapshot (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY,
    snap_date      DATE          NOT NULL,
    strategy       VARCHAR(50)   NOT NULL DEFAULT '',
    total_asset    DECIMAL(14,2) NOT NULL,
    available_cash DECIMAL(14,2) NOT NULL,
    position_count INT           NOT NULL DEFAULT 0,
    day_pnl        DECIMAL(14,2) DEFAULT 0  COMMENT '当日盈亏',
    day_pnl_pct    DECIMAL(8,4)  DEFAULT 0  COMMENT '当日盈亏 %',
    created_at     DATETIME      DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_date_strategy (snap_date, strategy)
) ENGINE=InnoDB;

-- 3. 持仓快照（与 account_snapshot 对应，每日每只股票一条）
CREATE TABLE IF NOT EXISTS position_snapshot (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY,
    snap_date      DATE          NOT NULL,
    strategy       VARCHAR(50)   NOT NULL DEFAULT '',
    code           VARCHAR(10)   NOT NULL,
    name           VARCHAR(20)   DEFAULT '',
    amount         INT           NOT NULL,
    sellable       INT           DEFAULT 0,
    avg_price      DECIMAL(10,4) DEFAULT 0,
    market_value   DECIMAL(14,2) DEFAULT 0,
    profit         DECIMAL(14,2) DEFAULT 0,
    profit_pct     DECIMAL(8,4)  DEFAULT 0,
    INDEX idx_date (snap_date),
    INDEX idx_code_date (code, snap_date)
) ENGINE=InnoDB;

-- 4. 盘后日 K 线（增量写入，ON DUPLICATE KEY UPDATE 幂等）
CREATE TABLE IF NOT EXISTS daily_kline (
    id         BIGINT AUTO_INCREMENT PRIMARY KEY,
    code       VARCHAR(10)   NOT NULL,
    trade_date DATE          NOT NULL,
    open       DECIMAL(10,4) DEFAULT 0,
    high       DECIMAL(10,4) DEFAULT 0,
    low        DECIMAL(10,4) DEFAULT 0,
    close      DECIMAL(10,4) DEFAULT 0,
    volume     BIGINT        DEFAULT 0,
    amount     DECIMAL(16,2) DEFAULT 0  COMMENT '成交额',
    pre_close  DECIMAL(10,4) DEFAULT 0,
    UNIQUE KEY uk_code_date (code, trade_date),
    INDEX idx_date (trade_date)
) ENGINE=InnoDB;

-- 4.1 基础财务快照（按补库日期保留一份）
CREATE TABLE IF NOT EXISTS stock_basic_snapshot (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    snapshot_date DATE         NOT NULL,
    code          VARCHAR(10)  NOT NULL,
    name          VARCHAR(40)  DEFAULT '',
    listing_date  DATE         DEFAULT NULL,
    is_st         TINYINT(1)   DEFAULT 0,
    total_shares  DECIMAL(20,4) DEFAULT 0,
    float_shares  DECIMAL(20,4) DEFAULT 0,
    roe           DECIMAL(12,6) DEFAULT 0,
    roa           DECIMAL(12,6) DEFAULT 0,
    fields_json   JSON         NOT NULL,
    created_at    DATETIME     DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_snapshot_code (snapshot_date, code),
    INDEX idx_basic_code (code)
) ENGINE=InnoDB;

-- 4.2 专业财务报表（按报告期存储）
CREATE TABLE IF NOT EXISTS financial_report (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    code          VARCHAR(10) NOT NULL,
    report_date   DATE        NOT NULL,
    announce_date DATE        DEFAULT NULL,
    report_type   VARCHAR(20) NOT NULL DEFAULT '',
    fields_json   JSON        NOT NULL,
    created_at    DATETIME    DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME    DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_code_report_announce (code, report_date, announce_date, report_type),
    INDEX idx_financial_report_date (report_date)
) ENGINE=InnoDB;

-- 4.3 股本结构快照
CREATE TABLE IF NOT EXISTS share_structure (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    code        VARCHAR(10) NOT NULL,
    query_date  DATE        NOT NULL,
    fields_json JSON        NOT NULL,
    created_at  DATETIME    DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME    DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_code_query_date (code, query_date),
    INDEX idx_share_query_date (query_date)
) ENGINE=InnoDB;

-- 5. 策略扫描结果（搅屎棍目标 / 炸板候选）
CREATE TABLE IF NOT EXISTS scan_result (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    scan_date       DATE        NOT NULL,
    strategy        VARCHAR(50) NOT NULL,
    top_industry    VARCHAR(50) DEFAULT '',
    top_code        VARCHAR(20) DEFAULT '',
    is_troublemaker TINYINT(1)  DEFAULT 0,
    targets         JSON        NOT NULL COMMENT '目标列表 JSON',
    created_at      DATETIME    DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_strategy_date (strategy, scan_date)
) ENGINE=InnoDB;

-- 6. 委托追踪（替代 account_state.json 中的 pending_orders）
CREATE TABLE IF NOT EXISTS order_track (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    entrust_no  VARCHAR(50) NOT NULL,
    trade_date  DATE        NOT NULL,
    strategy    VARCHAR(50) DEFAULT '',
    code        VARCHAR(10) NOT NULL,
    action      VARCHAR(10) NOT NULL,
    price       DECIMAL(10,4) NOT NULL,
    amount      INT         NOT NULL,
    status      VARCHAR(20) NOT NULL DEFAULT 'submitted' COMMENT 'submitted / filled / canceled / timeout',
    submit_time DATETIME    NOT NULL,
    update_time DATETIME    DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_entrust (entrust_no, trade_date),
    INDEX idx_status (status),
    INDEX idx_date_code (trade_date, code)
) ENGINE=InnoDB;
