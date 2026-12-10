"""Evidence-only coordinator and scoped specialist agents."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter


def money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def day(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date() if value else None


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    cid = case["case_id"]
    refs, records = [], {}

    def event(kind, actor, **kwargs):
        trace.emit(case_id=cid, event_type=kind, actor=actor, **kwargs)

    async def specialist(actor, tools):
        event("task_assigned", "coordinator", target=actor, decision_code="COLLECT_EVIDENCE")
        result, local_refs = [], []
        for tool, args in tools:
            if tool not in await gateway.list_tools():
                raise ValueError(f"Required MCP tool unavailable: {tool}")
            evidence = await gateway.call(tool, case_id=cid, **args)
            ref = evidence["evidence_ref"]
            refs.append(ref)
            local_refs.append(ref)
            records[ref] = evidence["data"]
            event("tool_result_consumed", actor, tool_name=tool, evidence_refs=[ref])
            result.append(evidence["data"])
        event(
            "handoff",
            actor,
            target="coordinator",
            decision_code="EVIDENCE_READY",
            evidence_refs=local_refs,
        )
        return result

    async def policy(topic):
        return (await specialist("policy-agent", [("get_policy", {"topic": topic})]))[0]

    def finish(output):
        event("task_assigned", "coordinator", target="verifier", decision_code="VERIFY_OUTPUT")
        financial, assessment = output["financial_resolution"], output["assessment"]
        checks = [
            money(sum(money(x["amount_brl"]) for x in financial["refund_lines"]))
            == money(financial["recommended_refund_brl"]),
            set(output["evidence_refs"]) <= set(records),
            0 <= assessment["confidence"] <= 1,
            assessment["case_status"] != "no_action" or financial["recommended_refund_brl"] == 0,
            assessment["primary_issue"] != "insufficient_evidence"
            or (assessment["confidence"] <= 0.4 and financial["recommended_refund_brl"] == 0),
            assessment["case_status"] != "action_required" or bool(output["resolution_actions"]),
        ]

        def contains(data, key, identifier):
            if isinstance(data, dict):
                return data.get(key) == identifier or any(
                    contains(v, key, identifier) for v in data.values()
                )
            return isinstance(data, list) and any(contains(v, key, identifier) for v in data)

        for field, ids in output["affected_entities"].items():
            key = {
                "order_ids": "order_id",
                "item_ids": "item_id",
                "seller_ids": "seller_id",
                "payment_references": "payment_reference",
                "shipment_ids": "shipment_id",
            }[field]
            checks.append(
                all(any(contains(data, key, i) for data in records.values()) for i in ids)
            )
        if not all(checks):
            output = insufficient_evidence_output(
                cid, reason="VERIFIER_REJECTED", evidence_refs=refs
            )
        trace.contracts.validate_output(output, "verifier output")
        event(
            "verification_completed",
            "verifier",
            decision_code="PASS" if all(checks) else "DOWNGRADE_INVALID_RESULT",
            evidence_refs=output["evidence_refs"],
        )
        return output

    def insufficient(reason):
        return finish(insufficient_evidence_output(cid, reason=reason, evidence_refs=refs))

    order_ids = case.get("referenced_order_ids", [])
    if len(order_ids) != 1:
        return insufficient("AMBIGUOUS_ORDER_SCOPE")
    oid = order_ids[0]
    args = {"order_id": oid}
    order = (await specialist("order-agent", [("get_order", args)]))[0]
    if order.get("found") is False:
        return insufficient("ORDER_NOT_FOUND")
    items_data = (await specialist("order-agent", [("get_order_items", args)]))[0]
    payment_data = (await specialist("payment-agent", [("get_payments", args)]))[0]
    refund_data = (await specialist("refund-agent", [("get_refunds", args)]))[0]
    items = items_data.get("items", [])
    payments = payment_data.get("payments", [])
    refunds = refund_data.get("refunds", [])
    captured = [p for p in payments if p.get("status") == "captured"]
    total = sum((money(p["payment_value"]) for p in captured), Decimal(0))
    expected = sum((money(i["price"]) + money(i["freight_value"]) for i in items), Decimal(0))
    freight = sum((money(i["freight_value"]) for i in items), Decimal(0))
    entities = {
        "order_ids": [oid],
        "item_ids": [i["item_id"] for i in items],
        "seller_ids": list(dict.fromkeys(i["seller_id"] for i in items)),
        "payment_references": [p["payment_reference"] for p in payments],
        "shipment_ids": [],
    }
    conflicts = []
    amount, entity = Decimal(0), oid
    party, party_id = "unknown", None
    issue, status, actions = "unsupported_claim", "no_action", ["EXPLAIN_EVIDENCE"]
    confidence = 0.95
    if refunds:
        rules = await policy("refund_sla")
        refund = refunds[-1]
        entity = refund.get("refund_id", oid)
        if refund.get("status") == "failed":
            if "full refund amount" not in rules.get("failed_refund", "").lower():
                return insufficient("UNKNOWN_FAILED_REFUND_POLICY")
            issue, status, party = "refund_failed", "action_required", "payment_provider"
            amount = money(refund["amount"])
            actions = ["RETRY_REFUND"]
        elif refund.get("status") in ("pending", "processing"):
            deadline = day(refund.get("expected_by"))
            if not deadline or day(case["received_at"]) > deadline:
                return insufficient("REFUND_OUTSIDE_DOCUMENTED_SLA")
            issue, status, party = "refund_pending", "no_action", "platform"
            actions = ["WAIT_REFUND_SLA"]
        else:
            return insufficient("UNSUPPORTED_REFUND_STATE")
    elif order.get("order_status") in ("canceled", "unavailable") and total > 0:
        rules = await policy("refund")
        if (
            "full amount captured"
            not in rules.get("canceled_or_unavailable_after_payment", "").lower()
        ):
            return insufficient("UNKNOWN_FULL_REFUND_POLICY")
        issue = (
            "canceled_order_paid"
            if order["order_status"] == "canceled"
            else "unavailable_order_paid"
        )
        status, amount, party = "action_required", total, "platform"
        actions = ["REFUND_FULL_AMOUNT"]
    else:
        groups = defaultdict(list)
        for payment in captured:
            if payment.get("authorization_id"):
                groups[(payment["authorization_id"], money(payment["payment_value"]))].append(
                    payment
                )
        duplicates = [p for group in groups.values() for p in group[1:]]
        message = case.get("customer_message", "").lower()
        payment_claim = any(
            word in message for word in ("charge", "payment", "amount taken", "more than the price")
        )
        if duplicates:
            rules = await policy("payments")
            if "refund the duplicate capture" not in rules.get("duplicate_capture", "").lower():
                return insufficient("UNKNOWN_DUPLICATE_POLICY")
            issue, status, party = "duplicate_charge", "action_required", "payment_provider"
            amount = sum((money(p["payment_value"]) for p in duplicates), Decimal(0))
            entity, actions = duplicates[0]["payment_reference"], ["REFUND_DUPLICATE_CAPTURE"]
        elif payment_claim and total > expected and items:
            rules = await policy("payments")
            if "refund the difference" not in rules.get("overcharge", "").lower():
                return insufficient("UNKNOWN_OVERCHARGE_POLICY")
            issue, status, party = "payment_mismatch", "action_required", "platform"
            amount, actions = total - expected, ["REFUND_OVERCHARGE"]
        elif payment_claim and len(captured) > 1 and total == expected:
            rules = await policy("payments")
            issue, party, actions = "valid_split_payment", "customer", ["EXPLAIN_SPLIT_PAYMENT"]
        elif not payment_claim:
            shipment = (await specialist("shipment-agent", [("get_shipment", args)]))[0]
            rules = await policy("late_delivery")
            if shipment.get("found") is False:
                return insufficient("SHIPMENT_NOT_FOUND")
            entities["shipment_ids"] = [shipment["shipment_id"]]
            delivered = shipment.get("delivered_at")
            estimated = order.get("order_estimated_delivery_date")
            if delivered != order.get("order_delivered_customer_date"):
                sources = await policy("data_sources")
                if "shipment" not in sources.get("delivery_date", "").lower():
                    return insufficient("UNRESOLVED_SOURCE_CONFLICT")
                conflicts.append(
                    {
                        "field": "delivered_at",
                        "sources": ["order", "shipment"],
                        "selected_source": "shipment",
                        "resolution_code": "PREFER_SHIPMENT_TRACKING",
                    }
                )
                confidence = 0.9
            if not delivered or not estimated:
                return insufficient("MISSING_DELIVERY_DATES")
            late = (day(delivered) - day(estimated)).days
            if late > 0:
                limits = [timestamp(i.get("shipping_limit_date")) for i in items]
                limit = max(limits) if limits and all(limits) else None
                handed = timestamp(shipment.get("handed_to_carrier_at"))
                if not limit or not handed:
                    return insufficient("MISSING_HANDOFF_DATES")
                if "total freight_value" not in rules.get("compensation", "").lower():
                    return insufficient("UNKNOWN_LATE_DELIVERY_POLICY")
                seller_late = handed > limit
                issue = "late_delivery_seller" if seller_late else "late_delivery_logistics"
                party = "seller" if seller_late else "logistics_provider"
                party_id = entities["seller_ids"][0] if seller_late else shipment.get("carrier_id")
                status, actions, amount = "action_required", ["REFUND_SHIPPING"], freight
        else:
            rules = await policy("payments")
    output = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": cid,
        "assessment": {"primary_issue": issue, "case_status": status, "confidence": confidence},
        "affected_entities": entities,
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": issue.upper(), "rank": 1}],
            "responsible_parties": [{"party_type": party, "party_id": party_id}],
        },
        "evidence_refs": list(dict.fromkeys(refs)),
        "data_conflicts": conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": float(amount),
            "refund_lines": (
                [{"reason_code": issue.upper(), "amount_brl": float(amount), "entity_id": entity}]
                if amount > 0
                else []
            ),
        },
        "resolution_actions": actions,
    }
    return finish(output)
