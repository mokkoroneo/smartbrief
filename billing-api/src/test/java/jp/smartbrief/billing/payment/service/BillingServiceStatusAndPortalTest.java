package jp.smartbrief.billing.payment.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;

import com.stripe.exception.AuthenticationException;
import com.stripe.exception.StripeException;
import com.stripe.model.billingportal.Session;
import com.stripe.param.billingportal.SessionCreateParams;

import jp.smartbrief.billing.identity.domain.User;
import jp.smartbrief.billing.identity.repository.UserRepository;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

class BillingServiceStatusAndPortalTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(5);
    private static final String USERNAME = "buyer@example.com";
    private static final String CUSTOMER = "cus_portal_saved";
    private static final String FRONTEND_URL = "https://smartbrief.example";
    private static final String PORTAL_URL = "https://billing.example/session";

    private final UserRepository userRepository = mock(UserRepository.class);
    private final StubBillingService service = new StubBillingService(userRepository);

    @BeforeEach
    void configurePortal() {
        ReflectionTestUtils.setField(service, "frontendUrl", FRONTEND_URL);
    }

    @Test
    void returnsNonPremiumWithNoExpiration() {
        givenUser("PREMIUM", null);

        StepVerifier.create(service.getBillingStatus(USERNAME))
                .assertNext(status -> {
                    assertThat(status.isPremium()).isFalse();
                    assertThat(status.getSubscriptionExpiresAt()).isEqualTo("N/A");
                })
                .expectComplete().verify(TIMEOUT);
    }

    @ParameterizedTest
    @ValueSource(strings = {"PREMIUM", "premium"})
    void returnsPremiumWithFutureExpirationRegardlessOfPlanCase(String planType) {
        LocalDateTime expiresAt = LocalDateTime.now().plusDays(1);
        givenUser(planType, expiresAt);

        StepVerifier.create(service.getBillingStatus(USERNAME))
                .assertNext(status -> {
                    assertThat(status.isPremium()).isTrue();
                    assertThat(status.getSubscriptionExpiresAt()).isEqualTo(expiresAt.toString());
                })
                .expectComplete().verify(TIMEOUT);
    }

    @Test
    void returnsNonPremiumWithPastExpiration() {
        givenUser("PREMIUM", LocalDateTime.now().minusSeconds(1));

        StepVerifier.create(service.getBillingStatus(USERNAME))
                .assertNext(status -> assertThat(status.isPremium()).isFalse())
                .expectComplete().verify(TIMEOUT);
    }

    @Test
    void returnsNonPremiumForFreePlanWithFutureExpiration() {
        givenUser("FREE", LocalDateTime.now().plusDays(1));

        StepVerifier.create(service.getBillingStatus(USERNAME))
                .assertNext(status -> assertThat(status.isPremium()).isFalse())
                .expectComplete().verify(TIMEOUT);
    }

    @Test
    void returnsNotFoundWhenUserDoesNotExist() {
        when(userRepository.findByUsername(USERNAME)).thenReturn(Mono.empty());

        StepVerifier.create(service.getBillingStatus(USERNAME))
                .expectErrorSatisfies(error -> assertThat(error).isInstanceOfSatisfying(
                        ResponseStatusException.class, status -> {
                            assertThat(status.getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND);
                            assertThat(status.getReason()).isEqualTo("User not found");
                        }))
                .verify(TIMEOUT);
    }

    @Test
    void returnsPortalSessionUrlAndUsesDashboardReturnUrl() {
        StepVerifier.create(service.createPortalSession(CUSTOMER))
                .expectNext(PORTAL_URL)
                .expectComplete().verify(TIMEOUT);

        assertThat(service.attempts).singleElement().satisfies(params -> {
            assertThat(params.getCustomer()).isEqualTo(CUSTOMER);
            assertThat(params.getReturnUrl()).isEqualTo(FRONTEND_URL + "/");
        });
    }

    @ParameterizedTest
    @NullAndEmptySource
    void rejectsMissingCustomerWithoutCallingStripe(String customerId) {
        StepVerifier.create(service.createPortalSession(customerId))
                .expectErrorSatisfies(error -> assertThat(error).isInstanceOfSatisfying(
                        ResponseStatusException.class,
                        status -> assertThat(status.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST)))
                .verify(TIMEOUT);

        assertThat(service.attempts).isEmpty();
    }

    @Test
    void propagatesStripeException() {
        StripeException error = new AuthenticationException("Invalid API key", "req_example", "api_key_expired", 401);
        service.failure = error;

        StepVerifier.create(service.createPortalSession(CUSTOMER))
                .expectErrorSatisfies(thrown -> assertThat(thrown).isSameAs(error))
                .verify(TIMEOUT);

        assertThat(service.attempts).hasSize(1);
    }

    private void givenUser(String planType, LocalDateTime expiresAt) {
        User user = User.builder()
                .username(USERNAME)
                .planType(planType)
                .subscriptionExpiresAt(expiresAt)
                .build();
        when(userRepository.findByUsername(USERNAME)).thenReturn(Mono.just(user));
    }

    private static class StubBillingService extends BillingService {
        private final List<SessionCreateParams> attempts = new ArrayList<>();
        private StripeException failure;

        StubBillingService(UserRepository userRepository) {
            super(userRepository, null, null);
        }

        @Override
        protected Session createStripePortalSession(SessionCreateParams params) throws StripeException {
            attempts.add(params);
            if (failure != null) {
                throw failure;
            }
            Session session = new Session();
            session.setUrl(PORTAL_URL);
            return session;
        }
    }
}
