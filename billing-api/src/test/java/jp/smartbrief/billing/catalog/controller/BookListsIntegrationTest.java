package jp.smartbrief.billing.catalog.controller;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Collections;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.TestPropertySource;

import jp.smartbrief.billing.catalog.dto.BookResponse;
import jp.smartbrief.billing.catalog.domain.UserBookHistory;
import jp.smartbrief.billing.catalog.repository.UserBookHistoryRepository;
import jp.smartbrief.billing.identity.domain.User;

@SpringBootTest
@TestPropertySource(properties = {
    "SPRING_R2DBC_URL=r2dbc:mysql://${TEST_MYSQL_HOST:mysql_server}:3306/smartbrief_test_db",
    "SPRING_R2DBC_USERNAME=root",
    "SPRING_R2DBC_PASSWORD=${TEST_MYSQL_PASSWORD}",
    "AOZORA_R2DBC_URL=r2dbc:mysql://${TEST_MYSQL_HOST:mysql_server}:3306/smartbrief_test_db",
    "AOZORA_R2DBC_USERNAME=root",
    "AOZORA_R2DBC_PASSWORD=${TEST_MYSQL_PASSWORD}",
    "JWT_SECRET_KEY=dGVzdC1zZWNyZXQta2V5LWZvci10ZXN0aW5nLXB1cnBvc2Utb25seQ==",
    "JWT_EXPIRATION=3600000",
    "STRIPE_API_KEY=test-stripe-api-key-for-testing-only",
    "stripe.api.key=test-stripe-api-key-for-testing-only",
    "STRIPE_PRICE_ID=price_test_dummy_for_testing",
    "STRIPE_WEBHOOK_SECRET=whsec_test_secret_for_integration_test"
})
class BookListsIntegrationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final User USER = User.builder().id(94001L).planType(User.Plan.FREE.name()).build();

    @Autowired
    private DatabaseClient databaseClient;

    @Autowired
    private BookController bookController;
    @Autowired
    private UserBookHistoryRepository historyRepository;

    @BeforeAll
    static void createWorksTable(@Autowired DatabaseClient databaseClient) {
        databaseClient.sql("CREATE DATABASE IF NOT EXISTS aozora_db").then()
                .then(databaseClient.sql("CREATE TABLE IF NOT EXISTS aozora_db.works LIKE works").then())
                .block(TIMEOUT);
    }

    @BeforeEach
    void insertWorks() {
        bookController.initCaches();
        execute("""
                INSERT INTO aozora_db.works (work_id, title)
                VALUES (94001, 'One'), (94002, 'Two'), (94003, 'Three')
                """);
    }

    @AfterEach
    void deleteFixtures() {
        execute("DELETE FROM user_book_history WHERE user_id = 94001");
        execute("DELETE FROM user_favorites WHERE user_id = 94001");
        execute("DELETE FROM aozora_db.work_listing_state WHERE work_id IN (94001, 94002, 94003)");
        execute("DELETE FROM aozora_db.work_groups WHERE group_id IN (94001, 94003)");
        execute("DELETE FROM aozora_db.aozora_catalog_meta WHERE work_id = 94002");
        execute("DELETE FROM aozora_db.works WHERE work_id IN (94001, 94002, 94003, 94004)");
        execute("DELETE FROM aozora_db.work_listing_state WHERE work_id IN (94103, 94105, 94151)");
        execute("DELETE FROM aozora_db.works WHERE work_id BETWEEN 94101 AND 94152");
    }

    @Test
    void historyReturnsOnlyTheLatestViewPerBookAndSkipsMissingWorks() {
        execute("""
                INSERT INTO user_book_history (user_id, book_id, book_title, viewed_at) VALUES
                    (94001, 94003, 'Oldest work', '2026-01-01 00:00:00'),
                    (94001, 94001, 'Earlier row at same time', '2026-01-05 00:00:00'),
                    (94001, 94002, 'Other work at same time', '2026-01-05 00:00:00'),
                    (94001, 94004, 'Missing work', '2026-01-04 00:00:00'),
                    (94001, 94001, 'Latest row', '2026-01-05 00:00:00'),
                    (94001, 94001, 'Older timestamp despite higher id', '2026-01-02 00:00:00')
                """);

        var history = historyRepository.findHistoryByUserId(USER.getId()).collectList().block(TIMEOUT);
        assertThat(history).extracting(UserBookHistory::getBookTitle)
                .containsExactly("Latest row", "Other work at same time", "Missing work", "Oldest work");

        var response = bookController.getHistory(USER).block(TIMEOUT);

        assertThat(response.getBody()).extracting(BookResponse::getId)
                .containsExactly(94001, 94002, 94003);
    }

    @Test
    void historyDeduplicatesBeforeApplyingTheLimit() {
        execute("""
                INSERT INTO user_book_history (user_id, book_id, viewed_at) VALUES
                    (94001, 94002, '2026-01-01 00:00:00')
                """);
        var recentViews = Collections.nCopies(101, "(94001, 94001, '2026-01-02 00:00:00')");
        execute("INSERT INTO user_book_history (user_id, book_id, viewed_at) VALUES "
                + String.join(", ", recentViews));

        var response = bookController.getHistory(USER).block(TIMEOUT);

        assertThat(response.getBody()).extracting(BookResponse::getId)
                .containsExactly(94001, 94002);
    }

    @Test
    void favoritesPreserveDescendingCreationOrder() {
        execute("""
                INSERT INTO user_favorites (user_id, book_id, created_at) VALUES
                    (94001, 94001, '2026-01-01 00:00:00'),
                    (94001, 94002, '2026-01-03 00:00:00'),
                    (94001, 94003, '2026-01-02 00:00:00')
                """);

        var response = bookController.getFavorites(USER).block(TIMEOUT);

        assertThat(response.getBody()).extracting(BookResponse::getId)
                .containsExactly(94002, 94003, 94001);
    }

    @Test
    void hybridCatalogKeepsEditionDetailsAndEpisodeSummariesWhilePagingOnlyVisibleCards() {
        execute("""
                UPDATE aozora_db.works SET title = 'Bundled', full_text = 'Series opening' WHERE work_id = 94001
                """);
        execute("""
                UPDATE aozora_db.works
                SET title = 'Bundled alternate', body_text = 'Alternate text', aozora_url = 'https://example.test/alt',
                    summary_300 = 'Source summary', catchphrase = '　'
                WHERE work_id = 94002
                """);
        execute("""
                UPDATE aozora_db.works
                SET title = 'Bundled second', catchphrase = 'Representative tagline' WHERE work_id = 94003
                """);
        execute("INSERT INTO aozora_db.works (work_id, title) VALUES (94004, 'Bundled review')");
        execute("""
                INSERT INTO aozora_db.work_groups
                    (group_id, group_type, display_title, canonical_work_id, parent_group_id,
                     summary_300_source_work_id, catchphrase_source_work_id)
                VALUES (94001, 'series', 'Bundled', 94001, NULL, NULL, NULL),
                       (94003, 'edition', 'Bundled second', 94003, 94001, 94002, 94002)
                """);
        execute("""
                INSERT INTO aozora_db.work_group_members (group_id, work_id, member_role, sort_order, episode_label)
                VALUES (94001, 94003, 'episode', 2, 'Second episode'),
                       (94001, 94001, 'primary', 1, 'First episode'),
                       (94003, 94003, 'primary', 1, NULL),
                       (94003, 94002, 'alt_edition', 2, NULL)
                """);
        execute("""
                INSERT INTO aozora_db.work_listing_state (work_id, listing_policy, edition_group_id, series_group_id)
                VALUES (94001, 'show_in_list', NULL, 94001),
                       (94002, 'hide_alt_edition', 94003, 94001),
                       (94003, 'under_series_parent', 94003, 94001)
                """);
        execute("""
                INSERT INTO aozora_db.aozora_catalog_meta (work_id, title, orthography, translator)
                VALUES (94002, 'Bundled alternate', '旧字旧仮名', 'Translator')
                """);

        var firstPage = bookController.search("Bundled", null, 1, 0, null, USER).block(TIMEOUT);
        var secondPage = bookController.search("Bundled", null, 1, 1, null, USER).block(TIMEOUT);
        var sortedPage = bookController.search("Bundled", null, 10, 0, "length_desc", USER).block(TIMEOUT);
        var episodeSearch = bookController.search("Second episode", null, 10, 0, null, USER).block(TIMEOUT);
        assertThat(firstPage.getHeaders().getFirst("X-Total-Count")).isEqualTo("2");
        assertThat(secondPage.getHeaders().getFirst("X-Total-Count")).isEqualTo("2");
        assertThat(sortedPage.getHeaders().getFirst("X-Total-Count")).isEqualTo("1");
        assertThat(firstPage.getBody()).extracting(BookResponse::getId).containsExactly(94001);
        assertThat(secondPage.getBody()).extracting(BookResponse::getId).containsExactly(94004);
        assertThat(sortedPage.getBody()).extracting(BookResponse::getId).containsExactly(94001);
        assertThat(episodeSearch.getBody()).extracting(BookResponse::getId).containsExactly(94001);

        var premium = User.builder().id(94001L).planType(User.Plan.PREMIUM.name())
                .subscriptionExpiresAt(LocalDateTime.now().plusDays(1)).build();
        var alternate = bookController.getBookDetail(94002, premium).block(TIMEOUT).getBody();
        assertThat(alternate.getEdition().alternateEdition()).isTrue();
        assertThat(alternate.getEdition().representativeWorkId()).isEqualTo(94003);
        assertThat(alternate.getEdition().editions()).extracting(BookResponse.EditionMember::workId)
                .containsExactly(94003, 94002);
        assertThat(alternate.getEdition().editions().getLast().orthography()).isEqualTo("旧字旧仮名");
        assertThat(alternate.getEdition().editions().getLast().translator()).isEqualTo("Translator");
        assertThat(alternate.getAozoraUrl()).isEqualTo("https://example.test/alt");
        assertThat(alternate.getBodyText()).isEqualTo("Alternate text");
        assertThat(alternate.getSummary300()).isEqualTo("Source summary");
        assertThat(alternate.getCatchphrase()).isEqualTo("Representative tagline");
        assertThat(alternate.getSeries().episodes()).extracting(BookResponse.SeriesEpisode::workId)
                .containsExactly(94001, 94003);
        assertThat(alternate.getSeries().episodes().getLast().hasSummary()).isTrue();

        var secondEpisode = bookController.getBookDetail(94003, premium).block(TIMEOUT).getBody();
        assertThat(secondEpisode.getEdition().alternateEdition()).isFalse();
        assertThat(secondEpisode.getSeries()).isEqualTo(alternate.getSeries());

        execute("INSERT INTO user_book_history (user_id, book_id) VALUES (94001, 94001), (94001, 94002), (94001, 94002)");
        execute("INSERT INTO user_favorites (user_id, book_id) VALUES (94001, 94002), (94001, 94003)");
        assertThat(bookController.getRanking(USER).block(TIMEOUT).getBody())
                .extracting(BookResponse::getId).contains(94001).doesNotContain(94002, 94003);
        assertThat(bookController.getHistory(USER).block(TIMEOUT).getBody())
                .extracting(BookResponse::getId).contains(94001, 94002, 94003);
        assertThat(bookController.getFavorites(USER).block(TIMEOUT).getBody())
                .extracting(BookResponse::getId).containsExactlyInAnyOrder(94002, 94003);
    }

    @Test
    void rankingFillsTenFromLaterCandidatesAfterExcludingHiddenEpisodesAndMissingWorks() {
        // Ranking counts views across all users in the shared test database.
        execute("DELETE FROM user_book_history");
        String historyValues = IntStream.rangeClosed(0, 51)
                .map(index -> 94152 - index)
                .mapToObj(bookId -> "(94001, " + bookId + ")")
                .collect(Collectors.joining(", "));
        execute("INSERT INTO user_book_history (user_id, book_id) VALUES " + historyValues + ", (94001, 94110)");
        execute("""
                INSERT INTO aozora_db.works (work_id, title) VALUES
                    (94101, 'One'), (94102, 'Two'), (94103, 'Hidden edition'),
                    (94105, 'Hidden episode'), (94106, 'Six'), (94107, 'Seven'), (94108, 'Eight'),
                    (94109, 'Nine'), (94110, 'Ten'), (94111, 'Eleven'), (94112, 'Twelve'),
                    (94151, 'First in the next batch'), (94152, 'Second in the next batch')
                """);
        execute("""
                INSERT INTO aozora_db.work_listing_state (work_id, listing_policy) VALUES
                    (94103, 'hide_alt_edition'), (94105, 'under_series_parent'), (94151, 'show_in_list')
                """);

        assertThat(historyRepository.findRankingCandidateIds(6, 0).collectList().block(TIMEOUT))
                .containsExactly(94110, 94101, 94102, 94103, 94104, 94105);
        assertThat(historyRepository.findRankingCandidateIds(50, 50).collectList().block(TIMEOUT))
                .containsExactly(94151, 94152);

        var response = bookController.getRanking(null).block(TIMEOUT);
        assertThat(response.getBody()).extracting(BookResponse::getId)
                .containsExactly(94110, 94101, 94102, 94106, 94107, 94108, 94109, 94111, 94112, 94151);
    }

    private void execute(String sql) {
        databaseClient.sql(sql).fetch().rowsUpdated().block(TIMEOUT);
    }
}
