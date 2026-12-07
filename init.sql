-- ==========================================
-- 1. データベースとユーザーの作成 (フェーズ1対応: 権限絞り込み)
-- ==========================================

-- データベース作成
CREATE DATABASE IF NOT EXISTS smartbrief_user_db;
CREATE DATABASE IF NOT EXISTS aozora_db;

-- ユーザー作成 & 権限付与
-- ★修正: ALL PRIVILEGES ではなく、アプリに必要な操作だけに絞っています
GRANT SELECT, INSERT, UPDATE, DELETE ON smartbrief_user_db.* TO 'smartbrief_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON aozora_db.* TO 'smartbrief_app'@'%';

FLUSH PRIVILEGES;

-- ==========================================
-- 2. ユーザー管理DB (smartbrief_user_db) のテーブル作成
-- ==========================================
USE smartbrief_user_db;

-- ユーザーテーブル
CREATE TABLE IF NOT EXISTS users (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(255) NOT NULL UNIQUE,
    password VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    
    -- 権限・プラン
    roles VARCHAR(255) NOT NULL DEFAULT 'ROLE_USER',
    plan_type VARCHAR(50) NOT NULL DEFAULT 'FREE',
    
    -- 外部連携ID
    line_user_id VARCHAR(255) UNIQUE DEFAULT NULL,
    stripe_customer_id VARCHAR(255) DEFAULT NULL,
    
    -- パスワードリセット用
    reset_password_token VARCHAR(255) DEFAULT NULL,
    reset_password_expires_at DATETIME DEFAULT NULL,
    
    -- メール認証用
    is_verified BOOLEAN DEFAULT FALSE,
    verification_token VARCHAR(255) DEFAULT NULL,
    
    -- 無料会員の日次閲覧カウンター
    daily_view_count INT NOT NULL DEFAULT 0,
    last_view_date DATE DEFAULT NULL,

    -- 期間・作成日
    subscription_expires_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 閲覧履歴テーブル
CREATE TABLE IF NOT EXISTS user_book_history (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    book_id INT NOT NULL,
    book_title VARCHAR(255),
    author_name VARCHAR(255),
    viewed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_user_view_date (user_id, viewed_at)
);

-- お気に入りテーブル
CREATE TABLE IF NOT EXISTS user_favorites (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    book_id INT NOT NULL,
    book_title VARCHAR(255),
    author_name VARCHAR(255),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_user_book (user_id, book_id)
);

-- Stripe Webhookの重複処理防止用テーブル
CREATE TABLE IF NOT EXISTS processed_stripe_events (
    event_id VARCHAR(255) PRIMARY KEY,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- ==========================================
-- 3. 青空文庫DB (aozora_db) のテーブル作成
-- ==========================================
USE aozora_db;

-- 作品テーブル
CREATE TABLE IF NOT EXISTS works (
    work_id INT PRIMARY KEY,
    title VARCHAR(255),
    author_name VARCHAR(255),
    aozora_url VARCHAR(255),
    
    -- 作品詳細・要約
    catchphrase VARCHAR(255),
    insight TEXT,
    summary_300 TEXT,
    summary_hq TEXT,
    is_hq BOOLEAN DEFAULT FALSE,
    genre_tag VARCHAR(255),

    -- 画像と翻訳用のカラム
    image_url VARCHAR(255),
    category VARCHAR(50),
    original_title VARCHAR(255),
    summary_short TEXT,
    summary_long TEXT,
    body_text LONGTEXT,
    
    full_text LONGTEXT
    
);

-- Bundled catalog tables
CREATE TABLE IF NOT EXISTS aozora_catalog_meta (
    work_id INT NOT NULL PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    subtitle VARCHAR(255),
    orthography VARCHAR(64),
    author_name VARCHAR(255),
    translator VARCHAR(255),
    card_url VARCHAR(255),
    imported_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_aozora_meta_orthography (orthography)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS work_groups (
    group_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    group_type ENUM('edition', 'series') NOT NULL,
    parent_group_id BIGINT,
    display_title VARCHAR(255) NOT NULL,
    author_name VARCHAR(255),
    canonical_work_id INT NOT NULL,
    summary_hq_source_work_id INT,
    summary_300_source_work_id INT,
    insight_source_work_id INT,
    catchphrase_source_work_id INT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    group_key VARCHAR(255),
    classification_status ENUM('auto', 'review', 'manual') NOT NULL DEFAULT 'auto',
    confidence DECIMAL(5,4),
    manual_override TINYINT NOT NULL DEFAULT 0,
    UNIQUE KEY uq_wg_group_key (group_key),
    KEY idx_wg_parent (parent_group_id),
    KEY idx_wg_canonical (canonical_work_id),
    CONSTRAINT fk_wg_parent FOREIGN KEY (parent_group_id) REFERENCES work_groups (group_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS work_group_members (
    group_id BIGINT NOT NULL,
    work_id INT NOT NULL,
    member_role ENUM('primary', 'alt_edition', 'episode') NOT NULL,
    sort_order INT NOT NULL DEFAULT 0,
    episode_label VARCHAR(255),
    PRIMARY KEY (group_id, work_id),
    KEY idx_wgm_work (work_id),
    CONSTRAINT fk_wgm_group FOREIGN KEY (group_id) REFERENCES work_groups (group_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS work_listing_state (
    work_id INT NOT NULL PRIMARY KEY,
    listing_policy ENUM('show_in_list', 'hide_alt_edition', 'under_series_parent') NOT NULL,
    primary_group_id BIGINT,
    edition_group_id BIGINT,
    series_group_id BIGINT,
    skip_summary_queue TINYINT(1) NOT NULL DEFAULT 0,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_wls_policy (listing_policy),
    KEY idx_wls_skip (skip_summary_queue)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
