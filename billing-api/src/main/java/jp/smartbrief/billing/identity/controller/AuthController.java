package jp.smartbrief.billing.identity.controller;

import java.net.URI;
import java.security.Principal;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Collections;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import org.springframework.lang.NonNull;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import org.springframework.http.ResponseCookie;
import org.springframework.http.server.reactive.ServerHttpResponse;

import jp.smartbrief.billing.identity.domain.User;
import jp.smartbrief.billing.identity.repository.UserRepository;
import jp.smartbrief.billing.shared.security.JwtUtil;
import lombok.extern.slf4j.Slf4j;
import reactor.core.publisher.Mono;
import reactor.netty.http.client.HttpClient;

/**
 * 認証 API コントローラー
 * VS Codeの厳格なNull安全性警告を回避するため、
 * 引数や定数を Objects.requireNonNull() でラップして型安全性を保証しています。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {

    private static final String FORGOT_PASSWORD_UNIFORM_MESSAGE =
            "ご入力のメールアドレスが登録されている場合、パスワード再設定用のメールを送信しました。";
    private static final String RESEND_VERIFICATION_UNIFORM_MESSAGE =
            "ご入力のメールアドレスが未認証で登録されている場合、認証メールを再送しました。受信トレイをご確認ください。";
    private static final String DEFAULT_EMAIL_WEBHOOK_URL = "http://n8n:5678/webhook/send-email";
    private static final String DEFAULT_VERIFY_WEBHOOK_URL = "http://n8n:5678/webhook/webhook/verify-email";
    private static final Duration WEBHOOK_TIMEOUT = Duration.ofSeconds(4);

    private final UserRepository userRepository;
    private final PasswordEncoder passwordEncoder;
    private final JwtUtil jwtUtil;
    private final WebClient webClient = WebClient.builder()
            .clientConnector(new ReactorClientHttpConnector(HttpClient.create().disableRetry(true)))
            .build();
    private final String n8nEmailWebhookUrl;
    private final String n8nVerifyEmailWebhookUrl;

    public AuthController(UserRepository userRepository, PasswordEncoder passwordEncoder, JwtUtil jwtUtil,
            @Value("${n8n.webhook.email:" + DEFAULT_EMAIL_WEBHOOK_URL + "}") String emailWebhookUrl,
            @Value("${n8n.webhook.verify:" + DEFAULT_VERIFY_WEBHOOK_URL + "}") String verifyWebhookUrl) {
        this.userRepository = userRepository;
        this.passwordEncoder = passwordEncoder;
        this.jwtUtil = jwtUtil;
        this.n8nEmailWebhookUrl = StringUtils.hasText(emailWebhookUrl) ? emailWebhookUrl.trim() : DEFAULT_EMAIL_WEBHOOK_URL;
        this.n8nVerifyEmailWebhookUrl = StringUtils.hasText(verifyWebhookUrl) ? verifyWebhookUrl.trim() : DEFAULT_VERIFY_WEBHOOK_URL;
    }

    private Mono<Void> sendEmailWebhook(String operation, String url, User user, String tokenKey, String token) {
        return Mono.defer(() -> webClient.post()
                .uri(Objects.requireNonNull(URI.create(url)))
                .contentType(Objects.requireNonNull(MediaType.APPLICATION_JSON))
                .bodyValue(Map.of("email", user.getEmail(), "username", user.getUsername(), tokenKey, token))
                .retrieve()
                .onStatus(status -> !status.is2xxSuccessful(), ClientResponse::createException)
                .toBodilessEntity()
                .then())
            .timeout(WEBHOOK_TIMEOUT)
            .onErrorResume(ex -> {
                String failure = ex instanceof WebClientResponseException response
                        ? Integer.toString(response.getStatusCode().value())
                        : ex.getClass().getSimpleName();
                Throwable cause = ex.getCause();
                String causeClass = cause == null ? "none" : cause.getClass().getSimpleName();
                log.error("Auth email webhook failed operation={} userId={} failure={} cause={}",
                        operation, user.getId(), failure, causeClass);
                return Mono.empty();
            });
    }

    // --- ヘルパーメソッド: JSON形式のレスポンスを作成 ---
    private ResponseEntity<Map<String, String>> createResponse(String message, HttpStatus status) {
        return new ResponseEntity<>(
            Objects.requireNonNull(Collections.singletonMap("message", message)), 
            Objects.requireNonNull(status) // ★statusもラップして警告回避
        );
    }

    // --- 1. ログイン処理 (Cookie対応) ---
    @PostMapping("/login")
    public Mono<ResponseEntity<Map<String, String>>> login(@RequestBody @NonNull AuthRequest request, ServerHttpResponse response) {
        return userRepository.findByUsernameOrEmail(request.getUsername()) 
            .filter(user -> passwordEncoder.matches(request.getPassword(), user.getPassword()))
            .flatMap(user -> {
                if (!Boolean.TRUE.equals(user.getIsVerified())) {
                    return Mono.just(createResponse("メールアドレスの認証が完了していません。", HttpStatus.UNAUTHORIZED));
                }

                // ユーザー名も念のためnullチェック対応
                String safeUsername = Objects.requireNonNull(user.getUsername());
                String token = jwtUtil.generateToken(safeUsername);

                // ★本番環境(HTTPS)向けの正しいCookie設定
                ResponseCookie cookie = ResponseCookie.from("authToken", Objects.requireNonNull(token))
                    .httpOnly(true)
                    .secure(true)    // ★HTTPSなので true でOK！
                    .sameSite("Lax") // ★Strict から Lax に変更（Stripe等の外部リダイレクト対策）
                    .path("/")
                    .maxAge(jwtUtil.getExpirationTime() / 1000)
                    .build();

                // レスポンスヘッダにCookieを追加
                response.addCookie(cookie);

                return Mono.just(createResponse("ログイン成功", HttpStatus.OK));
            })
            .defaultIfEmpty(createResponse("ユーザー名またはパスワードが正しくありません。", HttpStatus.UNAUTHORIZED));
    }

    // --- ★NEW: ログアウト処理 ---
    @PostMapping("/logout")
    public Mono<ResponseEntity<Map<String, String>>> logout(ServerHttpResponse response) {
        // 有効期限0のCookieを上書きして削除させる
        ResponseCookie cookie = ResponseCookie.from("authToken", "")
            .httpOnly(true).secure(true).sameSite("Lax").path("/").maxAge(0).build();
        response.addCookie(cookie);
        return Mono.just(createResponse("ログアウトしました", HttpStatus.OK));
    }

    // --- 2. 新規会員登録処理 ---
    @PostMapping("/register")
    public Mono<ResponseEntity<Map<String, String>>> register(@RequestBody @NonNull AuthRequest request) {
        
        String username = request.getUsername();
        String email = request.getEmail();
        String password = request.getPassword();

        if (username == null || email == null || password == null) {
             return Mono.just(createResponse("必須項目（ID, Email, Password）が入力されていません。", HttpStatus.BAD_REQUEST));
        }
        if (username.equals(password)) {
            return Mono.just(createResponse("IDと同じパスワードは使用できません。", HttpStatus.BAD_REQUEST));
        }
        if (!email.contains("@") || !email.contains(".")) {
             return Mono.just(createResponse("有効なメールアドレスを入力してください。", HttpStatus.BAD_REQUEST));
        }
        
        String regex = "^(?=.*[a-z])(?=.*[A-Z])(?=.*[0-9])(?=.*[!@#$%^&*]).{8,}$";
        if (!password.matches(regex)) {
             return Mono.just(createResponse("パスワードは8文字以上で、大文字・小文字・数字・記号(!@#$%^&*)を含めてください。", HttpStatus.BAD_REQUEST));
        }

        return userRepository.findByUsername(username)
            .flatMap(u -> Mono.just(createResponse("このユーザーIDは既に使用されています", HttpStatus.BAD_REQUEST)))
            .switchIfEmpty(
                userRepository.findByEmail(email)
                    .flatMap(u -> Mono.just(createResponse("このメールアドレスは既に登録されています", HttpStatus.BAD_REQUEST)))
                    .switchIfEmpty(Mono.defer(() -> {
                        User newUser = new User();
                        newUser.setUsername(username);
                        newUser.setEmail(email);
                        newUser.setPassword(passwordEncoder.encode(password));
                        newUser.setRoles("ROLE_USER");
                        newUser.setPlanType("FREE");
                        
                        newUser.setIsVerified(false);
                        String token = UUID.randomUUID().toString();
                        newUser.setVerificationToken(token);
                        
                        return userRepository.save(newUser)
                            .flatMap(savedUser -> {
                                sendEmailWebhook("register", n8nVerifyEmailWebhookUrl, savedUser, "verification_token", token)
                                    .subscribe();

                                return Mono.just(createResponse("仮登録が完了しました。送信されたメール内のリンクをクリックして認証を完了してください。", HttpStatus.OK));
                            });
                    }))
            );
    }

    // --- メール認証実行API ---
    @PostMapping("/verify-email")
    public Mono<ResponseEntity<Map<String, String>>> verifyEmail(@RequestParam("token") @NonNull String token) {
        if (token.isEmpty()) {
            return Mono.just(createResponse("トークンが無効です", HttpStatus.BAD_REQUEST));
        }

        return userRepository.findByVerificationToken(token) 
            .flatMap(user -> {
                if (Boolean.TRUE.equals(user.getIsVerified())) {
                    return Mono.just(createResponse("既に認証済みです。ログインしてください。", HttpStatus.OK));
                }
                
                user.setIsVerified(true);
                user.setVerificationToken(null);

                return userRepository.save(user)
                    .map(saved -> createResponse("メール認証が完了しました！", HttpStatus.OK));
            })
            .switchIfEmpty(Mono.just(createResponse("無効なトークンか、期限切れです。", HttpStatus.BAD_REQUEST)));
    }
    
    // --- 3. パスワードリセット要求 ---
    @PostMapping("/forgot-password")
    public Mono<ResponseEntity<Map<String, String>>> forgotPassword(@RequestBody @NonNull Map<String, String> request) {
        String email = request.get("email");
        if (email == null || email.isEmpty()) {
            return Mono.just(createResponse("メールアドレスを入力してください", HttpStatus.BAD_REQUEST));
        }

        return userRepository.findByEmail(email)
            .flatMap(user -> {
                String token = UUID.randomUUID().toString();
                user.setResetPasswordToken(token);
                user.setResetPasswordExpiresAt(LocalDateTime.now().plusHours(1));

                return userRepository.save(user)
                    .flatMap(savedUser -> sendEmailWebhook("forgot-password", n8nEmailWebhookUrl, savedUser, "resetToken", token)
                        .thenReturn(createResponse(FORGOT_PASSWORD_UNIFORM_MESSAGE, HttpStatus.OK)));
            })
            .switchIfEmpty(Mono.just(createResponse(FORGOT_PASSWORD_UNIFORM_MESSAGE, HttpStatus.OK)));
    }

    // --- 4. パスワードリセット実行 ---
    @PostMapping("/reset-password")
    public Mono<ResponseEntity<Map<String, String>>> resetPassword(@RequestBody @NonNull Map<String, String> request) {
        String token = request.get("token");
        String newPassword = request.get("password");

        if (token == null || newPassword == null) {
            return Mono.just(createResponse("情報が不足しています", HttpStatus.BAD_REQUEST));
        }
        
        String regex = "^(?=.*[a-z])(?=.*[A-Z])(?=.*[0-9])(?=.*[!@#$%^&*]).{8,}$";
        if (!newPassword.matches(regex)) {
             return Mono.just(createResponse("パスワードは8文字以上で、大文字・小文字・数字・記号(!@#$%^&*)を含めてください。", HttpStatus.BAD_REQUEST));
        }

        return userRepository.findByResetPasswordToken(token)
            .flatMap(user -> {
                if (user.getResetPasswordExpiresAt().isBefore(LocalDateTime.now())) {
                    return Mono.just(createResponse("リンクの有効期限が切れています。もう一度リクエストしてください。", HttpStatus.BAD_REQUEST));
                }

                user.setPassword(passwordEncoder.encode(newPassword));
                user.setResetPasswordToken(null);
                user.setResetPasswordExpiresAt(null);

                return userRepository.save(user)
                    .map(saved -> createResponse("パスワードが正常に変更されました。新しいパスワードでログインしてください。", HttpStatus.OK));
            })
            .switchIfEmpty(Mono.just(createResponse("無効なリクエストです。", HttpStatus.BAD_REQUEST)));
    }

    // --- 5. 認証メール再送用API ---
    @PostMapping("/resend-verification")
    public Mono<ResponseEntity<Map<String, String>>> resendVerification(@RequestBody @NonNull Map<String, String> request) {
        String email = request.get("email");
        
        if (email == null || email.isEmpty()) {
            return Mono.just(createResponse("メールアドレスを入力してください", HttpStatus.BAD_REQUEST));
        }

        return userRepository.findByEmail(email)
            .flatMap(user -> {
                if (Boolean.TRUE.equals(user.getIsVerified())) {
                    return Mono.just(createResponse(RESEND_VERIFICATION_UNIFORM_MESSAGE, HttpStatus.OK));
                }

                String newToken = UUID.randomUUID().toString();
                user.setVerificationToken(newToken);

                return userRepository.save(user)
                    .flatMap(savedUser -> {
                        sendEmailWebhook("resend-verification", n8nVerifyEmailWebhookUrl, savedUser, "verification_token", newToken)
                            .subscribe();

                        return Mono.just(createResponse(RESEND_VERIFICATION_UNIFORM_MESSAGE, HttpStatus.OK));
                    });
            })
            .switchIfEmpty(Mono.just(createResponse(RESEND_VERIFICATION_UNIFORM_MESSAGE, HttpStatus.OK)));
    }

    // --- 自分のユーザー情報を取得するAPI ---
    // ★修正: ここにも produces を追加して文字化けを防止！
    @org.springframework.web.bind.annotation.GetMapping(value = "/me", produces = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<Map<String, Object>>> getMyInfo(Principal principal) {
        if (principal == null) {
            return Mono.just(new ResponseEntity<>(Objects.requireNonNull(HttpStatus.UNAUTHORIZED))); // ★ラップ
        }

        String username = principal.getName();

        return userRepository.findByUsername(username)
            .map(user -> {
                Map<String, Object> response = new java.util.HashMap<>();
                response.put("username", user.getUsername());
                response.put("email", user.getEmail());
                response.put("plan", user.getPlanType()); 
                response.put("isPremium", user.getPremium());
                
                return new ResponseEntity<>(Objects.requireNonNull(response), Objects.requireNonNull(HttpStatus.OK));
            })
            .defaultIfEmpty(new ResponseEntity<>(Objects.requireNonNull(HttpStatus.NOT_FOUND))); // ★ラップ
    }

    // --- DTO ---
    public static class AuthRequest {
        private String username;
        private String email;
        private String password;

        public AuthRequest() {}
        public String getUsername() { return username; }
        public void setUsername(String username) { this.username = username; }
        public String getEmail() { return email; }
        public void setEmail(String email) { this.email = email; }
        public String getPassword() { return password; }
        public void setPassword(String password) { this.password = password; }
    }
}
