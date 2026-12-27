import hashlib

import ctr_registry as reg


def _manifest(tmp_path, recorded_hash, create=True, content=b"official text"):
    root = tmp_path / "docs"
    (root / "fincen").mkdir(parents=True)
    if create:
        (root / "fincen" / "guide.pdf").write_bytes(content)
    manifest = root / "MANIFEST.md"
    manifest.write_text(
        "| Relative path | Source URL | Version | SHA-256 | Intake status |\n|---|---|---|---|---|\n"
        f"| `fincen/guide.pdf` | https://example.gov/guide.pdf | 1.0 | `{recorded_hash}` | Ingested |\n"
        "| `regulations/31_cfr_1010_311.pdf` | Current official regulation text | | | Not provided |\n",
        encoding="utf-8",
    )
    return manifest, root


def test_matching_hash_is_verified(tmp_path):
    good = hashlib.sha256(b"official text").hexdigest()
    manifest, root = _manifest(tmp_path, good)
    rows = {r["path"]: r for r in reg.verify_documents(manifest, root)}
    assert rows["fincen/guide.pdf"]["status"] == reg.ON_FILE
    assert rows["fincen/guide.pdf"]["documentType"] == "OFFICIAL_GUIDANCE"


def test_modified_document_is_flagged_not_trusted(tmp_path):
    good = hashlib.sha256(b"official text").hexdigest()
    manifest, root = _manifest(tmp_path, good, content=b"tampered text")
    rows = {r["path"]: r for r in reg.verify_documents(manifest, root)}
    assert rows["fincen/guide.pdf"]["status"] == reg.HASH_MISMATCH


def test_missing_and_not_provided_documents_are_reported_as_missing(tmp_path):
    manifest, root = _manifest(tmp_path, "abc", create=False)
    rows = {r["path"]: r for r in reg.verify_documents(manifest, root)}
    assert rows["fincen/guide.pdf"]["status"] == reg.MISSING
    assert rows["regulations/31_cfr_1010_311.pdf"]["status"] == reg.MISSING
    assert rows["regulations/31_cfr_1010_311.pdf"]["documentType"] == "OFFICIAL_REGULATION"


def test_rule_whose_source_is_missing_is_not_shown_as_sourced():
    docs = [{"path": "regulations/31_cfr_1010_311.pdf", "status": reg.MISSING, "actualSha256": ""}]
    rows = {r["ruleId"]: r for r in reg.trace(docs)}
    assert rows["CTR001"]["evidence"] == reg.MISSING
    assert rows["CTR013"]["evidence"] == "NOT_APPLICABLE"


def test_every_spec_rule_has_an_entry_and_atm_night_are_honestly_partial():
    ids = [r["id"] for r in reg.RULES]
    assert ids == [f"CTR{n:03d}" for n in range(1, 16)]
    status = {r["id"]: r["implemented"] for r in reg.RULES}
    assert status["CTR011"] == status["CTR012"] == "PARTIAL"


def test_real_repository_manifest_has_no_hash_mismatch():
    assert all(r["status"] != reg.HASH_MISMATCH for r in reg.verify_documents())
