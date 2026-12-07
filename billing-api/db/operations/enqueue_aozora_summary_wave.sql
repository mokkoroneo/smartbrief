-- Set @wave_work_ids to the selected Wave 2 or later work IDs as a JSON array in this session.
-- The selection order becomes the queue order. Preview the SELECT before approving the INSERT.
USE aozora_db;

INSERT INTO works_summary_hq_jobs (work_id, prompt_ver, model_name, selection_reason, priority)
SELECT w.work_id, 'aozora_std_v1.1', 'codex-cli/gpt-6.2-sol', 'wave_incomplete_standard', 50
FROM (
    SELECT candidates.work_id, MIN(candidates.wave_order) AS wave_order
    FROM JSON_TABLE(COALESCE(@wave_work_ids, JSON_ARRAY()), '$[*]'
        COLUMNS (wave_order FOR ORDINALITY, work_id INT PATH '$' ERROR ON ERROR)) candidates
    GROUP BY candidates.work_id
) wave
JOIN works w ON w.work_id = wave.work_id
LEFT JOIN work_listing_state listing ON listing.work_id = w.work_id
LEFT JOIN work_groups edition ON edition.group_id = listing.edition_group_id
LEFT JOIN works hq ON hq.work_id = edition.summary_hq_source_work_id
    AND hq.summary_hq NOT REGEXP '^[[:space:]　]*$'
LEFT JOIN works s300 ON s300.work_id = edition.summary_300_source_work_id
    AND s300.summary_300 NOT REGEXP '^[[:space:]　]*$'
LEFT JOIN works insight ON insight.work_id = edition.insight_source_work_id
    AND insight.insight NOT REGEXP '^[[:space:]　]*$'
LEFT JOIN works phrase ON phrase.work_id = edition.catchphrase_source_work_id
    AND phrase.catchphrase NOT REGEXP '^[[:space:]　]*$'
WHERE w.category = 'AOZORA'
  AND w.full_text_len > 0
  AND COALESCE(listing.skip_summary_queue, 0) = 0
  AND (
      COALESCE(hq.summary_hq, w.summary_hq) NOT REGEXP '^[[:space:]　]*$'
      AND IF(hq.work_id IS NULL, w.summary_hq_prompt_ver, hq.summary_hq_prompt_ver) = 'aozora_std_v1.1'
      AND COALESCE(s300.summary_300, w.summary_300) NOT REGEXP '^[[:space:]　]*$'
      AND IF(s300.work_id IS NULL, w.summary_300_prompt_ver, s300.summary_300_prompt_ver) = 'aozora_std_v1.1'
      AND COALESCE(insight.insight, w.insight) NOT REGEXP '^[[:space:]　]*$'
      AND IF(insight.work_id IS NULL, w.summary_hq_prompt_ver, insight.summary_hq_prompt_ver) = 'aozora_std_v1.1'
      AND COALESCE(phrase.catchphrase, w.catchphrase) NOT REGEXP '^[[:space:]　]*$'
      AND IF(phrase.work_id IS NULL, w.summary_hq_prompt_ver, phrase.summary_hq_prompt_ver) = 'aozora_std_v1.1'
  ) IS NOT TRUE
  AND NOT EXISTS (
      SELECT 1 FROM works_summary_hq_jobs queued
      WHERE queued.work_id = w.work_id AND queued.prompt_ver = 'aozora_std_v1.1'
  )
ORDER BY wave.wave_order
ON DUPLICATE KEY UPDATE id = works_summary_hq_jobs.id;
