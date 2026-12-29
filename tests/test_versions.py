import pytest

from kdocs.versions import resolve

ALL = ["1.35", "1.36", "1.37", "1.38"]


@pytest.mark.parametrize("question, versions, not_covered", [
    ("How do readiness probes work?", ["1.38"], []),
    ("How do readiness probes work in Kubernetes 1.36?", ["1.36"], []),
    ("v1.36 pod limits", ["1.36"], []),
    ("does 1.36.2 support this", ["1.36"], []),
    ("in kubernetes-1.37.x, what is a pod?", ["1.37"], []),
    ("Is it stable in 1.36.", ["1.36"], []),
    ("what does the latest version do", ["1.38"], []),
    ("Compare 1.35 and 1.38", ["1.35", "1.38"], []),
    ("What changed for Pods between 1.35 and 1.38?", ["1.35", "1.38"], []),
    ("what changed from 1.35 to 1.38", ALL, []),
    ("differences 1.36-1.38", ["1.36", "1.37", "1.38"], []),
    ("is this the same in all versions?", ALL, []),
    ("does every supported version have it", ALL, []),
    ("1.35 vs latest", ["1.35", "1.38"], []),
    ("what changed since 1.36?", ["1.36", "1.37", "1.38"], []),
    # only versions we do not have
    ("How does this work in Kubernetes 1.34?", [], ["1.34"]),
    ("what is new in v1.39", [], ["1.39"]),
    ("k8s 1.9 ingress", [], ["1.9"]),
    # partly covered
    ("what changed from 1.33 to 1.36", ["1.35", "1.36"], ["1.33", "1.34"]),
    ("compare 1.34 and 1.35", ["1.35"], ["1.34"]),
    # a version in the question is not always the version being asked about
    ("Has X been stable since 1.33?", ["1.38"], []),
    ("Has sidecar containers been stable since v1.33 of kubernetes?", ["1.38"], []),
    ("Was dockershim removed in 1.24?", ["1.38"], []),
    ("Was it deprecated before 1.30", ["1.38"], []),
    ("Has X been stable since 1.33 in 1.36?", ["1.36"], []),
    # numbers that are not Kubernetes versions
    ("why does nginx:1.14.2 crash", ["1.38"], []),
    ("pod with 1.25 CPU and 1.50 Gi", ["1.38"], []),
    ("node ip 10.1.36.4 not ready", ["1.38"], []),
    ("set current context and latest tag", ["1.38"], []),
    ("use 1.5 replicas?", ["1.38"], []),
    ("", ["1.38"], []),
])
def test_resolve(question, versions, not_covered):
    got = resolve(question)
    assert (got.versions, got.not_covered) == (versions, not_covered)


def test_assumed_only_when_no_version_was_given():
    assert resolve("how do probes work").assumed
    assert not resolve("how do probes work in the latest version").assumed
    assert not resolve("how do probes work in 1.38").assumed
