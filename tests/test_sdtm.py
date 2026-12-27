import pytest

from ctr_sdtm import SdtmConfigError, SdtmDisabled, SdtmSubmitter, is_enabled, load_config

FULL = {
    "CTR_SDTM_ENABLED": "true", "CTR_SDTM_HOST": "sdtm.example.invalid", "CTR_SDTM_PORT": "22",
    "CTR_SDTM_USERNAME": "svc-user", "CTR_SDTM_PASSWORD": "s3cret-value",
    "CTR_SDTM_HOST_KEY_FINGERPRINT": "SHA256:abc", "CTR_SDTM_SUBMIT_DIR": "/in", "CTR_SDTM_ACK_DIR": "/out",
}


def test_disabled_by_default():
    assert not is_enabled({})
    with pytest.raises(SdtmDisabled):
        load_config({})
    with pytest.raises(SdtmDisabled):
        load_config({**FULL, "CTR_SDTM_ENABLED": "yes"})


def test_enabled_but_incomplete_is_rejected():
    for name in ("CTR_SDTM_HOST", "CTR_SDTM_HOST_KEY_FINGERPRINT", "CTR_SDTM_PASSWORD"):
        env = {k: v for k, v in FULL.items() if k != name}
        with pytest.raises(SdtmConfigError):
            load_config(env)
    with pytest.raises(SdtmConfigError):
        load_config({**FULL, "CTR_SDTM_HOST_KEY_FINGERPRINT": "no-prefix"})


def test_repr_hides_credentials_and_submit_needs_confirmation(tmp_path):
    submitter = SdtmSubmitter(load_config(FULL))
    assert "s3cret-value" not in repr(submitter) and "svc-user" not in repr(submitter)
    xml = tmp_path / "batch.xml"
    xml.write_text("<x/>")
    with pytest.raises(SdtmDisabled):
        submitter.submit(xml)  # no confirm_real_filing -> nothing is sent
