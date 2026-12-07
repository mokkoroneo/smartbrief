package jp.smartbrief.billing.catalog.repository;

import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.r2dbc.repository.R2dbcRepository;
import org.springframework.stereotype.Repository;

import jp.smartbrief.billing.catalog.domain.UserBookHistory;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Repository
public interface UserBookHistoryRepository extends R2dbcRepository<UserBookHistory, Long> {

    @Query("""
            SELECT id, user_id, book_id, book_title, author_name, viewed_at
            FROM (
                SELECT id, user_id, book_id, book_title, author_name, viewed_at,
                       ROW_NUMBER() OVER (
                           PARTITION BY book_id
                           ORDER BY viewed_at DESC, id DESC
                       ) AS row_num
                FROM user_book_history
                WHERE user_id = :userId
                  AND book_id IS NOT NULL
            ) AS ranked_history
            WHERE row_num = 1
            ORDER BY viewed_at DESC, id DESC
            LIMIT 100
            """)
    Flux<UserBookHistory> findHistoryByUserId(Long userId);

    @Query("""
            SELECT w.work_id
            FROM user_book_history h
            JOIN aozora_db.works w ON w.work_id = h.book_id
            LEFT JOIN aozora_db.work_listing_state listing ON listing.work_id = w.work_id
            WHERE """ + WorkRepository.VISIBLE + """

            GROUP BY w.work_id
            ORDER BY COUNT(*) DESC
            LIMIT 10
            """)
    Flux<Integer> findTopBookIds();

    Mono<UserBookHistory> findFirstByUserIdAndBookIdOrderByViewedAtDesc(Long userId, Integer bookId);
}
