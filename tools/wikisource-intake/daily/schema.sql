CREATE TABLE IF NOT EXISTS classical_catalog.foreign_candidate (
    candidate_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    source VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
    source_language VARCHAR(16) COLLATE utf8mb4_bin NOT NULL,
    source_id VARCHAR(255) COLLATE utf8mb4_bin NOT NULL,
    revision VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
    original_title VARCHAR(255) NOT NULL,
    author_name VARCHAR(255) NOT NULL,
    manifest_sha256 BINARY(32) NOT NULL,
    original_sha256 BINARY(32) NOT NULL,
    original_chars INT UNSIGNED NOT NULL,
    body_form ENUM('prose','verse') NOT NULL,
    status ENUM('collected','quarantined','ready','assigned','complete','failed') NOT NULL,
    work_id INT NULL,
    PRIMARY KEY (candidate_id),
    UNIQUE KEY uq_foreign_identity (source, source_language, source_id, revision),
    UNIQUE KEY uq_foreign_work (work_id),
    KEY ix_foreign_ready (source_language, status, work_id, candidate_id),
    CONSTRAINT ck_foreign_identity CHECK (
        source_language IN ('fr','de','ru') AND source = CONCAT('wikisource-', source_language)
        AND REGEXP_LIKE(source_id,'^[1-9][0-9]*$','c')
        AND REGEXP_LIKE(revision,'^[1-9][0-9]*$','c')
        AND LENGTH(source) = LENGTH(RTRIM(source))
        AND LENGTH(source_language) = LENGTH(RTRIM(source_language))
        AND LENGTH(source_id) = LENGTH(RTRIM(source_id))
        AND LENGTH(revision) = LENGTH(RTRIM(revision))
    ),
    CONSTRAINT ck_foreign_candidate_work CHECK (
        (work_id IS NULL OR work_id > 0)
        AND (status <> 'complete' OR work_id IS NOT NULL)
        AND (status IN ('assigned','complete','failed') OR work_id IS NULL)
    ),
    CONSTRAINT ck_foreign_ready_length CHECK (
        status NOT IN ('ready','assigned','complete') OR original_chars BETWEEN 1 AND 54999
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS classical_catalog.foreign_daily_slot (
    slot_date DATE NOT NULL,
    priority_language VARCHAR(16) COLLATE utf8mb4_bin NOT NULL,
    candidate_id BIGINT UNSIGNED NULL,
    work_id INT NULL,
    lease_owner BINARY(16) NULL,
    lease_until DATETIME(6) NULL COMMENT 'UTC',
    stage ENUM('allocate','noop','archive','register','translate','translating',
               'translate_unknown','validate','publish','index','indexing','search',
               'notify','notifying','complete','failed') NOT NULL,
    attempt TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT 'Confirmed runner runs or reserved dispatch',
    last_error VARCHAR(255) NULL,
    index_pending BOOLEAN NOT NULL DEFAULT FALSE,
    notification ENUM('pending','failed','sent') NOT NULL DEFAULT 'pending',
    runner_output MEDIUMBLOB NULL,
    PRIMARY KEY (slot_date),
    UNIQUE KEY uq_daily_candidate (candidate_id),
    UNIQUE KEY uq_daily_work (work_id),
    CONSTRAINT fk_daily_candidate FOREIGN KEY (candidate_id)
        REFERENCES classical_catalog.foreign_candidate (candidate_id),
    CONSTRAINT ck_daily_language CHECK (priority_language IN ('fr','de','ru')),
    CONSTRAINT ck_daily_lease CHECK ((lease_owner IS NULL) = (lease_until IS NULL)),
    CONSTRAINT ck_daily_attempt CHECK (attempt <= 2),
    CONSTRAINT ck_daily_index_pending CHECK (index_pending IN (0,1)),
    CONSTRAINT ck_daily_candidate CHECK (
        (stage IN ('allocate','noop')) = (candidate_id IS NULL)
        AND (work_id IS NULL OR (candidate_id IS NOT NULL AND work_id > 0))
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
