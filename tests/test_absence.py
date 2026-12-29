import sys

from kdocs.ingest import ROOT

sys.path.insert(0, str(ROOT / "experiments"))
from absence import claims  # noqa: E402


def test_claims_about_what_the_docs_lack():
    for text in ("The docs do not specify a date.", "The docs suggest X, but they don’t give a command.", "The docs give no figure.",
                 "This is not documented."):
        assert claims(text), text
    for text in ("I did not find a date in the pages I checked.", "The docs say gRPC probes do not support TLS.", "NoSchedule does not evict Pods."):
        assert not claims(text), text
