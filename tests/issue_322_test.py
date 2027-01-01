# Issue #322: a metadata definition's constraint must test the element its
# application annotates.
#
# ``metadata tag : Tag about note`` binds the definition's
# ``annotatedElement`` redefinition to the element ``note`` is about.  On
# 0.119.2 the type test read the definition's own typing
# (``KerML::Root::Comment``) instead, so ``annotatedElement.annotatedElement
# istype SysML::Systems::PartDefinition`` was ``False`` whichever element the
# comment named.  The second hop now resolves through the application.

import pytest

import sysmlpy

SRC = """\
package P {
    metadata def Tag {
        :>> annotatedElement : KerML::Root::Comment;
        assert constraint isPartDef {
            annotatedElement.annotatedElement istype SysML::Systems::PartDefinition
        }
    }
    part def Device;
    part unit : Device;
    comment note about {target} /* Example */
    metadata tag : Tag about note;
}
"""

UNUSED = """\
package P {
    metadata def Tag {
        :>> annotatedElement : KerML::Root::Comment;
        assert constraint isPartDef {
            annotatedElement.annotatedElement istype SysML::Systems::PartDefinition
        }
    }
    part def Device;
}
"""


def _rows(source):
    return {
        r.qualified_name: (r.value, r.reason)
        for r in sysmlpy.check_constraints(sysmlpy.loads(source)).results
    }


@pytest.mark.parametrize("target, want", [("Device", True), ("unit", False)])
def test_issue_322_application_binds_the_annotated_element(target, want):
    rows = _rows(SRC.replace("{target}", target))

    assert rows["P::Tag::isPartDef"] == (want, None), rows


def test_issue_322_the_first_hop_is_the_comment():
    """``annotatedElement`` is the comment the metadata is applied to."""
    source = """\
package P {
    metadata def Tag {
        :>> annotatedElement : KerML::Root::Comment;
        assert constraint onlyComments {
            annotatedElement istype KerML::Root::Comment
        }
    }
    part def Device;
    comment note about Device /* Example */
    metadata tag : Tag about note;
}
"""
    rows = _rows(source)

    assert rows["P::Tag::onlyComments"] == (True, None), rows


def test_issue_322_unapplied_definition_is_not_true():
    """No application means no target: the row must not claim ``True``."""
    rows = _rows(UNUSED)

    assert rows["P::Tag::isPartDef"][0] is not True, rows
