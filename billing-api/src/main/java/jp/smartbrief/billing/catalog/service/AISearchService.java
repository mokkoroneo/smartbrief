package jp.smartbrief.billing.catalog.service;

import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.stream.Collectors;

import org.springframework.stereotype.Service;
import org.springframework.web.reactive.function.client.WebClient;

import jp.smartbrief.billing.catalog.domain.Work;
import jp.smartbrief.billing.catalog.dto.RichSearchHit;
import jp.smartbrief.billing.catalog.repository.WorkRepository;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
@Slf4j
public class AISearchService {
    private static final int RESULT_LIMIT = 10;
    private static final String EXACT_TITLE = "EXACT_TITLE";
    private static final String SEMANTIC = "SEMANTIC";

    private final WorkRepository workRepository;
    private final WebClient webClient = WebClient.create("http://search-api:8081");

    public Flux<Work> searchBySemantics(String query) {
        Flux<Work> vectorMatches = webClient.get()
                .uri(uriBuilder -> uriBuilder.path("/search").queryParam("q", query).build())
                .retrieve()
                .bodyToMono(RichSearchHit[].class)
                .flatMapMany(this::mergeWithDatabaseData);
        String title = query.strip();
        Flux<Work> exactMatches = title.isEmpty() ? Flux.empty()
                : workRepository.findVisibleTranslationsByExactTitle(title, RESULT_LIMIT);

        return Mono.zip(exactMatches.collectList(), vectorMatches.collectList(), (exact, vector) -> {
                    Map<Integer, Work> byId = new LinkedHashMap<>();
                    exact.forEach(work -> {
                        work.setMatchType(EXACT_TITLE);
                        byId.put(work.getId(), work);
                    });
                    // Retain the title match position and use the version with vector metadata.
                    vector.forEach(work -> {
                        work.setMatchType(byId.containsKey(work.getId()) ? EXACT_TITLE : SEMANTIC);
                        byId.put(work.getId(), work);
                    });
                    return byId.values();
                })
                .flatMapIterable(Function.identity())
                .take(RESULT_LIMIT)
                .doOnError(e -> log.error("AI Search API Error: {}", e.getMessage()));
    }

    private Flux<Work> mergeWithDatabaseData(RichSearchHit[] searchHits) {
        Map<Integer, RichSearchHit> firstHitById = Arrays.stream(searchHits)
                .filter(Objects::nonNull)
                .filter(hit -> hit.id() != null)
                .collect(Collectors.toMap(hit -> hit.id().intValue(), Function.identity(), (first, next) -> first,
                        LinkedHashMap::new));
        if (firstHitById.isEmpty()) return Flux.empty();

        return workRepository.findVisibleWorksByIds(List.copyOf(firstHitById.keySet()))
                .collectMap(Work::getId)
                .flatMapMany(worksById -> Flux.fromIterable(firstHitById.entrySet())
                        .filter(entry -> worksById.containsKey(entry.getKey()))
                        .map(entry -> {
                            Work work = worksById.get(entry.getKey());
                            work.setAiReason(entry.getValue().aiReason());
                            work.setMatchScore(entry.getValue().score());
                            return work;
                        }));
    }
}
