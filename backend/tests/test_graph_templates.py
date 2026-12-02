"""Static blank skeletons (P2-G5): structure, vocabulary and copy safety.

The skeletons exist so a user can start a graph before any evidence is in hand.
That makes two failures expensive: a skeleton that names a real person (it would
look like a fact) and a skeleton edge marked ``evidenced`` (solid line with no
source behind it).  Both are asserted here, plus the vocabulary checks that keep
the skeletons inside ``graph_rules``.

TEST-ONLY: pure in-memory assertions, no database, no files.
"""
from __future__ import annotations

import json

from legal_workbench import graph_rules, graph_templates

EXPECTED_KEYS = ("private_lending_guarantee", "construction_subcontract", "equity_entrustment")

EXPECTED_ENTITY_NAMES = {
    "private_lending_guarantee": ["出借人", "借款人", "保证人", "收款第三人"],
    "construction_subcontract": ["发包人", "总承包人", "分包人", "实际施工人"],
    "equity_entrustment": ["实际出资人", "名义股东", "目标公司", "回购义务人"],
}


def _templates() -> list[dict]:
    return graph_templates.list_graph_templates()


def test_three_templates_are_available():
    templates = _templates()
    assert [template["key"] for template in templates] == list(EXPECTED_KEYS)
    assert len(templates) == 3
    for key in EXPECTED_KEYS:
        template = graph_templates.get_graph_template(key)
        assert template is not None, f"模板 {key} 查询不到"
        assert template["key"] == key
        assert template["title"].strip()
        assert template["description"].strip()
        assert template["entities"], f"模板 {key} 没有实体"
        assert template["relations"], f"模板 {key} 没有关系"


def test_entity_kind_role_relation_kind_and_credibility_are_all_valid():
    """Every value must come from graph_rules; assert the counts, not just subsets."""
    kind_values = {entry["value"] for entry in graph_rules.ENTITY_KINDS}
    role_values = {entry["value"] for entry in graph_rules.ROLES}
    relation_kind_values = {entry["value"] for entry in graph_rules.RELATION_KINDS}
    credibility_values = set(graph_rules.CREDIBILITY_VALUES)

    checked_entities = 0
    checked_relations = 0
    for template in _templates():
        for entity in template["entities"]:
            assert entity["kind"] in kind_values, f"{template['key']} 实体 kind 非法：{entity}"
            assert entity["role"] in role_values, f"{template['key']} 实体 role 非法：{entity}"
            checked_entities += 1
        for relation in template["relations"]:
            assert relation["kind"] in relation_kind_values, (
                f"{template['key']} 关系 kind 非法：{relation}")
            assert relation["credibility"] in credibility_values, (
                f"{template['key']} 关系 credibility 非法：{relation}")
            checked_relations += 1

    expected_entities = sum(len(_templates()[i]["entities"]) for i in range(3))
    expected_relations = sum(len(_templates()[i]["relations"]) for i in range(3))
    assert checked_entities == expected_entities == 12
    assert checked_relations == expected_relations == 14


def test_no_relation_is_marked_evidenced():
    """A blank skeleton has no source, so every edge stays suspected."""
    for template in _templates():
        for relation in template["relations"]:
            assert relation["credibility"] == "suspected", (
                f"{template['key']} 的边 {relation['label']} 不是 suspected")
    assert "evidenced" not in json.dumps(_templates(), ensure_ascii=False)


def test_entities_are_role_placeholders_not_real_names():
    """Names must be the role label and nothing else — no person, no company."""
    for template in _templates():
        names = [entity["name"] for entity in template["entities"]]
        assert names == EXPECTED_ENTITY_NAMES[template["key"]]
        for name in names:
            assert name.isalpha(), f"占位名称混入非文字字符：{name}"
            assert len(name) <= 6, f"占位名称过长，疑似真实主体：{name}"


def test_temp_ids_are_unique_and_relations_resolve():
    for template in _templates():
        temp_ids = [entity["temp_id"] for entity in template["entities"]]
        assert len(set(temp_ids)) == len(temp_ids), f"{template['key']} 的 temp_id 有重复"
        for relation in template["relations"]:
            assert relation["from_temp_id"] in temp_ids
            assert relation["to_temp_id"] in temp_ids
            assert relation["from_temp_id"] != relation["to_temp_id"]
            assert relation["label"].strip()


def test_template_and_entity_fields_are_complete():
    for template in _templates():
        assert set(template) == {"key", "title", "description", "entities", "relations"}
        for entity in template["entities"]:
            assert set(entity) == {"temp_id", "name", "kind", "role"}
        for relation in template["relations"]:
            assert set(relation) == {
                "from_temp_id", "to_temp_id", "kind", "label", "credibility"}


def test_list_returns_independent_deep_copies():
    first = graph_templates.list_graph_templates()
    first[0]["title"] = "被篡改"
    first[0]["entities"][0]["name"] = "张三"
    first[0]["entities"].append({"temp_id": "x", "name": "李四", "kind": "person", "role": "witness"})
    first[0]["relations"][0]["credibility"] = "evidenced"
    first.append({"key": "injected"})

    second = graph_templates.list_graph_templates()
    assert [template["key"] for template in second] == list(EXPECTED_KEYS)
    assert second[0]["title"] != "被篡改"
    assert second[0]["entities"][0]["name"] == "出借人"
    assert len(second[0]["entities"]) == 4
    assert second[0]["relations"][0]["credibility"] == "suspected"
    assert second is not first


def test_get_returns_independent_deep_copies():
    first = graph_templates.get_graph_template("equity_entrustment")
    assert first is not None
    first["relations"][0]["credibility"] = "evidenced"
    first["entities"].clear()

    second = graph_templates.get_graph_template("equity_entrustment")
    assert second is not None
    assert second["relations"][0]["credibility"] == "suspected"
    assert len(second["entities"]) == 4
    assert second is not first

    listed = graph_templates.list_graph_templates()[2]
    assert listed["entities"] and listed["entities"][0]["name"] == "实际出资人"


def test_unknown_key_returns_none():
    assert graph_templates.get_graph_template("no_such_template") is None
    assert graph_templates.get_graph_template("") is None
    assert graph_templates.get_graph_template("PRIVATE_LENDING_GUARANTEE") is None
