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
            SELECT book_id
            FROM user_book_history
            WHERE book_id IS NOT NULL
            GROUP BY book_id
            ORDER BY COUNT(*) DESC, book_id ASC
            LIMIT :limit OFFSET :offset
            """)
    Flux<Integer> findRankingCandidateIds(int limit, int offset);

    Mono<UserBookHistory> findFirstByUserIdAndBookIdOrderByViewedAtDesc(Long userId, Integer bookId);
}
