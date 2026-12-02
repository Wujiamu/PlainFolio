"""Static blank graph skeletons for high-frequency causes of action (P2-G5).

Three ready-made relation-graph skeletons that a user can drop into a case
before any evidence exists: 民间借贷及担保 / 建设工程转分包 / 股权代持与回购.
Every node is named after a *role placeholder* (出借人、名义股东 …), never after
a real person or company, so a skeleton carries no facts of its own.

Two rules are deliberate:

* **Every edge is ``suspected``.**  A blank skeleton has no source attached, so
  it must never claim ``evidenced`` — that tier means "至少关联一条有效出处"
  (``graph_rules.CREDIBILITY``).  Writing ``evidenced`` here would let a user
  import a skeleton and see solid lines that no material backs.
* **Vocabulary comes from ``graph_rules``.**  ``kind`` / ``role`` / ``kind``
  (relation) / ``credibility`` are validated against ``ENTITY_KINDS``, ``ROLES``,
  ``RELATION_KINDS`` and ``CREDIBILITY_VALUES`` at import time, so dropping or
  renaming a rule fails loudly here instead of producing a skeleton the write
  path would reject later.

Edge direction convention: obligation edges (``debt``, ``guarantee``) run from
the party who owes to the party who is owed, so the label reads as a sentence
(借款人 —借款本金及利息→ 出借人).  ``contract`` / ``agency`` / ``equity_control``
/ ``fund_flow`` edges follow the natural direction of the act.

Templates are read-only configuration: both accessors return deep copies.
"""
from __future__ import annotations

import copy
from typing import Any

from . import graph_rules

# ``suspected`` is the only tier a blank skeleton may use; assert the vocabulary
# still offers it rather than hard-coding a string that may disappear upstream.
BLANK_CREDIBILITY = "suspected"

ENTITY_KIND_VALUES = frozenset(entry["value"] for entry in graph_rules.ENTITY_KINDS)
ROLE_VALUES = frozenset(entry["value"] for entry in graph_rules.ROLES)
RELATION_KIND_VALUES = frozenset(entry["value"] for entry in graph_rules.RELATION_KINDS)
CREDIBILITY_VALUES = frozenset(graph_rules.CREDIBILITY_VALUES)

if BLANK_CREDIBILITY not in CREDIBILITY_VALUES:  # pragma: no cover - config guard
    raise RuntimeError(
        f"graph_rules.CREDIBILITY_VALUES 缺少 {BLANK_CREDIBILITY!r}，空白骨架无法标注")


def _entity(temp_id: str, name: str, kind: str, role: str) -> dict[str, Any]:
    return {"temp_id": temp_id, "name": name, "kind": kind, "role": role}


def _relation(from_temp_id: str, to_temp_id: str, kind: str, label: str) -> dict[str, Any]:
    return {
        "from_temp_id": from_temp_id,
        "to_temp_id": to_temp_id,
        "kind": kind,
        "label": label,
        # Blank skeletons have no source, so the tier is fixed, not configurable.
        "credibility": BLANK_CREDIBILITY,
    }


_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "key": "private_lending_guarantee",
        "title": "民间借贷及担保",
        "description": (
            "出借人向借款人出借款项，保证人为借款提供保证，款项按借款人指示"
            "交付收款第三人。空白占位，导入后逐个替换为真实主体。"
        ),
        "entities": [
            _entity("lender", "出借人", "person", "creditor"),
            _entity("borrower", "借款人", "person", "debtor"),
            _entity("guarantor", "保证人", "person", "guarantor"),
            _entity("payee_third_party", "收款第三人", "person", "third_party"),
        ],
        "relations": [
            _relation("borrower", "lender", "debt", "借款本金及利息"),
            _relation("guarantor", "lender", "guarantee", "保证担保"),
            _relation("lender", "payee_third_party", "fund_flow", "借款实际交付"),
            _relation("borrower", "payee_third_party", "fund_flow", "指定收款"),
        ],
    },
    {
        "key": "construction_subcontract",
        "title": "建设工程转分包",
        "description": (
            "发包人发包给总承包人，总承包人转包或分包给分包人，分包人再交"
            "实际施工人施工；实际施工人主张欠付工程款。空白占位，导入后逐个"
            "替换为真实主体。"
        ),
        "entities": [
            _entity("employer", "发包人", "org", "debtor"),
            _entity("general_contractor", "总承包人", "org", "debtor"),
            _entity("subcontractor", "分包人", "org", "debtor"),
            _entity("actual_builder", "实际施工人", "person", "creditor"),
        ],
        "relations": [
            _relation("employer", "general_contractor", "contract", "总承包合同"),
            _relation("general_contractor", "subcontractor", "contract", "转包 / 分包合同"),
            _relation("subcontractor", "actual_builder", "contract", "内部承包 / 转包合同"),
            _relation("subcontractor", "actual_builder", "debt", "欠付工程款"),
            _relation("employer", "actual_builder", "debt", "在欠付工程款范围内承担责任"),
        ],
    },
    {
        "key": "equity_entrustment",
        "title": "股权代持与回购",
        "description": (
            "实际出资人委托名义股东代持目标公司股权，实际出资人出资，"
            "回购义务人按约回购。空白占位，导入后逐个替换为真实主体。"
        ),
        "entities": [
            _entity("beneficial_owner", "实际出资人", "person", "shareholder"),
            _entity("nominee_shareholder", "名义股东", "person", "shareholder"),
            _entity("target_company", "目标公司", "org", "third_party"),
            _entity("repurchase_obligor", "回购义务人", "person", "debtor"),
        ],
        "relations": [
            _relation("beneficial_owner", "nominee_shareholder", "agency", "股权代持（委托持股）"),
            _relation("nominee_shareholder", "target_company", "equity_control", "登记持股"),
            _relation("beneficial_owner", "target_company", "fund_flow", "出资款"),
            _relation("repurchase_obligor", "beneficial_owner", "debt", "股权回购价款"),
            _relation("repurchase_obligor", "target_company", "affiliate", "关联关系（待查）"),
        ],
    },
)

TEMPLATE_KEYS: tuple[str, ...] = tuple(template["key"] for template in _TEMPLATES)


def _validate_template(template: dict[str, Any]) -> None:
    """Reject a skeleton the write path would refuse (fail at import, not later)."""
    key = template["key"]
    for field in ("title", "description"):
        value = template[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"模板 {key!r} 的 {field} 不能为空")

    entities = template["entities"]
    if not entities:
        raise ValueError(f"模板 {key!r} 没有实体")

    temp_ids: set[str] = set()
    for entity in entities:
        temp_id = entity["temp_id"]
        if not isinstance(temp_id, str) or not temp_id.strip():
            raise ValueError(f"模板 {key!r} 存在空 temp_id")
        if temp_id in temp_ids:
            raise ValueError(f"模板 {key!r} 的 temp_id {temp_id!r} 重复")
        temp_ids.add(temp_id)
        if not isinstance(entity["name"], str) or not entity["name"].strip():
            raise ValueError(f"模板 {key!r} 的实体 {temp_id!r} 缺少占位名称")
        if entity["kind"] not in ENTITY_KIND_VALUES:
            raise ValueError(f"模板 {key!r} 的实体 {temp_id!r} kind 非法：{entity['kind']!r}")
        if entity["role"] not in ROLE_VALUES:
            raise ValueError(f"模板 {key!r} 的实体 {temp_id!r} role 非法：{entity['role']!r}")

    for relation in template["relations"]:
        for field in ("from_temp_id", "to_temp_id"):
            if relation[field] not in temp_ids:
                raise ValueError(
                    f"模板 {key!r} 的关系引用了不存在的 {field}：{relation[field]!r}")
        if relation["from_temp_id"] == relation["to_temp_id"]:
            raise ValueError(f"模板 {key!r} 存在自环关系 {relation['from_temp_id']!r}")
        if relation["kind"] not in RELATION_KIND_VALUES:
            raise ValueError(f"模板 {key!r} 的关系 kind 非法：{relation['kind']!r}")
        if not isinstance(relation["label"], str) or not relation["label"].strip():
            raise ValueError(f"模板 {key!r} 的关系缺少标签")
        if relation["credibility"] != BLANK_CREDIBILITY:
            raise ValueError(
                f"模板 {key!r} 的关系 credibility 必须为 {BLANK_CREDIBILITY!r}，"
                f"实际为 {relation['credibility']!r}")


def _build_index() -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for template in _TEMPLATES:
        _validate_template(template)
        key = template["key"]
        if key in index:
            raise ValueError(f"模板 key {key!r} 重复")
        index[key] = template
    return index


_INDEX: dict[str, dict[str, Any]] = _build_index()


def list_graph_templates() -> list[dict[str, Any]]:
    """All blank skeletons, in a stable order, as deep copies."""
    return copy.deepcopy([_INDEX[key] for key in TEMPLATE_KEYS])


def get_graph_template(key: str) -> dict[str, Any] | None:
    """One skeleton by ``key``, or ``None`` when the key is unknown."""
    template = _INDEX.get(key) if isinstance(key, str) else None
    if template is None:
        return None
    return copy.deepcopy(template)
