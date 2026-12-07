package jp.smartbrief.billing.catalog.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.stream.IntStream;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

import jp.smartbrief.billing.catalog.domain.UserFavorite;
import jp.smartbrief.billing.catalog.domain.Work;
import jp.smartbrief.billing.catalog.dto.BookResponse;
import jp.smartbrief.billing.catalog.repository.UserBookHistoryRepository;
import jp.smartbrief.billing.catalog.repository.UserFavoriteRepository;
import jp.smartbrief.billing.catalog.repository.WorkRepository;
import jp.smartbrief.billing.catalog.service.AISearchService;
import jp.smartbrief.billing.catalog.service.BookService;
import jp.smartbrief.billing.identity.domain.User;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

class BookControllerCacheAndFavoriteTest {

    private static final long USER_ID = 7L;
    private static final int WORK_ID = 11;

    private final WorkRepository workRepository = mock(WorkRepository.class);
    private final UserBookHistoryRepository historyRepository = mock(UserBookHistoryRepository.class);
    private final UserFavoriteRepository favoriteRepository = mock(UserFavoriteRepository.class);

    private BookController controller;

    @BeforeEach
    void setUp() {
        controller = new BookController(workRepository, historyRepository, favoriteRepository,
                mock(BookService.class), mock(AISearchService.class));
        controller.initCaches();
    }

    @Test
    void cachesGenresSortedByFrequency() {
        when(workRepository.findAllGenreTags())
                .thenReturn(Flux.just(" mystery , history, ", "mystery, history", "poetry, mystery"));
        var expected = ResponseEntity.ok(List.of("mystery", "history", "poetry"));

        StepVerifier.create(controller.getAllGenres()).expectNext(expected).verifyComplete();
        StepVerifier.create(controller.getAllGenres()).expectNext(expected).verifyComplete();

        verify(workRepository).findAllGenreTags();
    }

    @Test
    void cachesTopAuthors() {
        when(workRepository.findTopAuthors()).thenReturn(Flux.just("Soseki", "Akutagawa"));
        var expected = ResponseEntity.ok(List.of("Soseki", "Akutagawa"));

        StepVerifier.create(controller.getAuthors()).expectNext(expected).verifyComplete();
        StepVerifier.create(controller.getAuthors()).expectNext(expected).verifyComplete();

        verify(workRepository).findTopAuthors();
    }

    @Test
    void cachesAllAuthors() {
        when(workRepository.findAllAuthors()).thenReturn(Flux.just("Akutagawa", "Dazai", "Soseki"));
        var expected = ResponseEntity.ok(List.of("Akutagawa", "Dazai", "Soseki"));

        StepVerifier.create(controller.getAllAuthors()).expectNext(expected).verifyComplete();
        StepVerifier.create(controller.getAllAuthors()).expectNext(expected).verifyComplete();

        verify(workRepository).findAllAuthors();
    }

    @Test
    void retriesTopAuthorsAfterRepositoryError() {
        var error = new RuntimeException("db error");
        when(workRepository.findTopAuthors())
                .thenReturn(Flux.error(error))
                .thenReturn(Flux.just("Soseki"));

        StepVerifier.create(controller.getAuthors())
                .expectErrorSatisfies(actual -> assertThat(actual).isSameAs(error))
                .verify();
        StepVerifier.create(controller.getAuthors())
                .expectNext(ResponseEntity.ok(List.of("Soseki")))
                .verifyComplete();

        verify(workRepository, times(2)).findTopAuthors();
    }

    @Test
    void cachesRankingOrderAndMapsSummariesForEachUser() {
        Work first = Work.builder()
                .id(WORK_ID)
                .isHq(true)
                .summary300("Free summary")
                .summaryHq("Premium summary")
                .build();
        Work second = Work.builder().id(22).build();
        List<Integer> rankedIds = List.of(first.getId(), second.getId());
        when(historyRepository.findRankingCandidateIds(50, 0)).thenReturn(Flux.fromIterable(rankedIds));
        when(workRepository.findVisibleWorksByIds(rankedIds)).thenReturn(Flux.just(second, first));
        User free = User.builder().id(USER_ID).planType(User.Plan.FREE.name()).build();
        User premium = User.builder()
                .id(USER_ID + 1)
                .planType(User.Plan.PREMIUM.name())
                .subscriptionExpiresAt(LocalDateTime.now().plusDays(1))
                .build();

        StepVerifier.create(controller.getRanking(free))
                .assertNext(response -> assertFreeRanking(response, rankedIds))
                .verifyComplete();
        StepVerifier.create(controller.getRanking(premium))
                .assertNext(response -> {
                    assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
                    List<BookResponse> books = response.getBody();
                    assertThat(books).extracting(BookResponse::getId).containsExactlyElementsOf(rankedIds);
                    assertThat(books.getFirst().getSummaryText()).isEqualTo("Premium summary");
                    assertThat(books.getFirst().getSummaryHq()).isEqualTo("Premium summary");
                    assertThat(books.getFirst().isLocked()).isFalse();
                })
                .verifyComplete();
        StepVerifier.create(controller.getRanking(free))
                .assertNext(response -> assertFreeRanking(response, rankedIds))
                .verifyComplete();

        verify(historyRepository).findRankingCandidateIds(50, 0);
        verify(workRepository).findVisibleWorksByIds(rankedIds);
    }

    @Test
    void returnsFewerThanTenWhenAFullBatchIsFollowedByNoMoreCandidates() {
        List<Integer> candidates = IntStream.rangeClosed(1, 50).boxed().toList();
        when(historyRepository.findRankingCandidateIds(50, 0)).thenReturn(Flux.fromIterable(candidates));
        when(historyRepository.findRankingCandidateIds(50, 50)).thenReturn(Flux.empty());
        when(workRepository.findVisibleWorksByIds(candidates)).thenReturn(Flux.just(
                Work.builder().id(49).build(), Work.builder().id(2).build()));

        StepVerifier.create(controller.getRanking(null))
                .assertNext(response -> assertThat(response.getBody())
                        .extracting(BookResponse::getId).containsExactly(2, 49))
                .expectComplete()
                .verify(Duration.ofSeconds(5));

        verify(historyRepository).findRankingCandidateIds(50, 0);
        verify(historyRepository).findRankingCandidateIds(50, 50);
        verify(workRepository).findVisibleWorksByIds(candidates);
        verifyNoMoreInteractions(historyRepository, workRepository);
    }

    @Test
    void treatsDuplicateFavoriteSaveAsSuccess() {
        User user = User.builder().id(USER_ID).build();
        Work work = Work.builder().id(WORK_ID).title("Book").authorName("Author").build();
        when(favoriteRepository.existsByUserIdAndBookId(USER_ID, WORK_ID)).thenReturn(Mono.just(false));
        when(workRepository.findById(WORK_ID)).thenReturn(Mono.just(work));
        when(favoriteRepository.save(any(UserFavorite.class)))
                .thenReturn(Mono.error(new DataIntegrityViolationException("duplicate")));

        StepVerifier.create(controller.toggleFavorite(WORK_ID, user))
                .expectNext(ResponseEntity.ok(Map.of("isFavorite", true)))
                .verifyComplete();

        verify(favoriteRepository).save(any(UserFavorite.class));
    }

    @Test
    void propagatesDataIntegrityErrorFromWorkLookup() {
        User user = User.builder().id(USER_ID).build();
        var error = new DataIntegrityViolationException("lookup error");
        when(favoriteRepository.existsByUserIdAndBookId(USER_ID, WORK_ID)).thenReturn(Mono.just(false));
        when(workRepository.findById(WORK_ID)).thenReturn(Mono.error(error));

        StepVerifier.create(controller.toggleFavorite(WORK_ID, user))
                .expectErrorSatisfies(actual -> assertThat(actual).isSameAs(error))
                .verify();

        verify(favoriteRepository, never()).save(any(UserFavorite.class));
    }

    private static void assertFreeRanking(ResponseEntity<List<BookResponse>> response, List<Integer> rankedIds) {
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        List<BookResponse> books = response.getBody();
        assertThat(books).extracting(BookResponse::getId).containsExactlyElementsOf(rankedIds);
        assertThat(books.getFirst().getSummaryText()).isEqualTo("Free summary");
        assertThat(books.getFirst().getSummaryHq()).isNull();
        assertThat(books.getFirst().isLocked()).isTrue();
    }
}
