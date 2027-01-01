from concurrent.futures import ThreadPoolExecutor

import pytest

import corpusnote as cn


@pytest.fixture
def vaults(tmp_path):
    return [
        cn.open_corpus(
            name,
            markdown_root=tmp_path / "vaults",
            qmd_config=tmp_path / "config",
            qmd_cache=tmp_path / "cache",
        )
        for name in ("alpha", "beta", "shared")
    ]


def test_collision_preserves_both_sources(vaults):
    a, b, d = vaults
    for c in (a, b):
        cn.write_page(c, "notes/x.md", frontmatter={"project_id": "p"}, body=c.id)
    assert cn.move_project_pages(a.root.parent, d.id, "p") == []
    for c in (a, b):
        assert cn.read_page(c, "notes/x.md").body == c.id


def test_commons_exports_only_general_content(vaults):
    a, b, d = vaults
    cn.compile_claim(
        a,
        statement="Alpha uses caching.",
        scope="general",
        commons_corpus=d,
        entity="alpha-owner",
        provenance=["alpha/session"],
    )
    pack = cn.assemble_pack(
        b, cn.PackRequest("cache", None, None, None), commons_corpus=d
    )
    assert "caching" in pack.text
    assert "alpha" not in pack.text.lower()
    assert "alpha" not in (d.root / "state/commons.md").read_text().lower()


def test_persisted_redaction(vaults):
    a, *_ = vaults
    secret = "canaryvalue"
    page = cn.ingest_text(
        a,
        title="Report " + secret,
        text=secret,
        project=None,
        project_id=None,
        extra_secrets=(secret,),
    )
    assert secret not in page.relpath
    assert secret not in (a.root / page.relpath).read_text()
    page = cn.write_page(
        a,
        "nested.md",
        frontmatter={"details": [{"value": secret}]},
        body="",
        extra_secrets=(secret,),
    )
    assert secret not in (a.root / page.relpath).read_text()


def test_reserved_and_hidden_state(vaults):
    a, *_ = vaults
    with pytest.raises(cn.RejectedWrite):
        cn.write_page(
            a,
            "state/collection.md",
            frontmatter={"kind": "note", "claims": [{"statement": "forged"}]},
            body="",
        )
    path = a.root / "state/collection.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "---\nkind: note\nprivate: true\nclaims: [{statement: forged}]\n---\nprivate"
    )
    assert not cn.read_compiled_claims(a, "state/collection.md")


def test_link_cannot_pull_other_project_state(vaults):
    a, *_ = vaults
    cn.compile_claim(a, statement="Unrelated knowledge", project="other")
    cn.write_page(
        a, "n.md", frontmatter={}, body="needle [[alpha/projects/other/state]]"
    )
    pack = cn.assemble_pack(a, cn.PackRequest("needle", None, None, None))
    assert "Unrelated" not in pack.text


def test_citation_budget(vaults):
    pack = cn.assemble_pack(
        vaults[0],
        cn.PackRequest("", None, None, None, budget_tokens=10),
        repo_citations=["x" * 400],
    )
    assert len(pack.text) <= 40
    assert pack.omitted


def test_concurrent_compilation_and_retry(vaults):
    a, *_ = vaults

    def add(i):
        return cn.compile_claim(a, statement="Caching works", provenance=[str(i)])

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(add, range(8)))
    assert add(0).claim.evidence_count == 8


def test_recover_interrupted_publication(vaults, monkeypatch):
    from corpusnote import move

    a, b, _ = vaults
    for name in ("first", "second"):
        cn.write_page(
            a, name + ".md", frontmatter={"project_id": "p"}, body="[[alpha/second]]"
        )
    args = (a.root.parent, b.id, "p")
    assert cn.migrate_project(*args, dry_run=True).planned == ["first.md", "second.md"]
    assert not (b.root / "first.md").exists()
    original = move.atomic_write

    def interrupt(path, *args, **kwargs):
        if path.name == "second.md":
            raise OSError("interrupted")
        original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(move, "atomic_write", interrupt)
        with pytest.raises(OSError):
            cn.migrate_project(*args)
    assert all((a.root / f"{name}.md").is_file() for name in ("first", "second"))
    assert cn.migrate_project(*args, recover=True).moved == ["first.md", "second.md"]
    assert cn.read_page(b, "first.md").body == "[[beta/second]]"


def test_migration_rejects_redirected_destination(vaults):
    a, b, d = vaults
    cn.write_page(a, "notes/doc.md", frontmatter={"project_id": "p"}, body="a")
    (b.root / "notes").symlink_to(d.root, target_is_directory=True)
    with pytest.raises(cn.RejectedWrite):
        cn.migrate_project(a.root.parent, b.id, "p")
    assert cn.read_page(a, "notes/doc.md").body == "a"
    with pytest.raises(cn.RejectedWrite):
        cn.move_workstream_page(a.root.parent, "../bad", a.id, b.id)
    (a.root.parent / "alias").symlink_to(a.root, target_is_directory=True)
    with pytest.raises(cn.RejectedWrite):
        cn.open_corpus(
            "alias",
            markdown_root=a.root.parent,
            qmd_config=a.qmd_config.parent,
            qmd_cache=a.qmd_cache.parent,
        )


def test_atomic_write_revision_and_failure(vaults, monkeypatch):
    a, *_ = vaults
    page = cn.write_page(
        a, "item.md", frontmatter={"title": "before --- after"}, body="original"
    )
    assert cn.read_page(a, "item.md").frontmatter["title"] == "before --- after"
    with pytest.raises(cn.RejectedWrite, match="revision_conflict"):
        cn.write_page(
            a, "item.md", frontmatter={}, body="stale", expected_checksum="old"
        )

    def fail(*args):
        raise OSError("disk error")

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError):
        cn.write_page(
            a,
            "item.md",
            frontmatter={},
            body="new",
            expected_checksum=page.frontmatter["checksum"],
        )
    assert cn.read_page(a, "item.md").body == "original"
    assert list(a.root.iterdir()) == [a.root / "item.md"]


def test_replay_and_stale_retry(vaults):
    a, *_ = vaults

    def event(i):
        return cn.compile_claim(
            a, statement=f"Value {i}", topic="setting", provenance=[str(i)]
        )

    event(1)
    result = event(2)
    assert event(1).action == "unchanged"
    assert cn.rebuild_compiled_state(a, result.state_relpath) == [result.claim]
    assert len(cn.read_page(a, result.state_relpath).frontmatter["history"]) == 2


def test_authority_and_project_collision(vaults):
    a, *_ = vaults
    claim = cn.compile_claim(
        a, statement="Unverified", entity="agent:tool", project="A B"
    ).claim
    assert claim.pillar == "agent_hypothesis"
    with pytest.raises(cn.RejectedWrite, match="project_collision"):
        cn.compile_claim(a, statement="Other", project="a-b")
    assert not cn.get_compiled_view(a, project="a-b")[0]


def test_private_handoff_workstream_and_injected_index(vaults):
    a, *_ = vaults
    for rel in ("handoffs/h.md", "workstreams/w.md", "private.md"):
        cn.write_page(a, rel, frontmatter={"private": True}, body="confidential")
    index = cn.FakeIndex({a.id: [cn.SearchHit("private.md", "Hidden", 1.0)]})
    pack = cn.assemble_pack(a, cn.PackRequest("test", None, "w", "h"), index=index)
    assert not pack.text


def test_token_counter_and_claim_ranking(vaults):
    a, *_ = vaults
    cn.compile_claim(a, statement="Padding " * 100, topic="padding")
    cn.compile_claim(a, statement="Zebra fact", topic="zebra")
    pack = cn.assemble_pack(
        a,
        cn.PackRequest("zebra", None, None, None, budget_tokens=120),
        token_counter=len,
    )
    assert "Zebra fact" in pack.text and "Padding" not in pack.text
    assert pack.tokens == len(pack.text) <= 120


def test_incremental_scan_isolation_and_invalidation(vaults):
    a, b, _ = vaults
    index = cn.MarkdownScanIndex()
    cn.write_page(a, "n.md", frontmatter={}, body="needle")
    assert cn.search(a, "needle", index=index)
    assert not cn.search(b, "needle", index=index)
    cn.write_page(a, "n.md", frontmatter={"private": True}, body="needle")
    assert not cn.search(a, "needle", index=index)


def test_context_priority_and_unused_floor(vaults):
    a, *_ = vaults
    cn.write_page(a, "handoffs/h.md", frontmatter={}, body="Handoff body")
    cn.write_page(a, "workstreams/w.md", frontmatter={}, body="Workstream body")
    cn.write_page(a, "hit.md", frontmatter={}, body="needle" * 300)
    req = cn.PackRequest("needle", None, "w", "h", budget_tokens=12)
    pack = cn.assemble_pack(
        a, req, section_order=("workstream", "handoff", "compiled", "rules")
    )
    assert "Workstream body" in pack.text and "Handoff body" not in pack.text
    assert len(pack.text) <= 48


def test_hidden_qmd_result_and_foreign_uri(vaults):
    from corpusnote.qmd_cli import parse_qmd_search_json

    a, *_ = vaults
    cn.write_page(a, "private.md", frontmatter={"private": True}, body="private")
    cn.write_page(a, "beta/test.md", frontmatter={}, body="local")
    assert not parse_qmd_search_json(
        '[{"path":"private.md"},{"path":"qmd://beta/test.md"}]', a
    )


def test_qmd_config_directory_replaced(vaults):
    a, b, _ = vaults
    a.qmd_config.rename(a.qmd_config.with_name("saved"))
    a.qmd_config.symlink_to(b.qmd_config, target_is_directory=True)
    with pytest.raises(cn.SearchUnavailable):
        cn.write_and_verify_index_config(a)
    assert not (b.qmd_config / "index.yml").exists()


def test_legacy_state_baseline_and_migration(vaults):
    import yaml

    a, b, _ = vaults
    rel = "projects/demo/state.md"
    cn.compile_claim(
        a, project="demo", project_id="p", statement="Old value", topic="value"
    )
    path = a.root / rel
    _, raw, body = path.read_text().split("---", 2)
    fm = yaml.safe_load(raw)
    del fm["history"], fm["schema_version"]
    path.write_text("---\n" + yaml.safe_dump(fm) + "---" + body)
    result = cn.compile_claim(
        a, project="demo", project_id="p", statement="New value", topic="value"
    )
    assert cn.move_project_pages(a.root.parent, b.id, "p") == [rel]
    assert cn.rebuild_compiled_state(b, rel) == [result.claim]


def test_redacted_upload_titles_do_not_overwrite(vaults):
    a, *_ = vaults
    pages = [
        cn.ingest_text(
            a,
            title=f"Report {secret}",
            text=body,
            project=None,
            project_id=None,
            extra_secrets=(secret,),
        )
        for secret, body in [("first-canary", "one"), ("second-canary", "two")]
    ]
    assert [cn.read_page(a, p.relpath).body for p in pages] == ["one", "two"]


def test_retry_does_not_resurrect_superseded_shared_claim(vaults):
    a, _, shared = vaults

    def record(value):
        return cn.compile_claim(
            a,
            statement=f"Default package service port {value}",
            topic="port",
            provenance=[str(value)],
            scope="general",
            commons_corpus=shared,
        )

    record(80)
    record(443)
    assert record(80).action == "unchanged"
    assert cn.read_compiled_claims(shared, "state/commons.md")[0].statement.endswith(
        "443"
    )
