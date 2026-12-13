package jp.smartbrief.billing.catalog.repository;

import java.util.List;

import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;

import jp.smartbrief.billing.catalog.domain.Work;
import jp.smartbrief.billing.catalog.dto.BookResponse.EditionMember;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

public interface WorkRepository extends ReactiveCrudRepository<Work, Integer> {

    String FROM_LISTING = """
             FROM aozora_db.works w
             LEFT JOIN aozora_db.work_listing_state listing ON listing.work_id = w.work_id
            """;
    String TRANSLATION_PUBLISHED = """
            (COALESCE(w.category, '') <> 'TRANSLATION' OR (
                listing.listing_policy = 'show_in_list' AND w.is_hq = 1 AND w.body_text_len > 0
            ))
            """;
    String VISIBLE = "(listing.work_id IS NULL OR listing.listing_policy = 'show_in_list') AND "
            + TRANSLATION_PUBLISHED;
    String EDITION_GROUP = """
             LEFT JOIN aozora_db.work_groups edition ON edition.group_id = listing.edition_group_id
            """;
    String EDITION_SOURCES = """
             LEFT JOIN aozora_db.works representative ON representative.work_id = edition.canonical_work_id
             LEFT JOIN aozora_db.works s300 ON s300.work_id = edition.summary_300_source_work_id
             LEFT JOIN aozora_db.works hq ON hq.work_id = edition.summary_hq_source_work_id
             LEFT JOIN aozora_db.works phrase ON phrase.work_id = edition.catchphrase_source_work_id
             LEFT JOIN aozora_db.works insight ON insight.work_id = edition.insight_source_work_id
            """;
    String NONBLANK = " NOT REGEXP '^[[:space:]　]*$'";
    String RESOLVED_HQ = "CASE WHEN hq.summary_hq" + NONBLANK
            + " THEN hq.summary_hq WHEN representative.work_id IS NOT NULL THEN representative.summary_hq ELSE w.summary_hq END";

    String LIST_COLUMNS = """
            w.work_id, w.title, w.author_name, w.image_url, w.aozora_url,
            w.genre_tag, w.category, w.original_title, w.summary_short, w.summary_long,
            """
            + "CASE WHEN s300.summary_300" + NONBLANK
            + " THEN s300.summary_300 WHEN representative.work_id IS NOT NULL THEN representative.summary_300 ELSE w.summary_300 END AS summary_300, "
            + RESOLVED_HQ + " AS summary_hq, "
            + "CASE WHEN hq.summary_hq" + NONBLANK
            + " THEN hq.is_hq WHEN representative.work_id IS NOT NULL THEN representative.is_hq ELSE w.is_hq END AS resolved_hq, "
            + "CASE WHEN phrase.catchphrase" + NONBLANK
            + " THEN phrase.catchphrase WHEN representative.work_id IS NOT NULL THEN representative.catchphrase ELSE w.catchphrase END AS catchphrase, "
            + "CASE WHEN insight.insight" + NONBLANK
            + " THEN insight.insight WHEN representative.work_id IS NOT NULL THEN representative.insight ELSE w.insight END AS insight ";
    String LIST_QUERY = "SELECT " + LIST_COLUMNS + FROM_LISTING + EDITION_GROUP + EDITION_SOURCES;
    String KEYWORD = """
              AND (w.title LIKE :keyword OR w.author_name LIKE :keyword OR EXISTS (
                  SELECT 1
                  FROM aozora_db.work_group_members m
                  JOIN aozora_db.works member_work ON member_work.work_id = m.work_id
                  LEFT JOIN aozora_db.aozora_catalog_meta meta ON meta.work_id = m.work_id
                  WHERE m.group_id = COALESCE(listing.series_group_id, listing.edition_group_id)
                    AND (member_work.title LIKE :keyword OR member_work.author_name LIKE :keyword
                         OR meta.subtitle LIKE :keyword OR m.episode_label LIKE :keyword)
              ))
            """;
    String GENRE = " AND w.genre_tag LIKE :genre";
    String CATEGORY = " AND w.category = :category";
    String OVERSEAS = " AND w.category IN ('Gutenberg', 'TRANSLATION')";
    String HAS_TEXT_LENGTH = "(COALESCE(w.full_text_len, 0) > 0 OR COALESCE(w.body_text_len, 0) > 0)";
    String ORDER_BY_TEXT_LENGTH = " ORDER BY COALESCE(NULLIF(w.full_text_len, 0), NULLIF(w.body_text_len, 0), 0) DESC, w.work_id ASC";
    String PAGE = " LIMIT :limit OFFSET :offset";
    String COUNT_VISIBLE = "SELECT COUNT(*)" + FROM_LISTING + " WHERE " + VISIBLE;
    String LIST_VISIBLE = LIST_QUERY + " WHERE " + VISIBLE;

    default Flux<Work> findAllByIdIn(List<Integer> ids) {
        return ids.isEmpty() ? Flux.empty() : findListWorksByIds(ids);
    }

    // Personal lists retain the saved work IDs, including alternate editions and episodes.
    @Query(LIST_QUERY + " WHERE w.work_id IN (:ids) AND " + TRANSLATION_PUBLISHED)
    Flux<Work> findListWorksByIds(List<Integer> ids);

    @Query(LIST_VISIBLE + " AND w.work_id IN (:ids)")
    Flux<Work> findVisibleWorksByIds(List<Integer> ids);

    @Query(LIST_VISIBLE + " AND w.category = 'TRANSLATION' AND w.title = :title ORDER BY w.work_id ASC LIMIT :limit")
    Flux<Work> findVisibleTranslationsByExactTitle(String title, int limit);

    @Query(LIST_VISIBLE + KEYWORD + " ORDER BY w.work_id ASC" + PAGE)
    Flux<Work> searchByKeyword(String keyword, int limit, int offset);

    @Query(LIST_VISIBLE + KEYWORD + " AND " + HAS_TEXT_LENGTH + ORDER_BY_TEXT_LENGTH + PAGE)
    Flux<Work> searchByKeywordOrderByLength(String keyword, int limit, int offset);

    @Query(COUNT_VISIBLE + KEYWORD + " AND (NOT :lengthDesc OR " + HAS_TEXT_LENGTH + ")")
    Mono<Long> countByKeyword(String keyword, boolean lengthDesc);

    @Query(LIST_VISIBLE + GENRE + " ORDER BY w.work_id ASC" + PAGE)
    Flux<Work> findByGenreTagContaining(String genre, int limit, int offset);

    @Query(LIST_VISIBLE + GENRE + " AND " + HAS_TEXT_LENGTH + ORDER_BY_TEXT_LENGTH + PAGE)
    Flux<Work> findByGenreTagContainingOrderByLength(String genre, int limit, int offset);

    @Query(COUNT_VISIBLE + GENRE + " AND (NOT :lengthDesc OR " + HAS_TEXT_LENGTH + ")")
    Mono<Long> countByGenre(String genre, boolean lengthDesc);

    @Query(LIST_VISIBLE + KEYWORD + " ORDER BY w.work_id ASC LIMIT 10")
    Flux<Work> suggestByKeyword(String keyword);

    @Query("SELECT w.author_name" + FROM_LISTING + " WHERE " + VISIBLE
            + " GROUP BY w.author_name ORDER BY COUNT(*) DESC LIMIT 20")
    Flux<String> findTopAuthors();

    @Query("SELECT w.author_name" + FROM_LISTING + " WHERE " + VISIBLE
            + " GROUP BY w.author_name ORDER BY COUNT(*) DESC")
    Flux<String> findAllAuthors();

    @Query("SELECT w.genre_tag" + FROM_LISTING + " WHERE " + VISIBLE + " AND w.genre_tag IS NOT NULL")
    Flux<String> findAllGenreTags();

    @Query(LIST_VISIBLE + CATEGORY + " ORDER BY w.work_id DESC" + PAGE)
    Flux<Work> findByCategory(String category, int limit, int offset);

    @Query(LIST_VISIBLE + CATEGORY + " ORDER BY w.body_text_len DESC, w.work_id ASC" + PAGE)
    Flux<Work> findByCategoryOrderByLength(String category, int limit, int offset);

    @Query(COUNT_VISIBLE + CATEGORY)
    Mono<Long> countByCategory(String category);

    @Query(LIST_VISIBLE + OVERSEAS + " ORDER BY w.work_id DESC" + PAGE)
    Flux<Work> findOverseas(int limit, int offset);

    @Query(LIST_VISIBLE + OVERSEAS + " ORDER BY w.body_text_len DESC, w.work_id ASC" + PAGE)
    Flux<Work> findOverseasOrderByLength(int limit, int offset);

    @Query(COUNT_VISIBLE + OVERSEAS)
    Mono<Long> countOverseas();

    @Query(LIST_VISIBLE + " AND w.author_name NOT REGEXP '[ぁ-んァ-ン一-龥]'" + PAGE)
    Flux<Work> findByEnglishAuthor(int limit, int offset);

    @Override
    @Query("SELECT " + LIST_COLUMNS + """
            , w.body_text, edition.group_id AS edition_group_id,
              edition.canonical_work_id AS edition_work_id, series.group_id AS series_group_id,
              series.canonical_work_id AS series_work_id, series.display_title AS series_title
            """ + FROM_LISTING + EDITION_GROUP + EDITION_SOURCES + """
             LEFT JOIN aozora_db.work_groups series ON series.group_id = COALESCE(listing.series_group_id, edition.parent_group_id)
             WHERE w.work_id = :id AND
            """ + TRANSLATION_PUBLISHED)
    Mono<Work> findById(Integer id);

    @Query("""
            SELECT m.work_id, w.title, meta.subtitle, meta.orthography, meta.translator,
                   COALESCE(w.aozora_url, meta.card_url) AS aozora_url
            FROM aozora_db.work_group_members m
            JOIN aozora_db.works w ON w.work_id = m.work_id
            LEFT JOIN aozora_db.aozora_catalog_meta meta ON meta.work_id = m.work_id
            WHERE m.group_id = :groupId
            ORDER BY m.sort_order, m.work_id
            """)
    Flux<EditionMember> findEditionMembers(long groupId);

    @Query("""
            SELECT m.work_id, m.episode_label, w.title,
                   COALESCE(w.summary_300 NOT REGEXP '^[[:space:]　]*$'
                            OR w.summary_hq NOT REGEXP '^[[:space:]　]*$'
                            OR s300.summary_300 NOT REGEXP '^[[:space:]　]*$'
                            OR hq.summary_hq NOT REGEXP '^[[:space:]　]*$'
                            OR representative.summary_300 NOT REGEXP '^[[:space:]　]*$'
                            OR representative.summary_hq NOT REGEXP '^[[:space:]　]*$', FALSE) AS has_summary
            FROM aozora_db.work_group_members m
            JOIN aozora_db.works w ON w.work_id = m.work_id
            LEFT JOIN aozora_db.work_listing_state listing ON listing.work_id = w.work_id
            """ + EDITION_GROUP + EDITION_SOURCES + """
            WHERE m.group_id = :groupId
            ORDER BY m.sort_order, m.work_id
            """)
    Flux<EpisodeRow> findSeriesEpisodes(long groupId);

    record EpisodeRow(Integer workId, String episodeLabel, String title, int hasSummary) {}
}
