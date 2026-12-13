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
        return client.get().uri(SEARCH_PATH + "?q=test").exchange();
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
