"""Issue #175: documentation locale tags are dropped."""

import sysmlpy


def test_documentation_keeps_locale():
    source = 'package P { attribute x { doc locale "en" /* Red */ doc locale "fr" /* Rouge */ } }'
    first = " ".join(sysmlpy.loads(source).dump().split())
    assert 'doc locale "en" /* Red */' in first
    assert 'doc locale "fr" /* Rouge */' in first
