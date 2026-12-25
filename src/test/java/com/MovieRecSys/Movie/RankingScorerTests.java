package com.MovieRecSys.Movie;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

class RankingScorerTests {
    private final RankingScorer scorer =
            new RankingScorer(mock(CollaborativeFilteringService.class), new MovieSimilarityScorer());

    private final Movie source = movie("tt1", List.of("Sci-Fi", "Drama"));
    private final Movie candidate = movie("tt2", List.of("Sci-Fi", "Action"));

    @Test
    void theModelsTopPickGetsTheFullModelRankWeight() {
        RankingFeatures features = scorer.scoreForMovie(source, candidate, 1.0);

        assertEquals(RankingScorer.MODEL_RANK_WEIGHT, features.modelRank(), 1e-9);
        assertEquals(sumOfFeatures(features), features.totalScore(), 1e-9);
    }

    @Test
    void movieTheModelDidNotRetrieveGetsNoModelRank() {
        assertEquals(0.0, scorer.scoreForMovie(source, candidate).modelRank(), 1e-9);
        assertEquals(0.0, scorer.scoreForUser(new UserPreferenceProfile(), List.of(source), candidate).modelRank(), 1e-9);
    }

    @Test
    void personalizedScoringWeightsTheModelRankToo() {
        RankingFeatures features = scorer.scoreForUser(new UserPreferenceProfile(), List.of(source), candidate, 0.5);

        assertEquals(0.5 * RankingScorer.MODEL_RANK_WEIGHT, features.modelRank(), 1e-9);
        assertEquals(sumOfFeatures(features), features.totalScore(), 1e-9);
    }

    @Test
    void modelRanksFallLinearlyWithPositionAndKeepTheBestPlace() {
        Map<String, Double> ranks = new HashMap<>();

        RecommendationService.addModelRanks(ranks, List.of("a", "b", "c"), 4);
        RecommendationService.addModelRanks(ranks, List.of("c"), 4);

        assertEquals(1.0, ranks.get("a"), 1e-9);
        assertEquals(0.75, ranks.get("b"), 1e-9);
        assertEquals(1.0, ranks.get("c"), 1e-9);
    }

    private static double sumOfFeatures(RankingFeatures f) {
        return f.genreOverlap() + f.keywordOverlap() + f.castOverlap() + f.directorMatch()
                + f.collaborativeSignal() + f.ratingAffinity() + f.popularityBias() + f.recencyBoost()
                + f.explorationFactor() + f.preferenceAlignment() + f.modelRank();
    }

    private static Movie movie(String imdbId, List<String> genres) {
        Movie movie = new Movie();
        movie.setImdbId(imdbId);
        movie.setGenres(genres);
        return movie;
    }
}
