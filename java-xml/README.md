# Java XML component (first slice: validation)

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

## Not done yet (the rest of the Java agent)
1. **Builder port:** `ctr_fincen_xml.py` (about 640 lines: party/activity mapping, channel indicators, conductor rules, synthetic ID masking, whole dollars). Plan: JAXB classes
   generated from the XSD, then a Java builder that must produce XML equal (canonical form) to the Python output for the 13-scenario and 100-transaction fixtures.
2. **Business-rule checks** (`validate_ctrx_business_rules`) and acknowledgement parsing/simulation (`ctr_fincen_ack.py`).
3. **A2A wrapper:** this server speaks plain JSON over HTTP, not A2A. Wrapping it as an A2A agent (agent card, task messages) needs the A2A Java SDK, whose current API was not checked.
4. A Maven/Gradle build and the bank's CI/image rules.
