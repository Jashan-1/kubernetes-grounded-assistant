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
    # an uncovered version that is only background gets no "Not covered" note
    ("we needed a feature gate for swap on 1.30, on 1.36 is it still required?", ["1.36"], []),
    ("our charts were written for 1.29. do they need changes for 1.38?", ["1.38"], []),
    ("this cronjob ran fine in 1.33 but on 1.37 it never starts", ["1.37"], []),
    ("we upgraded from 1.33 to 1.36 and now kubelet will not start", ["1.36"], []),
    ("cluster was on 1.31, now 1.35. where did the flag go", ["1.35"], []),
    ("we moved from 1.32, on 1.36 now. how do I set swap?", ["1.36"], []),
    ("back on 1.32 psp was gone already, what replaces it", ["1.38"], []),
    ("this used to work in 1.33, why does it fail now", ["1.38"], []),
    # an uncovered version that is really asked about keeps it
    ("does swap work in 1.34 and 1.36?", ["1.36"], ["1.34"]),
    ("is it on by default in 1.33, 1.34 and 1.35", ["1.35"], ["1.33", "1.34"]),
    ("does swap work in 1.34? we also have 1.36 clusters", ["1.36"], ["1.34"]),
    ("is swap stable in 1.36? what about 1.34?", ["1.36"], ["1.34"]),
    ("we're still on 1.34, was swap added in 1.36?", ["1.36"], ["1.34"]),
    ("swap was off on 1.32, is the default the same on 1.37?", ["1.37"], ["1.32"]),
    ("what changed for people who upgraded from 1.33 to 1.36", ["1.35", "1.36"], ["1.33", "1.34"]),
    ("how do I upgrade from 1.34 to 1.35", ["1.35"], ["1.34"]),
    ("how do i move a cluster from 1.31 to 1.32", [], ["1.31", "1.32"]),
    ("what was the default in 1.34?", [], ["1.34"]),
    ("has swap moved from alpha in 1.34", [], ["1.34"]),
    # new sentences, written after the rule
    ("In 1.33 I had to set a flag for this. Is that also true for 1.36?", ["1.36"], []),
    ("I followed a 1.29 tutorial but my cluster is 1.37 and the apply fails", ["1.37"], []),
    ("does v1.34.2 have this bug? I am on v1.36.1", ["1.36"], ["1.34"]),
    ("how did this behave in 1.34 compared to now", [], ["1.34"]),
    ("upgrading from 1.34 to 1.36, which gates disappear", ["1.35", "1.36"], ["1.34"]),
    ("we are on 1.34, how do I drain a node", [], ["1.34"]),
    # what a release did, or will do, is a question about that release. When one named thing happened is history
    ("what graduates to beta in 1.40", [], ["1.40"]),
    ("will the in-tree cephfs driver be removed in 1.39?", [], ["1.39"]),
    ("which apis were removed in 1.32", [], ["1.32"]),
    ("what got deprecated in v1.34?", [], ["1.34"]),
    ("which feature gates went GA in 1.33", [], ["1.33"]),
    ("how do I go about resizing a volume in 1.34", [], ["1.34"]),
    ("does the deprecated --container-runtime flag still work in 1.33", [], ["1.33"]),
    ("what do I need to check before upgrading to 1.34", [], ["1.34"]),
    ("was the PodSecurityPolicy api removed in 1.25?", ["1.38"], []),
    ("kubernetes deprecated PSP in 1.21, what do I use now", ["1.38"], []),
    ("did ephemeral containers go stable in 1.25", ["1.38"], []),
    ("what replaces dockershim, which was removed in 1.24?", ["1.38"], []),
    ("why was dockershim removed in 1.24", ["1.38"], []),
    ("is cgroup v2 on by default since kubernetes 1.25?", ["1.38"], []),
    ("kubectl debug was introduced in 1.18, how do I use it", ["1.38"], []),
    ("does the deprecated --register-schedulable flag still work in 1.36", ["1.36"], []),
    ("after upgrading to 1.36 my node is NotReady, why", ["1.36"], []),
    ("which features went stable in 1.37", ["1.37"], []),
    ("was the gate removed in 1.36?", ["1.38"], []),
    ("what are the features added in 1.34", [], ["1.34"]),
    ("list features that became stable in 1.34", [], ["1.34"]),
    ("when was the api which was removed in 1.22 replaced", ["1.38"], []),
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


def test_a_version_in_hindi_digits_counts():
    assert resolve("Kubernetes १.३६ में ConfigMap क्या है?") == (["1.36"], [], False)
