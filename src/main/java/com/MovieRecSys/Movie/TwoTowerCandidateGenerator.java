package com.MovieRecSys.Movie;

import java.time.Duration;
import java.util.List;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

/**
 * Generates candidates from the two-tower retrieval model served by ml/movierec/serve.py:
 * the user tower embeds the anchor movies and a FAISS index returns the nearest movies.
 *
 * Enabled with app.recommendations.two-tower.enabled=true. The model is trained on MovieLens 1M,
 * so only catalog movies that exist there can act as anchors or come back as candidates.
 * Any failure (service down, timeout, bad response) yields no candidates, so the other
 * generators keep serving.
 *
 * Its result order is the model's ranking, which the ranker uses as a feature
 * (providesModelRanking). The service's raw cosine scores are not passed on: for a user's
 * top picks they sit within a few hundredths of each other, so they carry little ordering signal.
 */
@Component
@ConditionalOnProperty(name = "app.recommendations.two-tower.enabled", havingValue = "true", matchIfMissing = false)
public class TwoTowerCandidateGenerator implements CandidateGenerator {
    private static final Logger log = LoggerFactory.getLogger(TwoTowerCandidateGenerator.class);

    private final RestClient restClient;

    public TwoTowerCandidateGenerator(
            @Value("${app.recommendations.two-tower.base-url:http://localhost:8000}") String baseUrl,
            @Value("${app.recommendations.two-tower.timeout-ms:300}") long timeoutMs
    ) {
        SimpleClientHttpRequestFactory requestFactory = new SimpleClientHttpRequestFactory();
        requestFactory.setConnectTimeout(Duration.ofMillis(timeoutMs));
        requestFactory.setReadTimeout(Duration.ofMillis(timeoutMs));
        this.restClient = RestClient.builder()
                .baseUrl(baseUrl)
                .requestFactory(requestFactory)
                .build();
    }

    @Override
    public String name() {
        return "two-tower";
    }

    @Override
    public boolean providesModelRanking() {
        return true;
    }

    @Override
    public List<String> generateForMovie(String sourceImdbId, int limit) {
        return retrieve(List.of(sourceImdbId), limit);
    }

    @Override
    public List<String> generateForUser(UserPreferenceProfile profile, int limit) {
        if (profile.getAnchorImdbIds() == null || profile.getAnchorImdbIds().isEmpty()) {
            return List.of();
        }
        return retrieve(profile.getAnchorImdbIds(), limit);
    }

    private List<String> retrieve(List<String> anchorImdbIds, int limit) {
        try {
            RetrievalResponse response = restClient.post()
                    .uri("/v1/recommend")
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(new RetrievalRequest(anchorImdbIds, limit))
                    .retrieve()
                    .body(RetrievalResponse.class);
            if (response == null || response.items() == null) {
                return List.of();
            }
            // If the model knows none of the anchors it can only return a generic cold-start
            // list, which the popularity generator already covers.
            if (response.ignored() != null && response.ignored().size() >= anchorImdbIds.size()) {
                return List.of();
            }
            return response.items().stream()
                    .map(RetrievedMovie::imdbId)
                    .toList();
        } catch (RestClientException e) {
            log.warn("Two-tower retrieval unavailable, skipping it: {}", e.getMessage());
            return List.of();
        }
    }

    record RetrievalRequest(List<String> imdbIds, int k) {}

    @JsonIgnoreProperties(ignoreUnknown = true)
    record RetrievalResponse(List<RetrievedMovie> items, List<String> ignored) {}

    @JsonIgnoreProperties(ignoreUnknown = true)
    record RetrievedMovie(String imdbId, Integer movieId, String title, double score) {}
}
