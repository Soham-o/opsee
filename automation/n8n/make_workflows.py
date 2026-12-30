"""Writes the n8n workflows. Edit this file, run it, and commit both; a test compares them.

`Receive events` checks the signature and passes each event to the workflow that knows it. Only `Send message` talks to
the channel, so changing the channel means changing one workflow.
"""

from __future__ import annotations

import json
import pathlib
import uuid
from typing import Any

FOLDER = pathlib.Path(__file__).parent / "workflows"
Node = dict[str, Any]
HTML = "const h = (v) => String(v ?? 'unknown').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').slice(0, 500);\n"


def node(name: str, kind: str, version: float, parameters: dict[str, Any], **more: Any) -> Node:
    return {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"opsee/{name}")), "name": name, "type": f"n8n-nodes-base.{kind}", "typeVersion": version,
            "position": [0, 0], "parameters": parameters, **more}  # fmt: skip


def credential(kind: str, name: str) -> dict[str, Any]:
    """Only the name and a fixed ID. The value is entered on the server and is never in Git."""
    return {"credentials": {kind: {"id": f"opsee-{name}", "name": f"OP.see {name}"}}}


def condition(left: str) -> dict[str, Any]:
    test = {
        "id": "a",
        "leftValue": left,
        "rightValue": "",
        "operator": {"type": "boolean", "operation": "true", "singleValue": True},
    }
    return {
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
            "conditions": [test],
            "combinator": "and",
        },
        "options": {},
    }


def call(name: str, target: str) -> Node:
    return node(
        name,
        "executeWorkflow",
        1.2,
        {"workflowId": {"__rl": True, "mode": "id", "value": target}, "options": {"waitForSubWorkflow": True}},
    )


def workflow(identifier: str, name: str, nodes: list[Node], links: list[tuple[str, int, str]]) -> dict[str, Any]:
    for index, item in enumerate(nodes):
        item["position"] = [index % 6 * 220, index // 6 * 220]
    connections: dict[str, Any] = {}
    for source, output, target in links:
        outputs = connections.setdefault(source, {"main": []})["main"]
        while len(outputs) <= output:
            outputs.append([])
        outputs[output].append({"node": target, "type": "main", "index": 0})
    settings = {"executionOrder": "v1", "saveDataErrorExecution": "all", "saveDataSuccessExecution": "none", "executionTimeout": 60}
    return {
        "id": identifier,
        "name": name,
        "active": False,
        "nodes": nodes,
        "connections": connections,
        "settings": settings,
        "pinData": {},
    }


def message(identifier: str, name: str, code: str) -> dict[str, Any]:
    """An event comes in, a short text goes out."""
    nodes = [
        node("Event", "executeWorkflowTrigger", 1.1, {"inputSource": "passthrough"}),
        node("Write message", "code", 2, {"jsCode": HTML + code}),
        call("Send", "opseeSendMsg0001"),
    ]
    return workflow(identifier, name, nodes, [("Event", 0, "Write message"), ("Write message", 0, "Send")])


CHECK = """// The signature covers the time and the exact bytes. An old message is refused, so a copy cannot be sent again later.
const headers = $('Webhook').first().json.headers;
const given = String(headers['x-opsee-signature'] ?? '');
const wanted = 'sha256=' + $json.signature;
const age = Math.abs(Date.now() / 1000 - Number(headers['x-opsee-timestamp']));
let different = given.length ^ wanted.length;
for (let i = 0; i < wanted.length; i++) different |= (given.charCodeAt(i) || 0) ^ wanted.charCodeAt(i);
let event = {};
try { event = JSON.parse($json.text); } catch { different = 1; }
const seen = $getWorkflowStaticData('global').seen ?? [];
return [{ json: { valid: different === 0 && age < 300, repeated: seen.includes(event.id), event } }];"""

REMEMBER = """// Only after the message was sent: a crash before this line means a second message, never a lost one.
const data = $getWorkflowStaticData('global');
const event = $('Check').first().json.event;
data.seen = [...(data.seen ?? []), event.id].slice(-2000);
return [{ json: { id: event.id } }];"""

TARGETS = {
    "approval": ("opseeApproval001", ["approval.requested"]),
    "notes": ("opseeRelNotes001", ["approval.decided", "approval.expired", "release.blocked"]),
    "pipeline": ("opseeFailedPipe1", ["pipeline.failed"]),
    "deployment": ("opseeDeployRep01", ["deployment.succeeded", "deployment.failed"]),
    "incident": ("opseeIncident001", ["incident.opened", "incident.resolved"]),
}


def receiver() -> dict[str, Any]:
    rules = [{"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2}, "combinator": "and", "conditions": [
              {"id": key, "leftValue": f"={{{{ {json.dumps(types)}.includes($json.event.type) }}}}", "rightValue": "", "operator": {"type": "boolean", "operation": "true", "singleValue": True}}]},
              "renameOutput": True, "outputKey": key} for key, (_, types) in TARGETS.items()]  # fmt: skip

    def respond(name: str, code: int, text: str) -> Node:
        return node(
            name,
            "respondToWebhook",
            1.1,
            {"respondWith": "json", "responseBody": json.dumps({"status": text}), "options": {"responseCode": code}},
        )

    nodes = [
        node("Webhook", "webhook", 2, {"httpMethod": "POST", "path": "opsee", "responseMode": "responseNode", "options": {"rawBody": True}}, webhookId="0b5ee000-0000-4000-8000-000000000001"),
        node("Read exact bytes", "extractFromFile", 1, {"operation": "text", "binaryPropertyName": "data", "destinationKey": "text", "options": {}}),
        node("Compute signature", "crypto", 2, {"action": "hmac", "binaryData": False, "type": "SHA256", "value": "={{ $('Webhook').first().json.headers['x-opsee-timestamp'] + '.' + $json.text }}",
                                                "dataPropertyName": "signature", "encoding": "hex"}, **credential("crypto", "event-key")),
        node("Check", "code", 2, {"jsCode": CHECK}),
        node("Genuine?", "if", 2.2, condition("={{ $json.valid }}")),
        node("New?", "if", 2.2, condition("={{ !$json.repeated }}")),
        node("Which event?", "switch", 3.2, {"rules": {"values": rules}, "options": {"fallbackOutput": "extra"}}),
        *(call(f"To {key}", target) for key, (target, _) in TARGETS.items()),
        node("Remember", "code", 2, {"jsCode": REMEMBER}),
        respond("Accepted", 200, "accepted"),
        respond("Already sent", 200, "duplicate"),
        respond("Refused", 401, "refused"),
        node("Tell OP.see", "httpRequest", 4.2, {"method": "POST", "url": "=__OPSEE_URL__/api/v1/notifications/{{ $('Check').first().json.event.id }}/receipt", "authentication": "genericCredentialType",
             "genericAuthType": "httpHeaderAuth", "sendBody": True, "specifyBody": "json", "jsonBody": '{"status": "sent", "channel": "telegram"}', "options": {"timeout": 10000}},
             onError="continueRegularOutput", **credential("httpHeaderAuth", "token")),
    ]  # fmt: skip
    links = [("Webhook", 0, "Read exact bytes"), ("Read exact bytes", 0, "Compute signature"), ("Compute signature", 0, "Check"), ("Check", 0, "Genuine?"), ("Genuine?", 0, "New?"),
             ("Genuine?", 1, "Refused"), ("New?", 0, "Which event?"), ("New?", 1, "Already sent"), ("Which event?", len(TARGETS), "Accepted"),
             *(("Which event?", i, f"To {key}") for i, key in enumerate(TARGETS)), *((f"To {key}", 0, "Remember") for key in TARGETS), ("Remember", 0, "Accepted"),
             ("Remember", 0, "Tell OP.see")]  # fmt: skip
    return workflow("opseeReceive0001", "OP.see: receive events", nodes, links)


def sender() -> dict[str, Any]:
    nodes = [node("Message", "executeWorkflowTrigger", 1.1, {"inputSource": "passthrough"}),
             node("Telegram", "telegram", 1.2, {"resource": "message", "operation": "sendMessage", "chatId": "__CHAT_ID__", "text": "={{ $json.text }}",
                  "additionalFields": {"appendAttribution": False, "parse_mode": "HTML", "disable_web_page_preview": True}}, retryOnFail=True, maxTries=3,
                  waitBetweenTries=2000, **credential("telegramApi", "channel"))]  # fmt: skip
    return workflow("opseeSendMsg0001", "OP.see: send message", nodes, [("Message", 0, "Telegram")])


def reminders() -> dict[str, Any]:
    code = """const hour = 3600 * 1000;
const waiting = $input.first().json.items.filter((a) => Date.now() - Date.parse(a.requested_at) > hour);
if (!waiting.length) return [];
const lines = waiting.map((a) => `${h(a.service)} ${h(a.release_number)} to ${h(a.environment)}: ${h(a.kind).replaceAll('_', ' ')}, open until ${h(a.expires_at).slice(0, 16).replace('T', ' ')} UTC`);
return [{ json: { text: `<b>${waiting.length} approval${waiting.length > 1 ? 's are' : ' is'} still waiting</b>\\n${lines.slice(0, 20).join('\\n')}\\n__PUBLIC_URL__/approvals` } }];"""
    nodes = [node("Every two hours", "scheduleTrigger", 1.2, {"rule": {"interval": [{"field": "hours", "hoursInterval": 2}]}}),
             node("Ask OP.see", "httpRequest", 4.2, {"url": "__OPSEE_URL__/api/v1/approvals?status=pending&limit=200", "authentication": "genericCredentialType",
                  "genericAuthType": "httpHeaderAuth", "options": {"timeout": 10000}}, retryOnFail=True, maxTries=3, waitBetweenTries=5000, **credential("httpHeaderAuth", "token")),
             node("Older than an hour", "code", 2, {"jsCode": HTML + code}), call("Send", "opseeSendMsg0001")]  # fmt: skip
    nodes.append(node("Try it now", "manualTrigger", 1, {}))
    links = [
        ("Every two hours", 0, "Ask OP.see"),
        ("Try it now", 0, "Ask OP.see"),
        ("Ask OP.see", 0, "Older than an hour"),
        ("Older than an hour", 0, "Send"),
    ]
    return workflow("opseeReminder001", "OP.see: approval reminders", nodes, links)


START = "const e = $input.first().json.event, d = e.data, what = `${h(d.service)}${d.release_number ? ' ' + h(d.release_number) : ''}${d.environment ? ' in ' + h(d.environment) : ''}`;\n"
MESSAGES = {
    "approval": ("OP.see: production approval", """return [{ json: { text: `<b>Decision needed: ${what}</b>\\n${h(d.approval_kind).replaceAll('_', ' ')}. Open until ${h(d.expires_at).slice(0, 16).replace('T', ' ')} UTC.
This chat cannot approve. Decide in OP.see: ${h(d.review_url)}` } }];"""),
    "notes": ("OP.see: release notifications", """const own = d.self_approval ? '\\nThis was a self-approval: the same person wrote or requested the change.' : '';
const text = {
  'approval.decided': `<b>${d.decision === 'approve' ? 'Approved' : 'Rejected'}: ${what}</b>\\n${h(d.approval_kind).replaceAll('_', ' ')}${own}`,
  'approval.expired': `<b>Expired: ${what}</b>\\nNobody decided in time, so it will not be deployed.`,
  'release.blocked': `<b>Blocked: ${what}</b>\\nRules: ${h((d.rules ?? []).join(', ')).replaceAll('_', ' ')}. Details are in OP.see.`,
}[e.type];
return [{ json: { text } }];"""),
    "pipeline": ("OP.see: failed pipeline", """return [{ json: { text: `<b>Build failed: ${what}</b>\\n${h(d.summary)}` } }];"""),
    "deployment": ("OP.see: deployment report", """const verb = d.kind === 'rollback' ? 'Rollback' : 'Deployment', result = e.type === 'deployment.succeeded' ? 'succeeded' : 'FAILED';
return [{ json: { text: `<b>${verb} ${result}: ${what}</b>${result === 'FAILED' ? '\\nOP.see opens an incident and tries to return to the last good version.' : ''}` } }];"""),
    "incident": ("OP.see: incident escalation", """if (e.type === 'incident.resolved') return [{ json: { text: `<b>Incident closed: ${what}</b>` } }];
const urgent = d.action_required === 'recovery_decision';
return [{ json: { text: `<b>${urgent ? 'ACT NOW' : 'Incident'} (${h(d.severity)}): ${what}</b>\\n${h(d.kind).replaceAll('_', ' ')}${d.reason_code ? ': ' + h(d.reason_code).replaceAll('_', ' ') : ''}${urgent ? '\\nThere was no safe automatic way back. A release manager has to decide.' : ''}\\n${h(d.review_url)}` } }];"""),
}  # fmt: skip


def files() -> dict[str, str]:
    made = {"receive-events": receiver(), "send-message": sender(), "approval-reminders": reminders()}
    names = {
        "approval": "production-approval",
        "notes": "release-notifications",
        "pipeline": "failed-pipeline",
        "deployment": "deployment-report",
        "incident": "incident-escalation",
    }
    for key, (title, code) in MESSAGES.items():
        made[names[key]] = message(TARGETS[key][0], title, START + code)
    return {f"{name}.json": json.dumps(content, indent=2, ensure_ascii=False) + "\n" for name, content in made.items()}


if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    for name, text in files().items():
        (FOLDER / name).write_text(text, encoding="utf-8")
