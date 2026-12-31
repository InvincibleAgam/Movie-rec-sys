package com.MovieRecSys.Movie;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Optional;

import org.bson.types.ObjectId;
import org.junit.jupiter.api.Test;

class RecommendationServiceTests {
    private final MovieRepository movieRepository = mock(MovieRepository.class);
    private final AuthService authService = mock(AuthService.class);
    private final RankingScorer rankingScorer;
    private final ContentSimilarityCandidateGenerator contentGen;
    private final CollaborativeCandidateGenerator collabGen;
    private final PopularInGenreCandidateGenerator popularGen;
    private final UserPreferenceProfileRepository userPreferenceProfileRepository = mock(UserPreferenceProfileRepository.class);
    private final RecommendationProfileProjector recommendationProfileProjector = mock(RecommendationProfileProjector.class);
    private final RecommendationCacheService recommendationCacheService = mock(RecommendationCacheService.class);

    RecommendationServiceTests() {
        MovieSimilarityScorer contentScorer = new MovieSimilarityScorer();
        CollaborativeFilteringService collabService = mock(CollaborativeFilteringService.class);
        RecommendationSnapshotService snapshotService = mock(RecommendationSnapshotService.class);

        this.rankingScorer = new RankingScorer(collabService, contentScorer);
        this.contentGen = new ContentSimilarityCandidateGenerator(snapshotService);
        this.collabGen = new CollaborativeCandidateGenerator(collabService);
        this.popularGen = new PopularInGenreCandidateGenerator(movieRepository);
    }

    private RecommendationService buildService() {
        return new RecommendationService(
                movieRepository,
                authService,
                rankingScorer,
                List.of(contentGen, collabGen, popularGen),
                userPreferenceProfileRepository,
                recommendationProfileProjector,
                recommendationCacheService
        );
    }

    @Test
    void recommendationsReturnResultsForValidMovie() {
        Movie source = movie("tt1", "Interstellar", "Christopher Nolan",
                List.of("Sci-Fi", "Drama"), List.of("space", "survival"), 4.8, 100);
        Movie similar = movie("tt2", "Inception", "Christopher Nolan",
                List.of("Sci-Fi", "Action"), List.of("mind-bending", "space"), 4.7, 95);
        Movie different = movie("tt3", "Whiplash", "Damien Chazelle",
                List.of("Drama", "Music"), List.of("jazz"), 4.8, 75);

        when(recommendationCacheService.movieRecommendationKey("tt1", 2)).thenReturn("movie:tt1:2");
        when(recommendationCacheService.getRecommendationIds("movie:tt1:2")).thenReturn(Optional.empty());
        when(movieRepository.findMovieByImdbId("tt1")).thenReturn(Optional.of(source));
        // Mock searchCatalog to avoid NPE in PopularInGenreCandidateGenerator
        when(movieRepository.searchCatalog(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyInt(), org.mockito.ArgumentMatchers.anyInt()))
                .thenReturn(new MovieCatalogPage(List.of(source, similar, different), 0, 10, 3, 1, false));
        // Mock findByImdbIdIn for candidate hydration in two-stage pipeline
        when(movieRepository.findByImdbIdIn(org.mockito.ArgumentMatchers.anyList()))
                .thenReturn(List.of(source, similar, different));
        // All generators return empty, so full catalog scan is used
        when(movieRepository.findAll()).thenReturn(List.of(source, similar, different));

        RecommendationService service = buildService();
        List<Movie> recommendations = service.recommendationsForMovie("tt1", 2);

        assertEquals(2, recommendations.size());
        // Source movie should be excluded from results
        recommendations.forEach(movie ->
                org.junit.jupiter.api.Assertions.assertNotEquals("tt1", movie.getImdbId(),
                        "Source movie should not appear in recommendations"));
    }

    @Test
    void theModelsPickOutranksAnIdenticalMovieOnTheMoviePage() {
        Movie source = movie("tt1", "Interstellar", "Christopher Nolan",
                List.of("Sci-Fi", "Drama"), List.of("space"), 4.8, 100);
        Movie twinA = movie("tt2", "Twin A", "Someone", List.of("Sci-Fi"), List.of("space"), 4.0, 40);
        Movie twinB = movie("tt3", "Twin B", "Someone", List.of("Sci-Fi"), List.of("space"), 4.0, 40);

        when(recommendationCacheService.movieRecommendationKey("tt1", 1)).thenReturn("movie:tt1:1");
        when(recommendationCacheService.getRecommendationIds("movie:tt1:1")).thenReturn(Optional.empty());
        when(movieRepository.findMovieByImdbId("tt1")).thenReturn(Optional.of(source));
        when(movieRepository.findByImdbIdIn(List.of("tt2", "tt3"))).thenReturn(List.of(twinA, twinB));

        RecommendationService service = serviceWith(
                fixedGenerator(List.of("tt2"), false), fixedGenerator(List.of("tt3"), true));

        // Only the model rank separates the twins; it is worth 3.0, more than the 0.8 exploration noise.
        assertEquals(List.of("tt3"), imdbIds(service.recommendationsForMovie("tt1", 1)));
    }

    @Test
    void theModelsPickOutranksAnIdenticalMovieForAUser() {
        Movie anchor = movie("tt1", "Interstellar", "Christopher Nolan",
                List.of("Sci-Fi", "Drama"), List.of("space"), 4.8, 100);
        Movie twinA = movie("tt2", "Twin A", "Someone", List.of("Sci-Fi"), List.of("space"), 4.0, 40);
        Movie twinB = movie("tt3", "Twin B", "Someone", List.of("Sci-Fi"), List.of("space"), 4.0, 40);
        AppUser user = new AppUser();
        user.setId(new ObjectId());
        UserPreferenceProfile profile = new UserPreferenceProfile();
        profile.setAnchorImdbIds(List.of("tt1"));

        when(authService.requireUser("Bearer token")).thenReturn(user);
        when(recommendationCacheService.personalizedRecommendationKey(user.getId(), 1)).thenReturn("user:1");
        when(recommendationCacheService.getRecommendationIds("user:1")).thenReturn(Optional.empty());
        when(userPreferenceProfileRepository.findByUserId(user.getId())).thenReturn(Optional.of(profile));
        when(movieRepository.findByImdbIdIn(List.of("tt2", "tt3"))).thenReturn(List.of(twinA, twinB));
        when(movieRepository.findByImdbIdIn(List.of("tt1"))).thenReturn(List.of(anchor));

        RecommendationService service = serviceWith(
                fixedGenerator(List.of("tt2"), false), fixedGenerator(List.of("tt3"), true));

        assertEquals(List.of("tt3"), imdbIds(service.personalizedRecommendations("Bearer token", 1)));
    }

    private RecommendationService serviceWith(CandidateGenerator... generators) {
        return new RecommendationService(
                movieRepository,
                authService,
                rankingScorer,
                List.of(generators),
                userPreferenceProfileRepository,
                recommendationProfileProjector,
                recommendationCacheService
        );
    }

    private static CandidateGenerator fixedGenerator(List<String> imdbIds, boolean modelRanked) {
        return new CandidateGenerator() {
            @Override
            public String name() {
                return modelRanked ? "fixed-model" : "fixed";
            }

            @Override
            public List<String> generateForMovie(String sourceImdbId, int limit) {
                return imdbIds;
            }

            @Override
            public List<String> generateForUser(UserPreferenceProfile profile, int limit) {
                return imdbIds;
            }

            @Override
            public boolean providesModelRanking() {
                return modelRanked;
            }
        };
    }

    private static List<String> imdbIds(List<Movie> movies) {
        return movies.stream().map(Movie::getImdbId).toList();
    }

    private Movie movie(
            String imdbId, String title, String director,
            List<String> genres, List<String> keywords,
            Double averageRating, Integer ratingCount
    ) {
        Movie movie = new Movie();
        movie.setImdbId(imdbId);
        movie.setTitle(title);
        movie.setDirector(director);
        movie.setGenres(genres);
        movie.setKeywords(keywords);
        movie.setAverageRating(averageRating);
        movie.setRatingCount(ratingCount);
        return movie;
    }
}
