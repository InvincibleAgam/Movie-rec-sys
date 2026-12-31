package com.MovieRecSys.Movie;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.util.List;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import com.sun.net.httpserver.HttpServer;

class TwoTowerCandidateGeneratorTests {
    private static final String TWO_ITEMS = """
            {"items": [
              {"imdbId": "tt0110912", "movieId": 296, "title": "Pulp Fiction (1994)", "score": 0.91},
              {"imdbId": "tt0137523", "movieId": 2959, "title": "Fight Club (1999)", "score": 0.88}
            ], "ignored": []}
            """;

    private HttpServer server;
    private volatile String lastRequestBody;

    @AfterEach
    void stopServer() {
        if (server != null) {
            server.stop(0);
        }
    }

    @Test
    void returnsTheServiceRankingForTheUsersAnchors() throws IOException {
        TwoTowerCandidateGenerator generator = generatorFor(startServer(200, TWO_ITEMS));
        UserPreferenceProfile profile = new UserPreferenceProfile();
        profile.setAnchorImdbIds(List.of("tt0133093", "tt0109830"));

        List<String> candidates = generator.generateForUser(profile, 5);

        assertEquals(List.of("tt0110912", "tt0137523"), candidates);
        assertTrue(generator.providesModelRanking(), "its order should reach the ranker as a feature");
        assertTrue(lastRequestBody.contains("\"imdbIds\":[\"tt0133093\",\"tt0109830\"]"), lastRequestBody);
        assertTrue(lastRequestBody.contains("\"k\":5"), lastRequestBody);
    }

    @Test
    void returnsNothingWhenTheModelKnowsNoneOfTheAnchors() throws IOException {
        String coldStart = TWO_ITEMS.replace("\"ignored\": []", "\"ignored\": [\"tt15398776\"]");
        TwoTowerCandidateGenerator generator = generatorFor(startServer(200, coldStart));

        assertEquals(List.of(), generator.generateForMovie("tt15398776", 5));
    }

    @Test
    void returnsNothingOnAServerError() throws IOException {
        TwoTowerCandidateGenerator generator = generatorFor(startServer(500, "{\"detail\": \"boom\"}"));

        assertEquals(List.of(), generator.generateForMovie("tt0133093", 5));
    }

    @Test
    void returnsNothingWhenTheServiceIsDown() throws IOException {
        int closedPort;
        try (ServerSocket socket = new ServerSocket(0)) {
            closedPort = socket.getLocalPort();
        }
        TwoTowerCandidateGenerator generator = generatorFor("http://127.0.0.1:" + closedPort);

        assertEquals(List.of(), generator.generateForMovie("tt0133093", 5));
    }

    @Test
    void skipsTheCallForUsersWithoutAnchors() {
        TwoTowerCandidateGenerator generator = generatorFor("http://127.0.0.1:1");

        assertEquals(List.of(), generator.generateForUser(new UserPreferenceProfile(), 5));
    }

    private TwoTowerCandidateGenerator generatorFor(String baseUrl) {
        return new TwoTowerCandidateGenerator(baseUrl, 1000);
    }

    private String startServer(int status, String body) throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/recommend", exchange -> {
            lastRequestBody = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        server.start();
        return "http://127.0.0.1:" + server.getAddress().getPort();
    }
}
