package ctr.xml;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;

/**
 * Minimal HTTP service around CtrxValidator (JDK only). Plain JSON over HTTP, NOT the A2A protocol yet: wrapping it as an
 * A2A agent (agent card, task messages) is the next step and needs the A2A Java SDK.
 *
 *   GET  /health
 *   POST /validate?schema=ctrx|ack   body = XML (max 20 MB)  ->  {"file":..,"valid":..,"errors":[..]}
 * Binds to 127.0.0.1 unless CTR_XML_BIND is set.
 */
public final class ValidatorServer {
    private static final int MAX_BYTES = 20 * 1024 * 1024;

    public static void main(String[] args) throws Exception {
        Path schemas = Path.of(args.length > 0 ? args[0] : "schemas/fincen");
        int port = args.length > 1 ? Integer.parseInt(args[1]) : 8090;
        String bind = System.getenv().getOrDefault("CTR_XML_BIND", "127.0.0.1");
        CtrxValidator validator = new CtrxValidator(schemas);
        HttpServer server = HttpServer.create(new InetSocketAddress(bind, port), 0);
        server.createContext("/health", ex -> reply(ex, 200, "{\"status\":\"ok\"}"));
        server.createContext("/validate", ex -> {
            if (!"POST".equals(ex.getRequestMethod())) { reply(ex, 405, "{\"error\":\"POST only\"}"); return; }
            String query = ex.getRequestURI().getQuery();
            String schema = "ack".equals(query == null ? "" : query.replace("schema=", "")) ? CtrxValidator.ACK_SCHEMA : CtrxValidator.CTR_SCHEMA;
            byte[] body = read(ex.getRequestBody());
            if (body == null) { reply(ex, 413, "{\"error\":\"body too large\"}"); return; }
            try {
                reply(ex, 200, CtrxValidator.json(validator.validateText("request", new String(body, StandardCharsets.UTF_8), schema)));
            } catch (Exception e) {
                reply(ex, 400, "{\"error\":" + CtrxValidator.quote(String.valueOf(e.getMessage())) + "}");
            }
        });
        server.start();
        System.out.println("CTR XML validator listening on " + bind + ":" + port);
    }

    private static byte[] read(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) {
            out.write(buf, 0, n);
            if (out.size() > MAX_BYTES) return null;
        }
        return out.toByteArray();
    }

    private static void reply(HttpExchange ex, int status, String json) throws IOException {
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().set("Content-Type", "application/json");
        ex.sendResponseHeaders(status, bytes.length);
        try (var out = ex.getResponseBody()) { out.write(bytes); }
    }
}
