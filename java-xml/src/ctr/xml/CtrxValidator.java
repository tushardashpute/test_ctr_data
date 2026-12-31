package ctr.xml;

import java.io.File;
import java.io.StringReader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import javax.xml.XMLConstants;
import javax.xml.transform.Source;
import javax.xml.transform.stream.StreamSource;
import javax.xml.validation.Schema;
import javax.xml.validation.SchemaFactory;
import javax.xml.validation.Validator;
import org.w3c.dom.ls.LSInput;
import org.w3c.dom.ls.LSResourceResolver;
import org.xml.sax.ErrorHandler;
import org.xml.sax.SAXException;
import org.xml.sax.SAXParseException;

/**
 * Validates FinCEN CTRX / acknowledgement XML against the official, unmodified XSDs using only the JDK.
 * The published XSDs import each other by remote URL; those URLs are mapped to the local copies in schemas/fincen
 * and anything else is refused, so nothing is ever fetched from the network.
 */
public final class CtrxValidator {
    public static final String CTR_SCHEMA = "EFL_CTRXBatchSchema.xsd";
    public static final String ACK_SCHEMA = "EFL_BatchAcknowledgementSchema.xsd";
    private static final Map<String, String> KNOWN_IMPORTS = Map.of(
        "https://www.fincen.gov/base/BSA_XML_2.0.xsd", "BSA_XML_2.0.xsd",
        "https://www.fincen.gov/sites/default/files/schema/base/BSA_XML_2.0.xsd", "BSA_XML_2.0.xsd",
        "https://www.fincen.gov/codes", "FinCENReferenceCodes.xsd",
        "https://www.fincen.gov/system/files/schema/base/Schema/ISM/IC-ISM.xsd", "Schema/ISM/IC-ISM.xsd");

    public record Problem(int line, int column, String message) {}
    public record Result(String file, boolean valid, List<Problem> errors) {}

    private final Path schemaDir;
    private final Map<String, Schema> cache = new java.util.concurrent.ConcurrentHashMap<>();

    public CtrxValidator(Path schemaDir) {
        this.schemaDir = schemaDir.toAbsolutePath().normalize();
    }

    private Schema schema(String name) throws SAXException {
        Schema existing = cache.get(name);
        if (existing != null) return existing;
        SchemaFactory factory = SchemaFactory.newInstance(XMLConstants.W3C_XML_SCHEMA_NS_URI);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setResourceResolver(new LocalOnlyResolver(schemaDir));
        Schema built = factory.newSchema(new StreamSource(schemaDir.resolve(name).toFile()));
        cache.put(name, built);
        return built;
    }

    public Result validate(Path xml, String schemaName) throws Exception {
        String text = Files.readString(xml);
        return validateText(xml.toString(), text, schemaName);
    }

    public Result validateText(String label, String xml, String schemaName) throws Exception {
        List<Problem> errors = new ArrayList<>();
        Validator validator = schema(schemaName).newValidator();
        validator.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        validator.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        validator.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        validator.setErrorHandler(new ErrorHandler() {
            public void warning(SAXParseException e) {}
            public void error(SAXParseException e) { errors.add(new Problem(e.getLineNumber(), e.getColumnNumber(), e.getMessage())); }
            public void fatalError(SAXParseException e) throws SAXException { errors.add(new Problem(e.getLineNumber(), e.getColumnNumber(), e.getMessage())); throw e; }
        });
        try {
            validator.validate(new StreamSource(new StringReader(xml)));
        } catch (SAXParseException fatal) {
            // already recorded by the handler
        }
        return new Result(label, errors.isEmpty(), errors);
    }

    public static String json(Result r) {
        StringBuilder b = new StringBuilder("{\"file\":").append(quote(r.file())).append(",\"valid\":").append(r.valid()).append(",\"errors\":[");
        for (int i = 0; i < r.errors().size(); i++) {
            Problem p = r.errors().get(i);
            if (i > 0) b.append(',');
            b.append("{\"line\":").append(p.line()).append(",\"column\":").append(p.column()).append(",\"message\":").append(quote(p.message())).append('}');
        }
        return b.append("]}").toString();
    }

    static String quote(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                default -> { if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c); }
            }
        }
        return b.append('"').toString();
    }

    /** Maps the known remote import URLs to local files; refuses everything else. */
    private static final class LocalOnlyResolver implements LSResourceResolver {
        private final Path dir;
        LocalOnlyResolver(Path dir) { this.dir = dir; }
        public LSInput resolveResource(String type, String namespace, String publicId, String systemId, String baseUri) {
            if (systemId == null) throw new IllegalStateException("Schema import without a location");
            Path file;
            String known = KNOWN_IMPORTS.get(systemId);
            if (known != null) {
                file = dir.resolve(known).normalize();
            } else if (!systemId.contains("://") || systemId.startsWith("file:")) {
                // a relative include: resolve against the (local) file that contains it
                java.net.URI base = baseUri != null && baseUri.startsWith("file:") ? java.net.URI.create(baseUri) : dir.toUri();
                file = Path.of(base.resolve(systemId.replace(" ", "%20")));
            } else {
                throw new IllegalStateException("Refusing to load schema from " + systemId);
            }
            file = file.normalize();
            if (!file.startsWith(dir) || !file.toFile().isFile()) throw new IllegalStateException("Schema file not found: " + systemId);
            return new FileInput(file.toFile(), file.toUri().toString());
        }
    }

    private static final class FileInput implements LSInput {
        private final File file; private final String systemId;
        FileInput(File file, String systemId) { this.file = file; this.systemId = systemId; }
        public java.io.Reader getCharacterStream() { return null; }
        public void setCharacterStream(java.io.Reader r) {}
        public java.io.InputStream getByteStream() {
            try { return new java.io.FileInputStream(file); } catch (java.io.IOException e) { throw new IllegalStateException(e); }
        }
        public void setByteStream(java.io.InputStream s) {}
        public String getStringData() { return null; }
        public void setStringData(String s) {}
        public String getSystemId() { return systemId; }
        public void setSystemId(String s) {}
        public String getPublicId() { return null; }
        public void setPublicId(String s) {}
        public String getBaseURI() { return null; }
        public void setBaseURI(String s) {}
        public String getEncoding() { return null; }
        public void setEncoding(String s) {}
        public boolean getCertifiedText() { return false; }
        public void setCertifiedText(boolean b) {}
    }

    /** CLI: java -cp out ctr.xml.CtrxValidator SCHEMA_DIR ctrx|ack file.xml... ; prints one JSON line per file, exit 1 if any is invalid. */
    public static void main(String[] args) throws Exception {
        if (args.length < 3) { System.err.println("usage: CtrxValidator SCHEMA_DIR ctrx|ack FILE..."); System.exit(2); }
        CtrxValidator v = new CtrxValidator(Path.of(args[0]));
        String schema = args[1].equals("ack") ? ACK_SCHEMA : CTR_SCHEMA;
        boolean allValid = true;
        for (int i = 2; i < args.length; i++) {
            Result r = v.validate(Path.of(args[i]), schema);
            allValid &= r.valid();
            System.out.println(json(r));
        }
        System.exit(allValid ? 0 : 1);
    }
}
