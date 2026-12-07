package jp.smartbrief.billing.catalog.controller;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;

import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType; // ★必須
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import jp.smartbrief.billing.catalog.domain.UserFavorite;
import jp.smartbrief.billing.catalog.domain.Work;
import jp.smartbrief.billing.catalog.dto.BookResponse;
import jp.smartbrief.billing.catalog.repository.UserBookHistoryRepository;
import jp.smartbrief.billing.catalog.repository.UserFavoriteRepository;
import jp.smartbrief.billing.catalog.repository.WorkRepository;
import jp.smartbrief.billing.catalog.service.BookService;
import jp.smartbrief.billing.catalog.service.AISearchService;
import jp.smartbrief.billing.identity.domain.User;
import jp.smartbrief.billing.shared.dto.UserContext;

import jakarta.annotation.PostConstruct;
import lombok.RequiredArgsConstructor;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/**
 * 書籍 API コントローラー
 * * Cloudflareの圧縮競合を防ぐため、一覧APIはすべて ResponseEntity でラップし、
 * Content-Length を確定させてから送信します。
 */
@RestController
@RequestMapping("/api/v1/books")
@RequiredArgsConstructor
public class BookController {

    private static final Duration MASTER_CACHE_TTL = Duration.ofMinutes(30);
    private static final Duration RANKING_CACHE_TTL = Duration.ofMinutes(5);
    private static final int RANKING_LIMIT = 10;
    private static final int RANKING_BATCH_SIZE = 50;

    private final WorkRepository workRepository;
    private final UserBookHistoryRepository historyRepository;
    private final UserFavoriteRepository favoriteRepository;
    private final BookService bookService; 
    private final AISearchService aiSearchService;

    private Mono<List<String>> cachedTopAuthors;
    private Mono<List<String>> cachedAllAuthors;
    private Mono<List<String>> cachedGenres;
    private Mono<List<Work>> cachedRankingWorks;

    @PostConstruct
    void initCaches() {
        cachedTopAuthors = Mono.defer(() -> workRepository.findTopAuthors().collectList())
                .cache(v -> MASTER_CACHE_TTL, e -> Duration.ZERO, () -> Duration.ZERO);
        cachedAllAuthors = Mono.defer(() -> workRepository.findAllAuthors().collectList())
                .cache(v -> MASTER_CACHE_TTL, e -> Duration.ZERO, () -> Duration.ZERO);
        cachedGenres = Mono.defer(() -> workRepository.findAllGenreTags()
                .collectList()
                .map(allTagsList -> {
                    Map<String, Long> tagCounts = allTagsList.stream()
                            .filter(Objects::nonNull)
                            .flatMap(str -> Arrays.stream(str.split(",")))
                            .map(String::trim)
                            .filter(s -> !s.isEmpty())
                            .collect(Collectors.groupingBy(tag -> tag, Collectors.counting()));

                    return tagCounts.entrySet().stream()
                            .sorted(Map.Entry.<String, Long>comparingByValue().reversed())
                            .limit(40)
                            .map(Map.Entry::getKey)
                            .collect(Collectors.toList());
                }))
                .cache(v -> MASTER_CACHE_TTL, e -> Duration.ZERO, () -> Duration.ZERO);
        cachedRankingWorks = Mono.defer(() -> loadRankingWorks(0, new LinkedHashMap<>()))
                .cache(v -> RANKING_CACHE_TTL, e -> Duration.ZERO, () -> Duration.ZERO);
    }

    private Mono<List<Work>> loadRankingWorks(int offset, Map<Integer, Work> rankedWorks) {
        return historyRepository.findRankingCandidateIds(RANKING_BATCH_SIZE, offset)
                .collectList()
                .flatMap(ids -> {
                    if (ids.isEmpty()) {
                        return Mono.just(List.copyOf(rankedWorks.values()));
                    }

                    return workRepository.findVisibleWorksByIds(ids)
                            .collectMap(Work::getId)
                            .flatMap(visibleById -> {
                                // Use the history order and keep the first occurrence if a work moves between batches.
                                for (Integer id : ids) {
                                    Work work = visibleById.get(id);
                                    if (work != null) {
                                        rankedWorks.putIfAbsent(id, work);
                                        if (rankedWorks.size() == RANKING_LIMIT) {
                                            return Mono.just(List.copyOf(rankedWorks.values()));
                                        }
                                    }
                                }
                                if (ids.size() < RANKING_BATCH_SIZE) {
                                    return Mono.just(List.copyOf(rankedWorks.values()));
                                }
                                return Mono.defer(() -> loadRankingWorks(offset + ids.size(), rankedWorks));
                            });
                });
    }

    // =========================================================================
    // AI 検索 & トレンド
    // =========================================================================

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/search/ai", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> searchByAi(
            @RequestParam(name = "q") String query,
            @AuthenticationPrincipal User user) {

        UserContext context = UserContext.from(user);

        return aiSearchService.searchBySemantics(query)
                .map(work -> BookResponse.from(work, context.isPremium()))
                .collectList()
                .map(ResponseEntity::ok);
    }

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/ranking", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> getRanking(@AuthenticationPrincipal User user) {
        UserContext context = UserContext.from(user);

        return cachedRankingWorks
                .map(works -> works.stream()
                        .map(work -> BookResponse.from(work, context.isPremium()))
                        .toList())
                .map(ResponseEntity::ok); // ★これでチャンク送信を防止！
    }

    // =========================================================================
    // 作品詳細 & パーソナルデータ
    // =========================================================================

    // ★詳細は単体データなのでそのままでOK
    @GetMapping(value = "/{workId}", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<BookResponse>> getBookDetail(
            @PathVariable Integer workId,
            @AuthenticationPrincipal User user) {

        UserContext context = UserContext.from(user);
        validateAuthentication(context);

        return bookService.getBookDetailWithLimit(Objects.requireNonNull(workId), context, 10)
                .map(ResponseEntity::ok);
    }

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/history", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> getHistory(@AuthenticationPrincipal User user) {
        UserContext context = UserContext.from(user);
        validateAuthentication(context);

        return historyRepository.findHistoryByUserId(context.userId())
                .filter(history -> history.getBookId() != null)
                .map(history -> history.getBookId())
                .collectList()
                .flatMap(bookIds -> loadBooksInOrder(bookIds, context.isPremium()))
                .map(ResponseEntity::ok);
    }

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/favorites", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> getFavorites(@AuthenticationPrincipal User user) {
        UserContext context = UserContext.from(user);
        validateAuthentication(context);

        return favoriteRepository.findByUserIdOrderByCreatedAtDesc(context.userId())
                .filter(fav -> fav.getBookId() != null)
                .map(UserFavorite::getBookId)
                .collectList()
                .flatMap(bookIds -> loadBooksInOrder(bookIds, context.isPremium()))
                .map(ResponseEntity::ok);
    }

    @GetMapping("/{workId}/favorite")
    public Mono<ResponseEntity<Map<String, Boolean>>> checkFavorite(
            @PathVariable Integer workId,
            @AuthenticationPrincipal User user) {

        UserContext context = UserContext.from(user);
        validateAuthentication(context);

        return favoriteRepository.existsByUserIdAndBookId(context.userId(), Objects.requireNonNull(workId))
                .map(exists -> ResponseEntity.ok(Map.of("isFavorite", exists)));
    }

    @PostMapping("/{workId}/favorite")
    public Mono<ResponseEntity<Map<String, Boolean>>> toggleFavorite(
            @PathVariable Integer workId,
            @AuthenticationPrincipal User user) {

        UserContext context = UserContext.from(user);
        validateAuthentication(context);

        Long userId = context.userId();
        Integer safeWorkId = Objects.requireNonNull(workId);

        return favoriteRepository.existsByUserIdAndBookId(userId, safeWorkId)
                .flatMap(exists -> {
                    if (exists) {
                        return favoriteRepository.deleteByUserIdAndBookId(userId, safeWorkId)
                                .thenReturn(ResponseEntity.ok(Map.of("isFavorite", false)));
                    } 
                    return workRepository.findById(safeWorkId)
                            .flatMap(work -> {
                                UserFavorite fav = UserFavorite.builder()
                                        .userId(userId)
                                        .bookId(work.getId())
                                        .bookTitle(work.getTitle())
                                        .authorName(work.getAuthorName())
                                        .createdAt(LocalDateTime.now())
                                        .build();

                                return favoriteRepository.save(Objects.requireNonNull(fav))
                                        .thenReturn(ResponseEntity.ok(Map.of("isFavorite", true)))
                                        .onErrorResume(DataIntegrityViolationException.class,
                                                e -> Mono.just(ResponseEntity.ok(Map.of("isFavorite", true))));
                            });
                });
    }

    // =========================================================================
    // 検索 & フィルタリング
    // =========================================================================

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/search", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> search(
            @RequestParam(name = "q", required = false) String query,
            @RequestParam(name = "type", required = false) String type,
            @RequestParam(name = "limit", defaultValue = "50") int limit,
            @RequestParam(name = "offset", defaultValue = "0") int offset,
            @RequestParam(name = "sort", required = false) String sort,
            @AuthenticationPrincipal User user) {
        
        int safeLimit = Math.clamp(limit, 1, 100);
        int safeOffset = Math.max(offset, 0);

        UserContext context = UserContext.from(user);
        boolean isLengthDesc = "length_desc".equalsIgnoreCase(sort);

        Flux<Work> worksFlux;
        Mono<Long> total;

        if ("translation".equalsIgnoreCase(type)) {
            worksFlux = isLengthDesc 
                    ? workRepository.findByCategoryOrderByLength("Gutenberg", safeLimit, safeOffset) // ★1箇所目
                    : workRepository.findByCategory("Gutenberg", safeLimit, safeOffset);             // ★2箇所目
            total = workRepository.countByCategory("Gutenberg");
        } else {
            if (query == null || query.isBlank()) {
                return Mono.just(ResponseEntity.ok().header("X-Total-Count", "0").body(List.of()));
            }
            String searchPattern = "%" + query.trim() + "%";
            worksFlux = isLengthDesc
                    ? workRepository.searchByKeywordOrderByLength(searchPattern, safeLimit, safeOffset) // ★3箇所目
                    : workRepository.searchByKeyword(searchPattern, safeLimit, safeOffset);             // ★4箇所目
            total = workRepository.countByKeyword(searchPattern, isLengthDesc);
        }

        return pageResponse(worksFlux, total, context.isPremium());
    }

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/search/genre", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> searchByGenre(
            @RequestParam(name = "q") String genre,
            @RequestParam(name = "limit", defaultValue = "50") int limit,
            @RequestParam(name = "offset", defaultValue = "0") int offset,
            @RequestParam(name = "sort", required = false) String sort,
            @AuthenticationPrincipal User user) {
        
        int safeLimit = Math.clamp(limit, 1, 100);
        int safeOffset = Math.max(offset, 0);

        UserContext context = UserContext.from(user);
        String searchPattern = "%" + genre.trim() + "%";

        boolean isLengthDesc = "length_desc".equalsIgnoreCase(sort);
        Flux<Work> worksFlux = isLengthDesc
                ? workRepository.findByGenreTagContainingOrderByLength(searchPattern, safeLimit, safeOffset) // ★5箇所目
                : workRepository.findByGenreTagContaining(searchPattern, safeLimit, safeOffset);             // ★6箇所目
        return pageResponse(worksFlux, workRepository.countByGenre(searchPattern, isLengthDesc), context.isPremium());
    }

    // ★修正: produces を指定し、戻り値を ResponseEntity で包む
    @GetMapping(value = "/suggest", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<BookResponse>>> suggest(
            @RequestParam(name = "q") String query,
            @AuthenticationPrincipal User user) {

        UserContext context = UserContext.from(user);

        if (query == null || query.trim().length() < 2) return Mono.just(ResponseEntity.ok(List.of()));

        String searchPattern = "%" + query.trim() + "%";

        return workRepository.searchByKeyword(searchPattern, 10, 0)
                .map(work -> BookResponse.from(work, context.isPremium()))
                .collectList()
                .map(ResponseEntity::ok);
    }

    // =========================================================================
    // 静的データ・マスター情報
    // =========================================================================

    @GetMapping(value = "/authors", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<String>>> getAuthors() {
        return cachedTopAuthors.map(ResponseEntity::ok);
    }

    @GetMapping(value = "/authors/all", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<String>>> getAllAuthors() {
        return cachedAllAuthors.map(ResponseEntity::ok);
    }

    @GetMapping(value = "/genres", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<List<String>>> getAllGenres() {
        return cachedGenres.map(ResponseEntity::ok);
    }

    // =========================================================================
    // ヘルパーメソッド
    // =========================================================================

    private Mono<ResponseEntity<List<BookResponse>>> pageResponse(Flux<Work> works, Mono<Long> total, boolean isPremium) {
        return Mono.zip(works.map(work -> BookResponse.from(work, isPremium)).collectList(), total,
                (books, count) -> ResponseEntity.ok().header("X-Total-Count", count.toString()).body(books));
    }

    private Mono<List<BookResponse>> loadBooksInOrder(List<Integer> bookIds, boolean isPremium) {
        if (bookIds.isEmpty()) {
            return Mono.just(List.of());
        }

        List<Integer> distinctIds = bookIds.stream().distinct().toList();
        return workRepository.findAllByIdIn(distinctIds)
                .collectMap(Work::getId)
                .map(worksById -> bookIds.stream()
                        .map(worksById::get)
                        .filter(Objects::nonNull)
                        .map(work -> BookResponse.from(work, isPremium))
                        .toList());
    }

    private void validateAuthentication(UserContext context) {
        if (!context.isAuthenticated()) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "ログインが必要です。");
        }
    }
}
