from adk_flow_okf import split_frontmatter


def test_split_frontmatter_reads_type() -> None:
    text = "---\ntype: Note\ntitle: t\nstatus: draft\n---\n\nbody\n"
    meta, body, err = split_frontmatter(text)
    assert err is None
    assert meta["type"] == "Note"
    assert "body" in body
