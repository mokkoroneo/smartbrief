-- Existing identities are preserved. A conflicting work_id fails the entire insert.
INSERT INTO classical_catalog.foreign_candidate
    (source,source_language,source_id,revision,original_title,author_name,
     manifest_sha256,original_sha256,original_chars,body_form,status,work_id)
WITH expected (source_id,revision,original_title,author_name,manifest_hex,original_hex,chars,form,state,work_id) AS (
    VALUES
    ROW('775472','9037941','La Sentinelle perdue - 1796','Émile Erckmann, Alexandre Chatrian',
        '200550b0535746b3c4d1b24333cd7b6000593fda27f15034970bca5aebcb3b96',
        '283e05e4556dff2ac99a23449a7fdb322298f57a0f13209fb305c883bd7e96ff',8297,'verse','ready',NULL),
    ROW('1843394','4908942','L’Étoile de bois','Marcel Schwob',
        '43aa04d08cf210264be7ca10ba3621d81c4933395801c6fd4a568ad62a5a32ee',
        'bbcdc2091eba5437e6c06be6f4060fb915bf71e8bad0030e0b84d20d5e718324',34300,'prose','ready',NULL),
    ROW('1837448','4908938','La Croisade des enfants','Marcel Schwob',
        '01fa0321c68f9d0875a417dd648c52b5d59f148262de2c389636846bd35e2a23',
        'b771f8abb91c7719f62226daefce284631a7c483e237766c0329c267e0d517cc',34290,'prose','complete',67143)
)
SELECT 'wikisource-fr','fr',e.source_id,e.revision,e.original_title,e.author_name,
       UNHEX(e.manifest_hex),UNHEX(e.original_hex),e.chars,e.form,e.state,e.work_id
FROM expected e
WHERE NOT EXISTS (
    SELECT 1 FROM classical_catalog.foreign_candidate c
    WHERE c.source = 'wikisource-fr' AND c.source_language = 'fr'
      AND c.source_id = e.source_id COLLATE utf8mb4_bin
      AND c.revision = e.revision COLLATE utf8mb4_bin
)
ORDER BY e.work_id IS NOT NULL, e.chars;
