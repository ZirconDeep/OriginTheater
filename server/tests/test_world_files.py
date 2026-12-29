"""Tests for file-operation validation and application."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from server.world import files
from server.world.files import FileEdit, FileWrite
from server.world.files.ops import validate_file_content


def concept(
    *,
    concept_type: str,
    title: str = "标题",
    description: str = "说明",
    body: str = "正文",
):
    return f"---\ntype: {concept_type}\ntitle: {title}\ndescription: {description}\n---\n\n{body}\n"


NARRATIVE = "plot/round-03/narrative.md"


@dataclass(frozen=True)
class Applied:
    """What one operation set produced, for the assertions in this module."""

    files: tuple[files.FileOp, ...]
    warnings: tuple[str, ...]
    narrative_missing: bool


def apply(ops, *, existing: dict[str, str] | None = None, narrative_path: str = NARRATIVE):
    store = dict(existing or {})
    effects: files.Effects = {}
    warnings: list[str] = []
    for op in ops:
        _label, dropped = files.apply_one(
            effects, op, narrative_path=narrative_path, read_file=lambda path: store.get(path)
        )
        warnings.extend(dropped)
    applied = files.to_file_ops(effects)
    narrative = effects.get(narrative_path, ("", None))[1]
    return Applied(
        files=applied,
        warnings=tuple(warnings),
        narrative_missing=narrative is None or not narrative.strip(),
    )


def test_write_creates_the_narrative_without_warning():
    result = apply([FileWrite(NARRATIVE, "正文\n")])

    assert result.narrative_missing is False
    assert result.warnings == ()
    assert result.files == (files.FileOp(NARRATIVE, "create", "正文\n"),)


def test_write_updates_an_existing_narrative():
    result = apply([FileWrite(NARRATIVE, "新正文")], existing={NARRATIVE: "旧正文"})

    assert result.files == (files.FileOp(NARRATIVE, "update", "新正文"),)


@pytest.mark.parametrize("content", ["", " \n\t"])
def test_blank_narrative_writes_are_dropped(content: str):
    result = apply([FileWrite(NARRATIVE, content)])

    assert result.files == ()
    assert any("narrative must not be empty" in warning for warning in result.warnings)


def test_blank_narrative_edits_are_dropped():
    result = apply([FileEdit(NARRATIVE, "旧正文", "")], existing={NARRATIVE: "旧正文"})

    assert result.files == ()
    assert any("narrative must not be empty" in warning for warning in result.warnings)


def test_validate_ops_rejects_a_blank_narrative():
    reason = files.validate_ops(
        [files.FileOp(NARRATIVE, "create", "   ")], narrative_path=NARRATIVE
    )

    assert reason is not None and "narrative must not be empty" in reason


def test_edit_replaces_a_unique_snippet():
    result = apply(
        [FileEdit(NARRATIVE, "旧", "新")],
        existing={NARRATIVE: "旧正文"},
    )

    assert result.files == (files.FileOp(NARRATIVE, "edit", "新正文"),)
    assert result.warnings == ()


@pytest.mark.parametrize("existing_content", ["没有匹配", "重复 重复"])
def test_edit_without_a_unique_match_is_dropped(existing_content: str):
    result = apply([FileEdit(NARRATIVE, "重复", "x")], existing={NARRATIVE: existing_content})

    assert result.files == ()
    assert any("snippet occurs" in warning for warning in result.warnings)


def test_edit_of_a_missing_file_is_dropped():
    result = apply([FileEdit(NARRATIVE, "a", "b")], existing={NARRATIVE: None})

    assert result.files == ()
    assert any("does not exist" in warning for warning in result.warnings)


def test_missing_narrative_is_reported():
    result = apply([FileWrite("characters/k.md", concept(concept_type="Character"))])

    assert result.narrative_missing is True


@pytest.mark.parametrize(
    "path",
    [
        "world.json",
        "plot/round-03/other.md",
        "../escape.md",
        "/abs.md",
        ".git/hooks/pre-commit.md",
        ".hidden/x.md",
    ],
)
def test_paths_outside_the_allowlist_are_dropped(path: str):
    result = apply([FileWrite(path, "x"), FileWrite(NARRATIVE, "正文")])

    assert all(file.path != path for file in result.files)
    assert any(path in warning for warning in result.warnings)


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("PLOT/round-03/other.md", "only the round narrative"),
        ("PLOT/round-03/narrative.md", "reserved path must use exact casing"),
        ("Index.md", "reserved path must use exact casing"),
        ("characters/Index.md", "reserved path must use exact casing"),
        ("WORLD.JSON", "program-managed"),
    ],
)
def test_windows_case_variants_cannot_bypass_reserved_writes(path: str, reason: str):
    assert files.validate_path(path, narrative_path=NARRATIVE) is not None
    assert reason in files.validate_path(path, narrative_path=NARRATIVE)


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_windows_case_variants_cannot_bypass_reserved_deletes():
    assert files.validate_delete_path("Index.md") is not None
    assert files.validate_delete_path("characters/Index.md") is not None
    assert files.validate_delete_path("PLOT/round-03/narrative.md") is not None


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_scan_skips_windows_case_variants_of_reserved_paths(tmp_path: Path):
    world = tmp_path / "world"
    (world / "PLOT" / "round-01").mkdir(parents=True)
    (world / "Index.md").write_text(concept(concept_type="Lore"), encoding="utf-8")
    (world / "PLOT" / "round-01" / "narrative.md").write_text(
        concept(concept_type="Lore"), encoding="utf-8"
    )

    assert files.scan_concepts(world) == ()
    assert files.scan_tree(world) == ()


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_windows_case_aliases_are_not_two_net_effects():
    result = apply(
        [
            FileWrite("lore/X.md", concept(concept_type="Lore", body="一")),
            FileWrite("lore/x.md", concept(concept_type="Lore", body="二")),
        ]
    )

    assert len(result.files) == 1
    assert any("differs only by case" in warning for warning in result.warnings)


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_validate_ops_rejects_windows_case_aliases():
    reason = files.validate_ops(
        [
            files.FileOp("lore/X.md", "create", concept(concept_type="Lore")),
            files.FileOp("lore/x.md", "create", concept(concept_type="Lore")),
        ],
        narrative_path=NARRATIVE,
    )

    assert reason is not None and "differs only by case" in reason


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_windows_distinct_unicode_names_are_not_case_aliases():
    result = apply(
        [
            FileWrite("straße.md", concept(concept_type="Lore", body="一")),
            FileWrite("strasse.md", concept(concept_type="Lore", body="二")),
        ]
    )

    assert len(result.files) == 2
    assert not any("differs only by case" in warning for warning in result.warnings)


def test_nested_concept_paths_are_allowed():
    result = apply(
        [
            FileWrite("characters/hero/identity.md", concept(concept_type="Character")),
            FileWrite("lore/regions/port.md", concept(concept_type="Lore")),
            FileWrite(NARRATIVE, "正文"),
        ]
    )

    assert {file.path for file in result.files} == {
        "characters/hero/identity.md",
        "lore/regions/port.md",
        NARRATIVE,
    }
    assert result.warnings == ()


def test_index_and_nested_lore_paths_are_allowed():
    result = apply(
        [
            FileWrite("index.md", "导航"),
            FileWrite("characters/index.md", "# 角色导航\n"),
            FileWrite("lore/regions/index.md", "# 地区导航\n"),
            FileWrite("lore/events/battle.md", concept(concept_type="Event")),
            FileWrite(NARRATIVE, "正文"),
        ]
    )

    assert {file.path for file in result.files} == {
        "index.md",
        "characters/index.md",
        "lore/regions/index.md",
        "lore/events/battle.md",
        NARRATIVE,
    }
    assert result.warnings == ()


def test_subdirectory_index_can_be_deleted_but_root_index_cannot():
    existing = {
        "index.md": "# 根导航\n",
        "characters/index.md": "# 角色导航\n",
    }
    result = apply(
        [
            files.FileDelete("index.md"),
            files.FileDelete("characters/index.md"),
        ],
        existing=existing,
    )

    assert [(file.path, file.op) for file in result.files] == [("characters/index.md", "delete")]
    assert any("index.md" in warning for warning in result.warnings)


def test_scan_separates_subdirectory_index_from_concepts(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / "lore").mkdir(parents=True)
    (world / "index.md").write_text("# 根导航\n", encoding="utf-8")
    (world / "characters" / "index.md").write_text("# 角色目录\n", encoding="utf-8")
    (world / "lore" / "index.md").write_text(
        "---\ntitle: 设定导航\ndescription: 世界设定总览\n---\n\n# 设定\n",
        encoding="utf-8",
    )
    (world / "characters" / "hero.md").write_text(
        concept(concept_type="Character"), encoding="utf-8"
    )

    concepts = files.scan_concepts(world)
    tree = files.scan_tree(world)

    assert [item.path for item in concepts] == ["characters/hero.md"]
    by_path = {item.path: item for item in tree}
    assert "index.md" not in by_path
    assert (by_path["characters/index.md"].type, by_path["characters/index.md"].invalid) == (
        "Index",
        False,
    )
    assert by_path["characters/index.md"].title is None
    assert by_path["characters/index.md"].entity is None
    assert by_path["lore/index.md"].type == "Index"
    assert by_path["lore/index.md"].title == "设定导航"
    assert by_path["lore/index.md"].description == "世界设定总览"
    assert by_path["lore/index.md"].entity is None
    assert by_path["lore/index.md"].invalid is False


def test_plot_index_is_rejected_for_write_and_delete():
    assert files.validate_path("plot/index.md", narrative_path=NARRATIVE) is not None
    assert files.validate_delete_path("plot/index.md") is not None
    assert files.validate_path("plot/round-03/index.md", narrative_path=NARRATIVE) is not None
    assert files.validate_delete_path("plot/round-03/index.md") is not None


def test_subdirectory_index_ignores_character_and_broken_frontmatter(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / "lore").mkdir(parents=True)
    (world / "characters" / "index.md").write_text(
        "---\ntype: Character\ntitle: 伪装角色\nentity: hero\ndescription: x\n---\n",
        encoding="utf-8",
    )
    (world / "lore" / "index.md").write_text(
        "---\ntitle: [broken\n---\n",
        encoding="utf-8",
    )

    assert files.scan_concepts(world) == ()
    by_path = {item.path: item for item in files.scan_tree(world)}
    assert (by_path["characters/index.md"].type, by_path["characters/index.md"].entity) == (
        "Index",
        None,
    )
    assert by_path["characters/index.md"].invalid is False
    assert (
        by_path["lore/index.md"].type,
        by_path["lore/index.md"].title,
        by_path["lore/index.md"].description,
        by_path["lore/index.md"].invalid,
    ) == ("Index", None, None, False)
    assert (
        files.validate_ops(
            [files.FileOp("characters/index.md", "create", "# 无 frontmatter\n")],
            narrative_path=NARRATIVE,
        )
        is None
    )


def test_invalid_concept_frontmatter_is_dropped():
    result = apply(
        [
            FileWrite("characters/broken.md", "---\ntype: Character\n---\n\n缺字段"),
            FileWrite("characters/missing.md", "---\ntype: Character\ntitle: 有\n---\n\n缺说明"),
            FileWrite(NARRATIVE, "正文"),
        ]
    )

    assert [file.path for file in result.files] == [NARRATIVE]
    assert len(result.warnings) == 2


def test_unknown_concept_types_are_accepted():
    content = concept(concept_type="Faction", title="商会")
    result = apply([FileWrite("lore/faction.md", content), FileWrite(NARRATIVE, "正文")])

    assert any(file.path == "lore/faction.md" for file in result.files)
    assert result.warnings == ()


def test_valid_concept_is_kept():
    content = concept(concept_type="Character", title="康", description="守门人")
    result = apply([FileWrite("characters/k.md", content), FileWrite(NARRATIVE, "正文")])

    assert files.FileOp("characters/k.md", "create", content) in result.files


def test_duplicate_paths_apply_in_order_with_a_warning():
    result = apply(
        [
            FileWrite("characters/k.md", concept(concept_type="Character", body="一")),
            FileWrite("characters/k.md", concept(concept_type="Character", body="二")),
            FileWrite(NARRATIVE, "正文"),
        ]
    )

    kept = next(file for file in result.files if file.path == "characters/k.md")
    assert "二" in kept.content
    assert any("duplicate path" in warning for warning in result.warnings)


def test_delete_removes_an_existing_concept():
    result = apply(
        [files.FileDelete("characters/k.md"), FileWrite(NARRATIVE, "正文")],
        existing={"characters/k.md": concept(concept_type="Character")},
    )

    assert files.FileOp("characters/k.md", "delete", "") in result.files
    assert result.warnings == ()


def test_delete_of_a_missing_concept_is_dropped():
    result = apply([files.FileDelete("characters/k.md"), FileWrite(NARRATIVE, "正文")])

    assert all(file.path != "characters/k.md" for file in result.files)
    assert any("does not exist" in warning for warning in result.warnings)


def test_delete_of_an_unknown_type_concept_is_allowed():
    content = concept(concept_type="Faction")
    result = apply(
        [files.FileDelete("lore/faction.md"), FileWrite(NARRATIVE, "正文")],
        existing={"lore/faction.md": content},
    )

    assert files.FileOp("lore/faction.md", "delete", "") in result.files
    assert result.warnings == ()


def test_delete_of_non_concept_text_and_invalid_frontmatter_files_is_allowed():
    result = apply(
        [
            files.FileDelete("lore/notes.md"),
            files.FileDelete("lore/broken.md"),
            files.FileDelete("characters/hero.yaml"),
            files.FileDelete("notes.txt"),
            FileWrite(NARRATIVE, "正文"),
        ],
        existing={
            "lore/notes.md": "普通笔记",
            "lore/broken.md": "---\ntype: Lore\n---\n\n缺少标题和描述\n",
            "characters/hero.yaml": "type: Character\ntitle: 康\n",
            "notes.txt": "纯文本",
        },
    )

    assert sorted(file.path for file in result.files if file.op == "delete") == [
        "characters/hero.yaml",
        "lore/broken.md",
        "lore/notes.md",
        "notes.txt",
    ]
    assert result.warnings == ()


@pytest.mark.parametrize(
    "path",
    [
        NARRATIVE,
        "index.md",
        "world.json",
        "../escape.md",
        "/abs.md",
        ".git/hooks/pre-commit.md",
        ".hidden/x.md",
    ],
)
def test_delete_outside_the_concept_allowlist_is_dropped(path: str):
    result = apply([files.FileDelete(path)], existing={path: "内容"})

    assert all(file.path != path for file in result.files)
    assert any("dropped delete" in warning for warning in result.warnings)


def test_net_effect_of_write_and_delete_follows_operation_order():
    written_then_deleted = apply(
        [
            FileWrite("characters/k.md", concept(concept_type="Character")),
            files.FileDelete("characters/k.md"),
            FileWrite(NARRATIVE, "正文"),
        ]
    )
    deleted_then_written = apply(
        [
            files.FileDelete("characters/k.md"),
            FileWrite("characters/k.md", concept(concept_type="Character")),
            FileWrite(NARRATIVE, "正文"),
        ],
        existing={"characters/k.md": concept(concept_type="Character")},
    )

    assert files.FileOp("characters/k.md", "delete", "") in written_then_deleted.files
    assert files.FileOp("characters/k.md", "create", concept(concept_type="Character")) in (
        deleted_then_written.files
    )


def test_validate_path_rejects_a_bad_narrative_path():
    with pytest.raises(ValueError):
        files.validate_path("index.md", narrative_path="plot/nope.md")


def test_concept_identity_comes_from_parsing_not_path():
    entry = files.concept_from_content("characters/odd.md", concept(concept_type="Lore"))

    assert entry is not None
    assert entry.type == "Lore"
    assert entry.entity == "characters/odd.md"


def test_entity_field_groups_files():
    content = concept(concept_type="Character").replace("---\n", "---\nentity: hero\n", 1)
    entry = files.concept_from_content("characters/hero/identity.md", content)

    assert entry is not None
    assert entry.entity == "hero"


def test_scan_concepts_reads_the_world_recursively(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters" / "hero").mkdir(parents=True)
    (world / "lore" / "events").mkdir(parents=True)
    (world / "characters" / "hero" / "identity.md").write_text(
        concept(concept_type="Character", title="康"), encoding="utf-8"
    )
    (world / "lore" / "events" / "b.md").write_text(concept(concept_type="Event"), encoding="utf-8")
    (world / "lore" / "bad.md").write_text("---\n[unclosed\n---\n\nbody\n", encoding="utf-8")
    (world / "notes.md").write_text("普通文档，无 frontmatter", encoding="utf-8")

    scanned = files.scan_concepts(world)

    assert [entry.path for entry in scanned] == [
        "characters/hero/identity.md",
        "lore/events/b.md",
    ]
    assert scanned[0].type == "Character"
    assert scanned[0].title == "康"


def test_scan_skips_hidden_files_and_directories(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / ".hidden").mkdir()
    (world / "characters" / ".secret.md").write_text(
        concept(concept_type="Character"), encoding="utf-8"
    )
    (world / ".hidden" / "x.md").write_text(concept(concept_type="Lore"), encoding="utf-8")

    assert files.scan_concepts(world) == ()
    assert files.scan_tree(world) == ()


def test_entities_group_files_across_directories(tmp_path: Path):
    world = tmp_path / "world"
    for relative, concept_type in (
        ("characters/hero/identity.md", "Character"),
        ("lore/hero-notes.md", "Lore"),
    ):
        target = world / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            concept(concept_type=concept_type).replace("---\n", "---\nentity: hero\n", 1),
            encoding="utf-8",
        )

    scanned = files.scan_concepts(world)

    assert [entry.entity for entry in scanned] == ["hero", "hero"]


def test_scan_tree_marks_unparsable_frontmatter(tmp_path: Path):
    world = tmp_path / "world"
    (world / "lore").mkdir(parents=True)
    (world / "lore" / "bad.md").write_text("---\n[unclosed\n---\n\nbody\n", encoding="utf-8")

    tree = files.scan_tree(world)

    assert [(entry.path, entry.invalid) for entry in tree] == [("lore/bad.md", True)]


def test_non_markdown_formats_allow_write_edit_and_validate_syntax():
    result = apply(
        [
            FileWrite("characters/hero.yaml", "type: Character\ntitle: 角色甲\n"),
            FileWrite("characters/alt.yml", "name: 副卡\n"),
            FileWrite("data/items.json", '{"items": [1, 2]}'),
            FileWrite("notes.txt", "随手记录"),
            FileWrite("README", "无后缀文本"),
            FileWrite("bad.yaml", "title: [unclosed\n"),
            FileEdit("characters/hero.yaml", "title: 角色甲", "title: [unclosed"),
            FileWrite("bad.json", "{broken"),
            FileEdit("data/items.json", "[1, 2]", "[1, ]"),
            FileWrite("characters/missing_md.md", "---\ntype: Character\n---\n"),
            FileWrite(NARRATIVE, "正文"),
        ]
    )

    kept = sorted(file.path for file in result.files)
    assert kept == [
        "README",
        "characters/alt.yml",
        "characters/hero.yaml",
        "data/items.json",
        "notes.txt",
        NARRATIVE,
    ]
    assert any("bad.yaml" in w and "invalid YAML:" in w for w in result.warnings)
    assert any("characters/hero.yaml" in w and "invalid YAML:" in w for w in result.warnings)
    assert any("bad.json" in w and "invalid JSON:" in w for w in result.warnings)
    assert any("data/items.json" in w and "invalid JSON:" in w for w in result.warnings)
    assert any("characters/missing_md.md" in w for w in result.warnings)


def test_yaml_concepts_entities_plain_and_binary_files_in_scan(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / "assets").mkdir(parents=True)
    (world / "world.json").write_text('{"schema_version": 1}', encoding="utf-8")
    (world / "characters" / "role_a.yaml").write_text(
        "type: Character\ntitle: 角色甲\ndescription: 角色说明\n",
        encoding="utf-8",
    )
    (world / "characters" / "minimal.yml").write_text("type: Character\n", encoding="utf-8")
    (world / "characters" / "hero.yaml").write_text(
        "type: Character\nentity: hero\ntitle: 主角\n",
        encoding="utf-8",
    )
    (world / "characters" / "hero.md").write_text(
        concept(concept_type="Lore", title="主角背景").replace("---\n", "---\nentity: hero\n", 1),
        encoding="utf-8",
    )
    (world / "data.yaml").write_text("title: 道具表\nitems: []\n", encoding="utf-8")
    (world / "broken.yaml").write_text("title: [unclosed\n", encoding="utf-8")
    (world / "notes.md").write_text("普通无 frontmatter 文档", encoding="utf-8")
    (world / "empty.txt").write_text("", encoding="utf-8")
    (world / "assets" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

    concepts = files.scan_concepts(world)
    assert [(c.path, c.type, c.title, c.entity) for c in concepts] == [
        ("characters/hero.md", "Lore", "主角背景", "hero"),
        ("characters/hero.yaml", "Character", "主角", "hero"),
        ("characters/minimal.yml", "Character", "minimal", "characters/minimal.yml"),
        ("characters/role_a.yaml", "Character", "角色甲", "characters/role_a.yaml"),
    ]
    assert concepts[2].description == ""
    assert "type: Character" in concepts[3].body

    tree = {entry.path: entry for entry in files.scan_tree(world)}
    assert "world.json" not in tree
    assert tree["characters/role_a.yaml"].type == "Character"
    assert tree["characters/role_a.yaml"].invalid is False
    assert tree["characters/minimal.yml"].type == "Character"
    assert tree["characters/minimal.yml"].title is None
    assert tree["characters/minimal.yml"].description is None
    assert tree["data.yaml"].type is None
    assert tree["data.yaml"].title == "道具表"
    assert tree["data.yaml"].invalid is False
    assert tree["broken.yaml"].invalid is True
    assert tree["notes.md"].type is None
    assert tree["notes.md"].raw == "普通无 frontmatter 文档"
    assert tree["notes.md"].invalid is False
    assert tree["empty.txt"].raw == ""
    assert tree["empty.txt"].invalid is False
    assert tree["assets/pic.png"].raw is None
    assert tree["assets/pic.png"].invalid is False


def test_tool_list_formats_yaml_metadata_best_effort(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    (world / "hero.yaml").write_text(
        "title: 角色甲\n"
        "type: Character\n"
        "tags: [标签一, '#标签二']\n"
        "aliases: [别名甲]\n"
        "entity: hero\n"
        "status: active\n"
        "description: 一句话简介\n",
        encoding="utf-8",
    )
    (world / "list_root.yml").write_text("- a\n- b\n", encoding="utf-8")
    (world / "broken.yaml").write_text("title: [unclosed\n", encoding="utf-8")
    (world / "bad_utf8.yaml").write_bytes(b"\xff\xfe")

    entries, error = files.tool_list(world, ".")

    assert error is None
    by_prefix = {line.split(" — ", 1)[0]: line for line in entries}
    assert by_prefix["hero.yaml"] == (
        "hero.yaml — 角色甲 [Character] #标签一 #标签二 "
        "(别名: 别名甲; entity: hero; status: active) · 一句话简介"
    )
    assert by_prefix["list_root.yml"] == "list_root.yml"
    assert by_prefix["broken.yaml"] == "broken.yaml"
    assert by_prefix["bad_utf8.yaml"] == "bad_utf8.yaml"


def test_uppercase_extensions_and_weird_yaml_are_handled_consistently(tmp_path: Path):
    result = apply(
        [
            FileWrite("characters/HERO.MD", "---\ntype: Character\n---\n"),
            FileWrite("characters/HERO.YAML", "title: [unclosed\n"),
            FileWrite("data/ITEMS.JSON", "{broken"),
            FileWrite("multi.yaml", "a: 1\n---\nb: 2\n"),
            FileWrite(NARRATIVE, "正文"),
        ]
    )

    assert [file.path for file in result.files] == [NARRATIVE]
    assert any("characters/HERO.MD" in w for w in result.warnings)
    assert any("characters/HERO.YAML" in w and "invalid YAML:" in w for w in result.warnings)
    assert any("data/ITEMS.JSON" in w and "invalid JSON:" in w for w in result.warnings)
    assert any("multi.yaml" in w and "invalid YAML:" in w for w in result.warnings)

    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / "characters" / "HERO.YAML").write_text(
        "type: Character\ntitle: 大写\ndescription: 大写后缀\n",
        encoding="utf-8",
    )
    (world / "multi.yaml").write_text("a: 1\n---\nb: 2\n", encoding="utf-8")
    (world / "weird.yaml").write_text("1: x\ntrue: y\ntype: true\n", encoding="utf-8")

    concepts = files.scan_concepts(world)
    assert [(c.path, c.type, c.title) for c in concepts] == [
        ("characters/HERO.YAML", "Character", "大写")
    ]
    tree = {entry.path: entry for entry in files.scan_tree(world)}
    assert tree["characters/HERO.YAML"].type == "Character"
    assert tree["multi.yaml"].invalid is True
    assert tree["weird.yaml"].type is None
    assert tree["weird.yaml"].invalid is False

    entries, error = files.tool_list(world, ".")
    assert error is None
    assert any("HERO.YAML — 大写 [Character] · 大写后缀" in line for line in entries)
    assert any(line == "weird.yaml" for line in entries)


def test_scan_skips_index_and_reserved_paths(tmp_path: Path):
    world = tmp_path / "world"
    (world / "plot" / "round-01").mkdir(parents=True)
    (world / "index.md").write_text(concept(concept_type="Lore"), encoding="utf-8")
    (world / "plot" / "round-01" / "narrative.md").write_text(
        concept(concept_type="Lore"), encoding="utf-8"
    )

    assert files.scan_concepts(world) == ()
    assert files.scan_tree(world) == ()


def test_scan_concepts_skips_symlinked_files(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    secret = tmp_path / "secret.md"
    secret.write_text(concept(concept_type="Character", body="秘密"), encoding="utf-8")
    link = world / "characters" / "k.md"
    try:
        link.symlink_to(secret)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    assert files.scan_concepts(world) == ()
    assert files.read_world_text(world, "characters/k.md") is None


def test_apply_one_reports_each_operation_and_to_file_ops_collapses(tmp_path: Path):
    effects: files.Effects = {}
    store = {"characters/k.md": concept(concept_type="Character", body="旧")}
    read = store.get

    first_label, first_warnings = files.apply_one(
        effects,
        FileEdit("characters/k.md", "旧", "新"),
        narrative_path=NARRATIVE,
        read_file=read,
    )
    second_label, second_warnings = files.apply_one(
        effects, FileWrite(NARRATIVE, "正文"), narrative_path=NARRATIVE, read_file=read
    )

    assert (first_label, first_warnings) == ("edit", ())
    assert (second_label, second_warnings) == ("create", ())
    applied = files.to_file_ops(effects)
    assert [file.path for file in applied] == ["characters/k.md", NARRATIVE]
    assert "新" in applied[0].content


def test_apply_one_returns_the_drop_reason(tmp_path: Path):
    effects: files.Effects = {}

    label, warnings = files.apply_one(
        effects,
        FileEdit("characters/missing.md", "旧", "新"),
        narrative_path=NARRATIVE,
        read_file=lambda _path: None,
    )

    assert label is None
    assert warnings == ("dropped edit characters/missing.md: file does not exist",)
    assert effects == {}


def test_apply_one_keeps_the_duplicate_notice_before_a_drop():
    """A dropped duplicate still reports the repeated path, as before the split."""
    effects: files.Effects = {}

    files.apply_one(
        effects,
        FileWrite("characters/k.md", concept(concept_type="Character", body="一")),
        narrative_path=NARRATIVE,
        read_file=lambda _path: None,
    )
    label, warnings = files.apply_one(
        effects,
        FileEdit("characters/k.md", "不存在的片段", "新"),
        narrative_path=NARRATIVE,
        read_file=lambda _path: None,
    )

    assert label is None
    assert warnings == (
        "duplicate path characters/k.md: applying in order",
        "dropped edit characters/k.md: snippet occurs 0 times",
    )


def test_tool_read_refuses_a_drive_relative_path(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    (world / "lore.md").write_text("正文", encoding="utf-8")

    assert files.tool_read(world, "C:lore.md") == (None, "file does not exist")
    assert files.tool_list(world, "C:") == ((), "directory does not exist")


def test_tool_read_refuses_a_short_name_for_a_hidden_directory(tmp_path: Path):
    world = tmp_path / "world"
    (world / ".git").mkdir(parents=True)
    (world / ".git" / "config").write_text("secret", encoding="utf-8")

    # A literal hidden segment is refused before touching the filesystem.
    assert files.tool_read(world, ".git/config") == (None, "file does not exist")
    # Whatever else the OS resolves to inside .git is refused by the resolved
    # hidden-segment check, not only by the literal input.
    content, error = files.tool_read(world, "GIT~1/config")
    assert error is not None
    assert content is None


def test_tool_list_accepts_a_trailing_slash(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / "characters" / "k.md").write_text("x", encoding="utf-8")

    entries, error = files.tool_list(world, "characters/")

    assert error is None
    assert entries == ("k.md",)


def test_tool_list_shows_plot_but_skips_symlinks(tmp_path: Path):
    world = tmp_path / "world"
    (world / "plot" / "round-01").mkdir(parents=True)
    (world / "plot" / "round-01" / "narrative.md").write_text("正文", encoding="utf-8")
    target = tmp_path / "outside.md"
    target.write_text("x", encoding="utf-8")
    link = world / "link.md"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    entries, error = files.tool_list(world, ".")

    assert error is None
    assert entries == ("plot/（1 项）",)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
def test_tool_list_skips_junctions(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    alias = world / "alias"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(alias), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.skip(f"junctions are not available: {result.stderr.strip()}")

    entries, error = files.tool_list(world, ".")

    assert error is None
    assert "alias/" not in entries


def _long_world(tmp_path: Path, lines: int) -> tuple[Path, list[str]]:
    """A world whose ``lore.md`` has ``lines`` lines of 40 characters each."""
    world = tmp_path / "world"
    world.mkdir()
    body = [f"第{i:03d}行 " + "字" * 35 for i in range(1, lines + 1)]
    (world / "lore.md").write_text("\n".join(body), encoding="utf-8", newline="\n")
    return world, body


def _continue_at(page: str) -> int:
    """The offset a page's last line tells the model to continue from."""
    last = page.split("\n")[-1]
    assert last.startswith("（共 ") and last.endswith(" 继续读）"), last
    return int(last.split("offset=")[1].split(" ")[0])


def test_tool_read_returns_a_small_file_whole(tmp_path: Path):
    world, body = _long_world(tmp_path, lines=5)

    content, error = files.tool_read(world, "lore.md")

    assert (error, content) == (None, "\n".join(body))


def test_tool_read_pages_keep_the_text_s_endings(tmp_path: Path):
    """A page is the text as the world layer reads it, its last newline included.

    The model edits what it read, so a page must end exactly where the file's
    line ends; only the note that says where to continue is added.
    """
    world = tmp_path / "world"
    world.mkdir()
    (world / "lore.md").write_text("# 设定\n\n正文一\n正文二\n", encoding="utf-8", newline="\n")

    first, error = files.tool_read(world, "lore.md", limit=3)
    second, error2 = files.tool_read(world, "lore.md", offset=4)

    assert (error, error2) == (None, None)
    assert first == "# 设定\n\n正文一\n（共 4 行，已读到第 3 行；用 offset=4 继续读）"
    assert second == "正文二\n"


def test_tool_read_pages_a_long_file_by_lines(tmp_path: Path):
    """A page ends at a line boundary under the limit and says where to continue."""
    world, body = _long_world(tmp_path, lines=300)

    first, error = files.tool_read(world, "lore.md")

    assert error is None
    first_lines = first.split("\n")
    assert first_lines[-1].startswith("（共 300 行，已读到第 ")
    shown = len(first_lines) - 1
    assert first_lines[:-1] == body[:shown]
    assert len(first) <= files.READ_CHAR_LIMIT
    assert _continue_at(first) == shown + 1

    second, error = files.tool_read(world, "lore.md", offset=_continue_at(first))

    assert error is None
    # The last page carries no note: nothing is left to continue with.
    assert second == "\n".join(body[shown:])


def test_tool_read_honours_a_line_limit(tmp_path: Path):
    world, body = _long_world(tmp_path, lines=20)

    content, error = files.tool_read(world, "lore.md", limit=5)

    assert error is None
    assert content.split("\n")[:5] == body[:5]
    assert _continue_at(content) == 6


def test_tool_read_refuses_an_offset_past_the_end(tmp_path: Path):
    world, _body = _long_world(tmp_path, lines=20)

    assert files.tool_read(world, "lore.md", offset=21) == (
        None,
        "the file has 20 lines; offset 21 is past the end",
    )


def test_tool_read_continues_inside_a_long_line(tmp_path: Path):
    """A line longer than a page is split by its own character offset, not discarded."""
    world = tmp_path / "world"
    world.mkdir()
    line = "头" * 500 + "字" * files.READ_CHAR_LIMIT
    (world / "lore.md").write_text(line, encoding="utf-8", newline="\n")

    content, error = files.tool_read(world, "lore.md")

    assert error is None
    assert len(content) <= files.READ_CHAR_LIMIT
    note = content.rsplit("\n", 1)[1]
    match = re.search(r"offset=1, char_offset=(\d+) 继续读本行）$", note)
    assert match is not None
    next_char = int(match.group(1))
    assert f"第 1 行共 {len(line)} 字符；" in note
    assert content[:next_char] == line[:next_char]
    assert content[next_char] == "\n"

    rest, error = files.tool_read(world, "lore.md", offset=1, char_offset=next_char)

    assert error is None
    assert rest == line[next_char:]


def test_tool_read_walks_a_long_jsonl_line_to_its_end(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    text = "{" + '"正文":' + "头" * 20000 + "}\n下一行\n"
    (world / "history.jsonl").write_text(text, encoding="utf-8", newline="\n")
    read = ""
    offset = 1
    char_offset = 0
    while True:
        page, error = files.tool_read(
            world, "history.jsonl", offset=offset, char_offset=char_offset
        )
        assert error is None
        assert len(page) <= files.READ_CHAR_LIMIT
        match = re.search(r"offset=(\d+), char_offset=(\d+) 继续读本行）$", page)
        if match is None:
            read += page
            break
        read += page[: page.rfind("\n（共 ")]
        offset, char_offset = int(match.group(1)), int(match.group(2))
    assert read == text


def test_tool_read_honours_max_chars_without_a_hard_cap(tmp_path: Path):
    world, body = _long_world(tmp_path, lines=300)

    page, error = files.tool_read(world, "lore.md", max_chars=300)

    assert error is None
    assert len(page) <= 300
    lines_ = page.split("\n")
    assert lines_[:-1] == body[: len(lines_) - 1]
    assert _continue_at(page) == len(lines_)

    whole, error = files.tool_read(world, "lore.md", max_chars=100_000)

    assert error is None
    assert whole == "\n".join(body)
    assert files.tool_read(world, "lore.md", max_chars=0) == (
        None,
        "max_chars must be an integer of at least 1",
    )


def test_tool_read_continues_at_a_character_inside_the_first_line(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    (world / "lore.md").write_text("0123456789\nabc\n", encoding="utf-8", newline="\n")

    page, error = files.tool_read(world, "lore.md", offset=1, limit=1, char_offset=5)

    assert error is None
    assert page == ("56789\n（共 2 行，已读到第 1 行；用 offset=2 继续读）")
    assert files.tool_read(world, "lore.md", offset=1, char_offset=11) == (
        None,
        "line 1 has 11 characters; char_offset 11 is past its end",
    )


def test_tail_clip_keeps_the_end_and_says_how_much_went():
    """A plugin's answer reaches the model by its end: reports end with the point.

    Both ends of the text are marked and the expected result is written out
    here, so a version that kept the start instead would not match.
    """
    text = "头" * 8100 + "尾" * 900

    clipped = files.tail_clip(text)

    prefix = "（开头省略了 1028 字符，无法再读取；以下是结尾）\n"
    assert len(clipped) == files.READ_CHAR_LIMIT
    assert clipped == prefix + "头" * (7100 - len(prefix)) + "尾" * 900
    assert files.tail_clip("短") == "短"


def test_tool_read_splits_lines_on_the_newline_only(tmp_path: Path):
    """A page is the file's own text: characters Python counts as line breaks stay put."""
    world = tmp_path / "world"
    world.mkdir()
    first = "alpha\x0bbeta\u2028gamma"
    (world / "lore.md").write_text(first + "\nsecond\n", encoding="utf-8", newline="\n")

    page, error = files.tool_read(world, "lore.md", limit=1)

    assert (error, page) == (None, first + "\n（共 2 行，已读到第 1 行；用 offset=2 继续读）")
    assert files.tool_read(world, "lore.md", offset=2) == ("second\n", None)


def test_tool_read_edge_windows(tmp_path: Path):
    world, body = _long_world(tmp_path, lines=5)

    # a limit past the end reads to the end; the last line is its own page
    assert files.tool_read(world, "lore.md", limit=50) == ("\n".join(body), None)
    assert files.tool_read(world, "lore.md", offset=5) == (body[4], None)
    # an empty last line keeps its newline; beyond it there is nothing
    (world / "nl.md").write_text("a\n\n", encoding="utf-8", newline="\n")
    assert files.tool_read(world, "nl.md") == ("a\n\n", None)
    assert files.tool_read(world, "nl.md", offset=2) == ("\n", None)
    assert files.tool_read(world, "nl.md", offset=3)[0] is None
    # an empty file is an empty page, not a missing one
    (world / "empty.md").write_text("", encoding="utf-8", newline="\n")
    assert files.tool_read(world, "empty.md") == ("", None)


def test_read_world_text_preserves_crlf_and_rejects_nul(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    (world / "crlf.md").write_bytes(b"line1\r\nline2\r\n")
    assert files.read_world_text(world, "crlf.md") == "line1\r\nline2\r\n"
    assert files.read_world_text(world, "bad\x00.md") is None


def test_tool_read_hides_hidden_paths(tmp_path: Path):
    world = tmp_path / "world"
    (world / ".git").mkdir(parents=True)
    (world / ".git" / "config").write_text("secret", encoding="utf-8")

    content, error = files.tool_read(world, ".git/config")

    assert content is None
    assert error == "file does not exist"


def test_tool_read_reports_a_missing_file(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()

    assert files.tool_read(world, "characters/none.md") == (None, "file does not exist")


def test_tool_list_marks_directories_and_skips_hidden(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters").mkdir(parents=True)
    (world / "characters" / "k.md").write_text("x", encoding="utf-8")
    (world / ".git").mkdir()
    (world / "index.md").write_text("x", encoding="utf-8")

    entries, error = files.tool_list(world, ".")

    assert error is None
    assert entries == ("characters/", "  k.md", "index.md")
    assert files.tool_list(world, ".", depth=1) == (("characters/（1 项）", "index.md"), None)


def test_tool_list_recurses_with_depth_and_collapses_plot_only_at_root(tmp_path: Path):
    world = tmp_path / "world"
    (world / "characters" / "npc").mkdir(parents=True)
    (world / "characters" / "npc" / "du.md").write_text("x", encoding="utf-8")
    (world / "characters" / "empty").mkdir()
    (world / "plot" / "round-01").mkdir(parents=True)
    (world / "plot" / "round-01" / "narrative.md").write_text("正文", encoding="utf-8")
    (world / "plot" / "round-02").mkdir(parents=True)
    (world / "lore" / "plot").mkdir(parents=True)
    (world / "lore" / "plot" / "note.md").write_text("note", encoding="utf-8")

    entries, error = files.tool_list(world, ".")
    assert error is None
    assert entries == (
        "characters/",
        "  empty/",
        "  npc/",
        "    du.md",
        "lore/",
        "  plot/",
        "    note.md",
        "plot/（2 项）",
    )

    depth_one, error = files.tool_list(world, ".", depth=1)
    assert error is None
    assert depth_one == ("characters/（2 项）", "lore/（1 项）", "plot/（2 项）")

    depth_two, error = files.tool_list(world, ".", depth=2)
    assert error is None
    assert depth_two == (
        "characters/",
        "  empty/",
        "  npc/（1 项）",
        "lore/",
        "  plot/（1 项）",
        "plot/（2 项）",
    )

    plot_entries, error = files.tool_list(world, "plot")
    assert error is None
    assert plot_entries == (
        "round-01/",
        "  narrative.md",
        "round-02/",
    )

    plot_depth_one, error = files.tool_list(world, "plot", depth=1)
    assert error is None
    assert plot_depth_one == ("round-01/（1 项）", "round-02/")


def test_tool_list_returns_all_entries_without_entry_limit(tmp_path: Path):
    world = tmp_path / "world"
    big = world / "a_big" / "deep"
    big.mkdir(parents=True)
    for index in range(210):
        (big / f"f{index:03d}.md").write_text("x", encoding="utf-8")
    (world / "人物").mkdir()
    (world / "人物" / "lin_mo.md").write_text("x", encoding="utf-8")

    entries, error = files.tool_list(world, ".")

    assert error is None
    assert not hasattr(files, "LIST_ENTRY_LIMIT")
    assert not any("还有" in line for line in entries)
    assert len(entries) == 214
    assert "    f209.md" in entries
    assert "  lin_mo.md" in entries


def test_tool_list_formats_markdown_frontmatter_best_effort(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    (world / "lin_mo.md").write_text(
        "---\n"
        "Title: 林墨\n"
        "TYPE: Character\n"
        "tags: [主角, '#雾港', 主角]\n"
        "tag: 雾港, 守夜、巡检\n"
        "aliases: 墨哥，老墨\n"
        "entity: hero\n"
        "status: active\n"
        "description: 雾港渡口守夜人\n"
        "---\n"
        "# 正文\n",
        encoding="utf-8",
    )
    (world / "summary_only.md").write_text(
        "---\nsummary: " + "长" * 60 + "\n---\n",
        encoding="utf-8",
    )
    (world / "bool_scalar.md").write_text(
        "---\ntitle: true\ntype: false\nstatus: draft\n---\n",
        encoding="utf-8",
    )
    (world / "plain.md").write_text("# 没有 frontmatter\n", encoding="utf-8")
    (world / "broken.md").write_text("---\ntitle: [unclosed\n---\n", encoding="utf-8")
    (world / "bad_utf8.md").write_bytes(b"\xff\xfe---\ntitle: bad\n---\n")
    (world / "block_scalar.md").write_text(
        "---\n"
        "title: 块标量\n"
        "description: |\n"
        "  第一段\n"
        "  ---\n"
        "  ...\n"
        "  第二段\n"
        "---\n",
        encoding="utf-8",
    )
    (world / "hash_alias.md").write_text(
        '---\ntitle: 特工\naliases: ["#007", "老墨"]\n---\n',
        encoding="utf-8",
    )
    (world / "bom_crlf.md").write_bytes(
        "\ufeff---\r\ntitle: 带BOM\r\ntype: Lore\r\n---\r\n正文\r\n".encode("utf-8")
    )
    (world / "empty_doc.md").write_text("", encoding="utf-8")
    (world / "many_lists.md").write_text(
        "---\n"
        "tags: [t1, t2, t3, t4, t5, t6, t7]\n"
        "aliases: [a1, a2, a3, a4, a5, a6]\n"
        "---\n",
        encoding="utf-8",
    )

    entries, error = files.tool_list(world, ".")

    assert error is None
    by_prefix = {line.split(" — ", 1)[0]: line for line in entries}
    assert by_prefix["lin_mo.md"] == (
        "lin_mo.md — 林墨 [Character] #主角 #雾港 #守夜 #巡检 "
        "(别名: 墨哥, 老墨; entity: hero; status: active) · 雾港渡口守夜人"
    )
    assert by_prefix["summary_only.md"] == f"summary_only.md — {'长' * 47}…"
    assert by_prefix["bool_scalar.md"] == "bool_scalar.md — (status: draft)"
    assert by_prefix["plain.md"] == "plain.md"
    assert by_prefix["broken.md"] == "broken.md"
    assert by_prefix["bad_utf8.md"] == "bad_utf8.md"
    assert by_prefix["block_scalar.md"] == "block_scalar.md — 块标量 · 第一段 --- ... 第二段"
    assert by_prefix["hash_alias.md"] == "hash_alias.md — 特工 (别名: #007, 老墨)"
    assert by_prefix["bom_crlf.md"] == "bom_crlf.md — 带BOM [Lore]"
    assert by_prefix["empty_doc.md"] == "empty_doc.md"
    assert by_prefix["many_lists.md"] == (
        "many_lists.md — #t1 #t2 #t3 #t4 #t5 #t6 (别名: a1, a2, a3, a4, a5)"
    )


@pytest.mark.parametrize("depth", [0, -1, True])
def test_tool_list_rejects_invalid_depth(tmp_path: Path, depth: int):
    world = tmp_path / "world"
    world.mkdir()

    assert files.tool_list(world, ".", depth=depth) == (
        (),
        "depth must be an integer of at least 1",
    )


def test_tool_list_skips_nested_hidden_and_symlinks(tmp_path: Path):
    world = tmp_path / "world"
    nested = world / "lore" / "sub"
    nested.mkdir(parents=True)
    (nested / "ok.md").write_text("x", encoding="utf-8")
    (nested / ".secret.md").write_text("x", encoding="utf-8")
    (nested / ".hidden_dir").mkdir()
    (nested / ".hidden_dir" / "inside.md").write_text("x", encoding="utf-8")
    target = tmp_path / "outside.md"
    target.write_text("outside", encoding="utf-8")
    try:
        (nested / "link.md").symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    entries, error = files.tool_list(world, ".")

    assert error is None
    assert entries == ("lore/", "  sub/", "    ok.md")


def test_tool_list_rejects_an_escaping_path(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()

    assert files.tool_list(world, "../") == ((), "directory does not exist")
    expected_etc = (
        "directory does not exist"
        if os.name == "nt"
        else "outside the world: no external directory is granted yet"
    )
    assert files.tool_list(world, "/etc") == ((), expected_etc)


def test_narrative_body_strips_crlf_frontmatter():
    from server.world import rounds

    text = "---\r\nround: 1\r\n---\r\n\r\n第一行\r\n第二行\r\n"
    assert rounds.narrative_body(text) == "第一行\n第二行\n"


def test_read_and_list_result_formatting_is_shared():
    read_ok = files.format_read_result("lore/a.md", "正文", None, offset=3)
    assert (read_ok.ok, read_ok.summary, read_ok.model_text()) == (
        True,
        "read lore/a.md (2 chars, lines 3+)",
        "正文",
    )
    read_empty = files.format_read_result("lore/empty.md", "", None)
    assert (read_empty.ok, read_empty.content, read_empty.model_text()) == (
        True,
        "",
        "read lore/empty.md (0 chars)",
    )
    read_err = files.format_read_result("lore/missing.md", None, "file does not exist")
    assert (read_err.ok, read_err.summary, read_err.model_text()) == (
        False,
        "read lore/missing.md: file does not exist",
        "file does not exist",
    )

    list_ok = files.format_list_result("lore", ("a.md",), None, depth=2)
    assert (list_ok.ok, list_ok.summary, list_ok.model_text()) == (
        True,
        "list lore (depth=2, 1 entries)",
        "a.md",
    )
    list_empty = files.format_list_result("lore/void", (), None)
    assert (list_empty.ok, list_empty.content, list_empty.model_text()) == (
        True,
        "",
        "list lore/void (0 entries)",
    )
    list_err = files.format_list_result("nowhere", (), "directory does not exist")
    assert (list_err.ok, list_err.summary, list_err.model_text()) == (
        False,
        "list nowhere: directory does not exist",
        "directory does not exist",
    )


def test_director_log_is_hidden_and_refused_unless_allowed(tmp_path: Path):
    world = tmp_path / "world"
    rdir = world / "plot" / "round-01"
    rdir.mkdir(parents=True)
    (rdir / "narrative.md").write_text("正文", encoding="utf-8")
    (rdir / "director.jsonl").write_text('{"event":"user"}\n', encoding="utf-8")
    (world / "director.jsonl").write_text("普通同名文件", encoding="utf-8")

    # Default: hidden from plot tree and counts, refused on read; root namesake unaffected.
    entries, err = files.tool_list(world, "plot")
    assert err is None
    assert "director.jsonl" not in "\n".join(entries)
    collapsed, err = files.tool_list(world, "plot", depth=1)
    assert err is None
    assert collapsed == ("round-01/（1 项）",)
    assert files.tool_read(world, "plot/round-01/director.jsonl") == (
        None,
        "reading director.jsonl is disabled",
    )
    if os.name == "nt":
        # The host folds case, so this spelling names the log written above.
        (rdir / "DIRECTOR.JSONL").write_text('{"event":"user"}\n', encoding="utf-8")
        assert files.tool_read(world, "plot/round-01/DIRECTOR.JSONL") == (
            None,
            "reading director.jsonl is disabled",
        )
    assert files.tool_read(world, "director.jsonl") == ("普通同名文件", None)

    # Allowed: listed, counted, and readable.
    entries_on, err = files.tool_list(world, "plot", allow_director_log=True)
    assert err is None
    assert any("director.jsonl" in line for line in entries_on)
    collapsed_on, err = files.tool_list(world, "plot", depth=1, allow_director_log=True)
    assert err is None
    assert collapsed_on == ("round-01/（2 项）",)
    content, err = files.tool_read(world, "plot/round-01/director.jsonl", allow_director_log=True)
    assert err is None
    assert content is not None and '{"event":"user"}' in content


def test_a_director_log_is_refused_only_when_it_is_there(tmp_path: Path):
    world = tmp_path / "world"
    rdir = world / "plot" / "round-01"
    rdir.mkdir(parents=True)
    (rdir / "director.jsonl").write_text('{"event":"user"}\n', encoding="utf-8")

    # The refusal names the file on disk: a log that exists is refused by its
    # resolved path, one that does not is simply absent.
    assert files.tool_read(world, "plot/round-01/director.jsonl") == (
        None,
        "reading director.jsonl is disabled",
    )
    assert files.tool_read(world, "plot/round-02/director.jsonl") == (None, "file does not exist")


def test_scan_tree_reads_a_multibyte_character_across_the_former_chunk_boundary(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    # "汉" is three UTF-8 bytes, so it straddles byte 8192 of this file.
    text = "a" * 8191 + "汉" + "尾"
    (world / "big.txt").write_bytes(text.encode("utf-8"))

    tree = {entry.path: entry for entry in files.scan_tree(world)}

    assert tree["big.txt"].raw == text


def test_scan_tree_reads_a_nul_byte_after_the_former_chunk_boundary_as_non_text(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    (world / "late_nul.txt").write_bytes(b"a" * 9000 + b"\x00")

    tree = {entry.path: entry for entry in files.scan_tree(world)}

    assert tree["late_nul.txt"].raw is None


def test_deeply_nested_yaml_is_invalid_instead_of_raising(tmp_path: Path):
    world = tmp_path / "world"
    world.mkdir()
    nested = "[" * 600 + "]" * 600
    (world / "deep.yaml").write_text(nested, encoding="utf-8")

    tree = {entry.path: entry for entry in files.scan_tree(world)}

    assert tree["deep.yaml"].invalid is True
    assert files.scan_concepts(world) == ()
    reason = validate_file_content("deep.yaml", nested)
    assert reason is not None and "invalid YAML" in reason


def test_json_with_a_bom_is_rejected():
    reason = validate_file_content("data/items.json", '\ufeff{"items": []}')

    assert reason is not None and "invalid JSON" in reason
