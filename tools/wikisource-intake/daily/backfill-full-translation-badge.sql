UPDATE aozora_db.works AS w
JOIN aozora_db.work_listing_state AS l ON l.work_id = w.work_id
JOIN classical_catalog.work_source AS s ON s.work_id = w.work_id
SET w.catchphrase = CONCAT('【完訳】 ', w.catchphrase)
WHERE (w.work_id, s.source, s.source_id, s.revision) IN (
    (67141, 'wikisource-de', '153990', '2365387'),
    (67142, 'wikisource-ru', '566149', '5689599'),
    (67143, 'wikisource-fr', '1837448', '4908938'),
    (67144, 'wikisource-fr', '775472', '9037941')
)
  AND w.category = 'TRANSLATION'
  AND w.is_hq = 1
  AND w.body_text_len > 0
  AND l.listing_policy = 'show_in_list'
  AND w.catchphrase REGEXP '[^[:space:]　]'
  AND w.catchphrase NOT REGEXP '^[[:space:]　]*【[^】]+】';
