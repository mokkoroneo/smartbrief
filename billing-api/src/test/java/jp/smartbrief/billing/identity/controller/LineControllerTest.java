package jp.smartbrief.billing.identity.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.LocalDateTime;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.web.server.ResponseStatusException;

import jp.smartbrief.billing.catalog.service.BookService;
import jp.smartbrief.billing.identity.domain.User;
import jp.smartbrief.billing.identity.repository.UserRepository;
import jp.smartbrief.billing.shared.dto.UserContext;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

class LineControllerTest {

    private static final String USERNAME = "reader";
    private static final String EMAIL = "reader@example.com";
    private static final String PASSWORD = "password";
    private static final String ENCODED_PASSWORD = "encoded-password";
    private static final String LINE_USER_ID = "line-user-id";
    private static final int BOOK_ID = 42;
    private static final String FREE_PLAN_MESSAGE = "1日10回までLINEでも無料で読めるようになります。";

    private final UserRepository userRepository = mock(UserRepository.class);
    private final PasswordEncoder passwordEncoder = mock(PasswordEncoder.class);
    private final BookService bookService = mock(BookService.class);
    private final LineController controller = new LineController(userRepository, passwordEncoder, bookService);

    @Test
    void readBookReturnsLinkInstructionsWhenAccountIsUnlinked() {
        when(userRepository.findByLineUserId(LINE_USER_ID)).thenReturn(Mono.empty());

        StepVerifier.create(controller.readBook(readRequest()))
                .assertNext(response -> {
                    assertEquals(HttpStatus.UNAUTHORIZED, response.getStatusCode());
                    assertEquals("アカウントが連携されていません。\nメニューの「連携する」からログイン情報を入力してください。",
                            readMessage(response.getBody()));
                })
                .verifyComplete();
    }

    @Test
    void readBookUsesDefaultMessageWhenNotFoundHasNoReason() {
        stubReadError(new ResponseStatusException(HttpStatus.NOT_FOUND));

        StepVerifier.create(controller.readBook(readRequest()))
                .assertNext(response -> {
                    assertEquals(HttpStatus.NOT_FOUND, response.getStatusCode());
                    assertEquals("作品が見つかりません。", readMessage(response.getBody()));
                })
                .verifyComplete();
    }

    @Test
    void readBookReturnsDailyLimitInstructionsWhenForbidden() {
        stubReadError(new ResponseStatusException(HttpStatus.FORBIDDEN, "limit"));

        StepVerifier.create(controller.readBook(readRequest()))
                .assertNext(response -> {
                    assertEquals(HttpStatus.FORBIDDEN, response.getStatusCode());
                    assertTrue(readMessage(response.getBody()).contains("無料プランの1日の閲覧制限（10回）に達しました。"));
                })
                .verifyComplete();
    }

    @Test
    void linkAccountUsesFreeMessageForPremiumWithoutAnExpiration() {
        assertLinkSuccessMessage(premiumUser(null), FREE_PLAN_MESSAGE);
    }

    @Test
    void linkAccountUsesFreeMessageForExpiredPremium() {
        assertLinkSuccessMessage(premiumUser(LocalDateTime.now().minusDays(1)), FREE_PLAN_MESSAGE);
    }

    @Test
    void linkAccountUsesPremiumMessageForActivePremium() {
        assertLinkSuccessMessage(premiumUser(LocalDateTime.now().plusDays(1)), "Webのプレミアム機能がLINEでも有効になります。");
    }

    @Test
    void linkAccountFindsAndSavesUserByEmail() {
        User user = User.builder().username(USERNAME).email(EMAIL).password(ENCODED_PASSWORD).build();
        stubCredentials(EMAIL, user);
        when(userRepository.save(user)).thenReturn(Mono.just(user));

        StepVerifier.create(controller.linkAccount(linkRequest(EMAIL)))
                .assertNext(response -> assertEquals(HttpStatus.OK, response.getStatusCode()))
                .verifyComplete();

        verify(userRepository).findByUsernameOrEmail(EMAIL);
        verify(userRepository, never()).findByUsername(anyString());
        verify(userRepository).save(user);
        assertEquals(LINE_USER_ID, user.getLineUserId());
    }

    @Test
    void linkAccountReturnsConflictWhenSaveRejectsDuplicateLineUserId() {
        User user = User.builder().username(USERNAME).password(ENCODED_PASSWORD).build();
        stubCredentials(USERNAME, user);
        when(userRepository.save(user))
                .thenReturn(Mono.error(new DataIntegrityViolationException("duplicate line_user_id")));

        StepVerifier.create(controller.linkAccount(linkRequest(USERNAME)))
                .assertNext(response -> {
                    assertEquals(HttpStatus.CONFLICT, response.getStatusCode());
                    assertEquals("このLINEアカウントは既に別のアカウントに連携されています。",
                            response.getBody().get("message"));
                })
                .verifyComplete();
    }

    @Test
    void linkAccountPropagatesLookupDataIntegrityError() {
        DataIntegrityViolationException lookupError = new DataIntegrityViolationException("lookup failure");
        when(userRepository.findByUsernameOrEmail(USERNAME)).thenReturn(Mono.error(lookupError));

        StepVerifier.create(controller.linkAccount(linkRequest(USERNAME)))
                .expectErrorMatches(error -> error == lookupError)
                .verify();
    }

    private void stubReadError(ResponseStatusException error) {
        User user = User.builder().id(1L).username(USERNAME).build();
        when(userRepository.findByLineUserId(LINE_USER_ID)).thenReturn(Mono.just(user));
        when(bookService.getBookDetailWithLimit(BOOK_ID, UserContext.from(user), 10))
                .thenReturn(Mono.error(error));
    }

    private void assertLinkSuccessMessage(User user, String messageFragment) {
        stubCredentials(USERNAME, user);
        when(userRepository.save(user)).thenReturn(Mono.just(user));

        StepVerifier.create(controller.linkAccount(linkRequest(USERNAME)))
                .assertNext(response -> {
                    assertEquals(HttpStatus.OK, response.getStatusCode());
                    assertTrue(response.getBody().get("message").contains(messageFragment));
                })
                .verifyComplete();
    }

    private void stubCredentials(String login, User user) {
        when(userRepository.findByUsernameOrEmail(login)).thenReturn(Mono.just(user));
        when(passwordEncoder.matches(PASSWORD, ENCODED_PASSWORD)).thenReturn(true);
    }

    private static User premiumUser(LocalDateTime expiresAt) {
        return User.builder()
                .username(USERNAME)
                .password(ENCODED_PASSWORD)
                .planType("PREMIUM")
                .subscriptionExpiresAt(expiresAt)
                .build();
    }

    private static String readMessage(Object body) {
        Map<?, ?> response = assertInstanceOf(Map.class, body);
        return assertInstanceOf(String.class, response.get("message"));
    }

    private static LineController.ReadRequest readRequest() {
        LineController.ReadRequest request = new LineController.ReadRequest();
        request.setLineUserId(LINE_USER_ID);
        request.setBookId(BOOK_ID);
        return request;
    }

    private static LineController.LinkRequest linkRequest(String login) {
        LineController.LinkRequest request = new LineController.LinkRequest();
        request.setUsername(login);
        request.setPassword(PASSWORD);
        request.setLineUserId(LINE_USER_ID);
        return request;
    }
}
