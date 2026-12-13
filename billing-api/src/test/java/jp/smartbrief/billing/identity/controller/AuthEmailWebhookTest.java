package jp.smartbrief.billing.identity.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import com.sun.net.httpserver.HttpServer;
import jp.smartbrief.billing.identity.domain.User;
import jp.smartbrief.billing.identity.repository.UserRepository;
import jp.smartbrief.billing.shared.security.JwtUtil;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.http.MediaType;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.web.reactive.server.WebTestClient;
import reactor.core.publisher.Mono;
import tools.jackson.databind.json.JsonMapper;

@ExtendWith(OutputCaptureExtension.class)
class AuthEmailWebhookTest {
    private static final String EMAIL = "auth-user@example.test";
    private static final String USERNAME = "auth-user";
    private static final String VERIFY_PATH = "/webhook/webhook/verify-email";
    private static final String RESET_PATH = "/webhook/send-email";

    private static final int DISCONNECT_WITHOUT_RESPONSE = 0;

    @Test
    void usesInternalWebhookDefaultsForBlankOverrides() {
        AuthController controller = new AuthController(mock(UserRepository.class), mock(PasswordEncoder.class),
                mock(JwtUtil.class), "  ", "\t");

        assertThat(controller).extracting("n8nEmailWebhookUrl", "n8nVerifyEmailWebhookUrl")
                .containsExactly("http://n8n:5678" + RESET_PATH, "http://n8n:5678" + VERIFY_PATH);
    }

    @ParameterizedTest
    @ValueSource(ints = {204, 503, DISCONNECT_WITHOUT_RESPONSE})
    void sendsAllThreeWebhookPayloadsAndPreservesResponses(int webhookStatus, CapturedOutput output) throws Exception {
        BlockingQueue<WebhookRequest> requests = new LinkedBlockingQueue<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            try (exchange) {
                String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                requests.add(new WebhookRequest(exchange.getRequestMethod(), exchange.getRequestURI().getPath(), body));
                if (webhookStatus != DISCONNECT_WITHOUT_RESPONSE) {
                    exchange.sendResponseHeaders(webhookStatus, -1);
                }
            }
        });
        server.start();
        try {
            String baseUrl = "http://127.0.0.1:" + server.getAddress().getPort();
            UserRepository repository = mock(UserRepository.class);
            when(repository.findByUsername(USERNAME)).thenReturn(Mono.empty());
            when(repository.findByEmail(EMAIL)).thenReturn(Mono.empty());
            when(repository.findByEmail("missing@example.test")).thenReturn(Mono.empty());
            when(repository.save(any(User.class))).thenAnswer(invocation -> {
                User saved = invocation.getArgument(0);
                saved.setId(42L);
                return Mono.just(saved);
            });
            PasswordEncoder encoder = mock(PasswordEncoder.class);
            when(encoder.encode("TestPassword1!")).thenReturn("encoded");
            WebTestClient client = WebTestClient.bindToController(new AuthController(repository, encoder,
                    mock(JwtUtil.class), " " + baseUrl + RESET_PATH + " ", baseUrl + VERIFY_PATH)).build();

            post(client, "register", Map.of("email", EMAIL, "username", USERNAME, "password", "TestPassword1!"))
                    .expectBody().jsonPath("$.message").isEqualTo(
                            "仮登録が完了しました。送信されたメール内のリンクをクリックして認証を完了してください。");
            String registrationToken = assertWebhook(requests, VERIFY_PATH, "verification_token");

            User user = User.builder().id(42L).email(EMAIL).username(USERNAME).isVerified(false).build();
            when(repository.findByEmail(EMAIL)).thenReturn(Mono.just(user));
            assertThat(postForEmail(client, "resend-verification", EMAIL))
                    .isEqualTo(postForEmail(client, "resend-verification", "missing@example.test"));
            String resendToken = assertWebhook(requests, VERIFY_PATH, "verification_token");
            assertThat(resendToken).isEqualTo(user.getVerificationToken()).isNotEqualTo(registrationToken);

            assertThat(postForEmail(client, "forgot-password", EMAIL))
                    .isEqualTo(postForEmail(client, "forgot-password", "missing@example.test"));
            String resetToken = assertWebhook(requests, RESET_PATH, "resetToken");
            assertThat(resetToken).isEqualTo(user.getResetPasswordToken());

            if (webhookStatus == 204) {
                assertThat(output.getAll()).doesNotContain("Auth email webhook failed");
            } else {
                String failure = webhookStatus == 503 ? "503 cause=none"
                        : "WebClientRequestException cause=PrematureCloseException";
                String logPrefix = "Auth email webhook failed ";
                await().atMost(Duration.ofSeconds(5)).untilAsserted(() -> {
                    String logs = output.getAll();
                    assertThat(logs.lines().filter(line -> line.contains(logPrefix))
                            .map(line -> line.substring(line.indexOf(logPrefix) + logPrefix.length())))
                            .containsExactlyInAnyOrder("operation=register userId=42 failure=" + failure,
                                    "operation=resend-verification userId=42 failure=" + failure,
                                    "operation=forgot-password userId=42 failure=" + failure);
                    assertThat(logs).doesNotContain(baseUrl, EMAIL, registrationToken, resendToken, resetToken);
                });
            }
        } finally {
            server.stop(0);
        }
    }

    private static WebTestClient.ResponseSpec post(WebTestClient client, String operation, Map<String, String> body) {
        return client.post().uri("/api/v1/auth/" + operation).contentType(MediaType.APPLICATION_JSON)
                .bodyValue(body).exchange().expectStatus().isOk();
    }

    private static String postForEmail(WebTestClient client, String operation, String email) {
        return post(client, operation, Map.of("email", email)).expectBody(String.class).returnResult().getResponseBody();
    }

    private static String assertWebhook(BlockingQueue<WebhookRequest> requests, String path, String tokenKey)
            throws IOException, InterruptedException {
        WebhookRequest request = requests.poll(5, TimeUnit.SECONDS);
        assertThat(request).isNotNull();
        assertThat(request.method()).isEqualTo("POST");
        assertThat(request.path()).isEqualTo(path);
        var payload = JsonMapper.shared().readTree(request.body());
        assertThat(payload.size()).isEqualTo(3);
        assertThat(payload.path("email").asString()).isEqualTo(EMAIL);
        assertThat(payload.path("username").asString()).isEqualTo(USERNAME);
        String token = payload.path(tokenKey).asString();
        assertThat(token).isNotBlank();
        return token;
    }

    private record WebhookRequest(String method, String path, String body) {}
}
