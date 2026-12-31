# Java XML component (validator and CTRX builder)

JDK-only (17 or later; built and tested with 25). No Maven/Gradle and no third-party libraries, so nothing extra to approve.

```bash
./java-xml/build.sh                                                   # compiles to java-xml/out
java -cp java-xml/out ctr.xml.CtrxValidator schemas/fincen ctrx data/sample_efile_draft.xml     # CLI, one JSON line per file
java -cp java-xml/out ctr.xml.CtrxValidator schemas/fincen ack data/sample_ack.xml
java -cp java-xml/out ctr.xml.ValidatorServer schemas/fincen 8090     # POST /validate?schema=ctrx|ack, GET /health (127.0.0.1)
```

- Validates against the **official, unmodified** FinCEN XSDs in `schemas/fincen`. The remote import URLs inside them are mapped to the local files and
  anything else is refused, so nothing is fetched from the network. DOCTYPE/external entities are not resolved.
- Contract test `tests/test_java_xml.py`: the Java and Python (lxml) validators reach the same verdict on the sample CTR, the acknowledgement and four broken variants;
  an external-entity file is rejected; the HTTP service is checked end to end. The test skips when no JDK is installed.

## Builder (renders the CTRX batch)
`CtrxBuilder` is a line-by-line port of `ctr_fincen_xml.build_ctrx_xml`. Python writes a JSON request (decisions, source records, filer configuration, filing date, via
`ctr_fincen_xml_java.build_request`); Java returns the XML and the metadata. Python still decides which cases are reportable and loads the data.

```bash
# Java is the default engine when a JDK is present (CTR_XML_ENGINE=auto); python forces Python, java is strict
CTR_XML_ENGINE=java python -m ctr_a2a.orchestrator --batch-id MY-BATCH --data data/ui_multidate --simulate-approval     # the e-file agent uses Java
java -cp java-xml/out ctr.xml.CtrxBuilder request.json out.xml                                                         # direct
```

`tests/test_java_xml_builder.py` requires **byte-identical** output to Python on `data/ui_multidate` (24 cases), `data/sample_100` (25) and `data/phase1` (35), plus an amendment, an empty batch
and special characters (`& < > " '` and non-ASCII). A full batch with `CTR_XML_ENGINE=java` also passed the Python XSD and business-rule validation. The build uses only the JDK
(a small JSON reader and an element writer that matches lxml's output), so there is no JAXB: it is not in the JDK any more, and Maven/Gradle are not installed here.

## Not done yet
1. **Business-rule checks** (`validate_ctrx_business_rules`) and acknowledgement parsing/simulation (`ctr_fincen_ack.py`) are still Python.
2. **A2A wrapper:** the validator server speaks plain JSON over HTTP, not A2A. Wrapping Java as an A2A agent (agent card, task messages) needs the A2A Java SDK, whose current API was not checked.
3. The 10,000 USD threshold is hard-coded in both builders (as in the Python reference); it should come from the rule configuration in both.
4. A Maven/Gradle build and the bank's CI/image rules.
