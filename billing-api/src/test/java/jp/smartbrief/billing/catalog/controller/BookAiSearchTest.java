package jp.smartbrief.billing.catalog.controller;

import static org.mockito.Mockito.when;

import java.io.IOException;
import java.util.List;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.web.WebProperties;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.webflux.error.DefaultErrorAttributes;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.reactive.config.EnableWebFlux;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.ExchangeFunction;
import org.springframework.web.reactive.function.client.WebClient;

import jp.smartbrief.billing.catalog.domain.Work;
import jp.smartbrief.billing.catalog.repository.UserBookHistoryRepository;
import jp.smartbrief.billing.catalog.repository.UserFavoriteRepository;
import jp.smartbrief.billing.catalog.repository.WorkRepository;
import jp.smartbrief.billing.catalog.service.AISearchService;
import jp.smartbrief.billing.catalog.service.BookService;
import jp.smartbrief.billing.shared.exception.GlobalExceptionHandler;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@SpringJUnitConfig(BookAiSearchTest.WebConfig.class)
class BookAiSearchTest {
    private static final String SEARCH_PATH = "/api/v1/books/search/ai";
    private static final String TITLE = "邦題";

    @Configuration(proxyBeanMethods = false)
    @EnableWebFlux
    @EnableConfigurationProperties(WebProperties.class)
    @Import({BookController.class, AISearchService.class, GlobalExceptionHandler.class, DefaultErrorAttributes.class})
    static class WebConfig {
    }

    @MockitoBean
    private WorkRepository workRepository;

    @MockitoBean
    private UserBookHistoryRepository historyRepository;

    @MockitoBean
    private UserFavoriteRepository favoriteRepository;

    @MockitoBean
    private BookService bookService;

    @Autowired
    private ApplicationContext context;

    @Autowired
    private AISearchService aiSearchService;

    private WebTestClient client;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToApplicationContext(context).build();
        when(workRepository.findVisibleTranslationsByExactTitle(TITLE, 10)).thenReturn(Flux.empty());
    }

    @Test
    void noMatchesReturnOkWithEmptyArray() {
        searchApiReturns(HttpStatus.OK, "[]");

        search().expectStatus().isOk()
                .expectHeader().contentTypeCompatibleWith(MediaType.APPLICATION_JSON)
                .expectBody(String.class).isEqualTo("[]");
    }

    @Test
    void upstreamHttpErrorReturnsServerError() {
        searchApiReturns(HttpStatus.INTERNAL_SERVER_ERROR, "upstream failure details");
        when(workRepository.findVisibleTranslationsByExactTitle(TITLE, 10)).thenReturn(Flux.just(work(67143)));

        expectSearchError();
    }

    @Test
    void upstreamConnectionErrorReturnsServerError() {
        useUpstream(request -> Mono.error(new IOException("connection failed")));

        expectSearchError();
    }

    @Test
    void invalidUpstreamJsonReturnsServerError() {
        searchApiReturns(HttpStatus.OK, "{broken");

        expectSearchError();
    }

    @Test
    void repositoryErrorReturnsServerError() {
        searchApiReturns(HttpStatus.OK, "[{\"id\":42}]");
        when(workRepository.findVisibleWorksByIds(List.of(42)))
                .thenReturn(Flux.error(new IllegalStateException("database failure details")));

        expectSearchError();
    }

    @Test
    void titleLookupErrorReturnsServerErrorEvenWithoutVectorMatches() {
        searchApiReturns(HttpStatus.OK, "[]");
        when(workRepository.findVisibleTranslationsByExactTitle(TITLE, 10))
                .thenReturn(Flux.error(new IllegalStateException("title lookup failure")));

        expectSearchError();
    }

    @Test
    void exactTitleMatchesLeadWithoutDuplicatesAndKeepVectorMetadataWithinTenResults() {
        searchApiReturns(HttpStatus.OK, """
                [{"id":1},{"id":2},{"id":67144,"score":0.75,"aiReason":"推薦理由"},{"id":3},{"id":4},
                 {"id":5},{"id":6},{"id":7},{"id":8},{"id":9}]
                """);
        when(workRepository.findVisibleTranslationsByExactTitle(TITLE, 10))
                .thenReturn(Flux.just(work(67143), work(67144)));
        when(workRepository.findVisibleWorksByIds(List.of(1, 2, 67144, 3, 4, 5, 6, 7, 8, 9)))
                .thenReturn(Flux.just(work(9), work(8), work(7), work(6), work(5), work(4),
                        work(3), work(67144), work(2), work(1)));

        search("  " + TITLE + "  ").expectStatus().isOk().expectBody()
                .jsonPath("$[*].id").isEqualTo(List.of(67143, 67144, 1, 2, 3, 4, 5, 6, 7, 8))
                .jsonPath("$[0].matchType").isEqualTo("EXACT_TITLE")
                .jsonPath("$[0].matchScore").doesNotExist()
                .jsonPath("$[0].aiReason").doesNotExist()
                .jsonPath("$[1].matchType").isEqualTo("EXACT_TITLE")
                .jsonPath("$[1].matchScore").isEqualTo(0.75)
                .jsonPath("$[1].aiReason").isEqualTo("推薦理由")
                .jsonPath("$[2].matchType").isEqualTo("SEMANTIC");
    }

    @Test
    void exactTitleMatchIsReturnedWhenVectorSearchSucceedsWithNoMatches() {
        searchApiReturns(HttpStatus.OK, "[]");
        when(workRepository.findVisibleTranslationsByExactTitle(TITLE, 10)).thenReturn(Flux.just(work(67143)));

        search().expectStatus().isOk().expectBody()
                .jsonPath("$[*].id").isEqualTo(List.of(67143))
                .jsonPath("$[0].matchType").isEqualTo("EXACT_TITLE");
    }

    private Work work(int id) {
        return Work.builder().id(id).title(TITLE).build();
    }

    private void searchApiReturns(HttpStatus status, String body) {
        useUpstream(request -> Mono.just(ClientResponse.create(status)
                .header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                .body(body)
                .build()));
    }

    private void useUpstream(ExchangeFunction exchangeFunction) {
        WebClient upstream = WebClient.builder().exchangeFunction(exchangeFunction).build();
        ReflectionTestUtils.setField(aiSearchService, "webClient", upstream);
    }

    private WebTestClient.ResponseSpec search() {
        return search(TITLE);
    }

    private WebTestClient.ResponseSpec search(String query) {
        return client.get().uri(SEARCH_PATH + "?q={q}", query).exchange();
    }

    private void expectSearchError() {
        search().expectStatus().isEqualTo(HttpStatus.INTERNAL_SERVER_ERROR)
                .expectHeader().contentTypeCompatibleWith(MediaType.APPLICATION_JSON)
                .expectBody()
                .jsonPath("$.status").isEqualTo(500)
                .jsonPath("$.error").isEqualTo("Internal Server Error")
                .jsonPath("$.message").isEqualTo("Unexpected error occurred")
                .jsonPath("$.path").isEqualTo(SEARCH_PATH);
    }
}
