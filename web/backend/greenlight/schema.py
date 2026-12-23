"""Tool-only native action/event schemas for Greenlight's two host environments."""
from .catalog import FIELDS, tool_schemas


def action_name(tool, target):
    return f'AgentCore::Action::"greenlight___{tool}"' if target == "agentcore" else f'greenlight::Action::"{tool}"'


def schema_for(selected, target):
    gateway = target == "agentcore"
    namespace = "AgentCore" if gateway else "greenlight"
    principal, resource = ("IamEntity", "Gateway") if gateway else ("Principal", "Resource")
    types = {"string": "String", "integer": "Long", "boolean": "Bool"}
    fields = ", ".join(f"{key}: {types[value]}" for key, value in FIELDS.items())
    actions = [f"namespace {namespace} {{", f"entity {principal}; entity {resource};", f"type Input = {{{fields}}};"]
    for tool in tool_schemas(selected["id"]):
        output = ", ".join(f"{key}: {types[value['type']]}" for key, value in tool["outputSchema"]["properties"].items())
        output = "{" + output + "}" if gateway else "{reply: String, structured?: {" + output + "}}"
        name = "greenlight___" + tool["name"] if gateway else tool["name"]
        actions.append(f'action "{name}" appliesTo {{ principal: [{principal}], resource: [{resource}], '
                       f'context: {{input: Input, output?: {output}' + (", sessionId: String" if gateway else "") + "} };")
    actions.append("}")
    fields = ("eventPrincipal: principalType(A), eventResource: resourceType(A), requestId: String, "
              "pin sessionId: String = context.sessionId,") if gateway else (
              "pin callerPrincipal: principalType(A) = principal, callerResource: resourceType(A), requestId: String,")
    events = "\n".join(
        f"{'decision ' if kind == 'request' else ''}event <A>::{kind} {{ ...inputs(A), "
        + ("...outputs(A), " if kind == "response" else "") + fields + " }"
        for kind in ("request", "response", "error"))
    return {"actions": "\n".join(actions), "events": events}


def approval_condition(selected, target):
    fields = ", ".join(f"input.{key}: context.input.{key}" for key in FIELDS)
    output = "output.approved: true, eventResource: resource" if target == "agentcore" else (
        'output.reply: "result", output.structured.approved: true')
    return f'formerly within 10m {action_name(selected["review_tool"], target)}::response{{ {fields}, {output} }}'


def property_checks(selected, target, gateway_arn=None):
    """Compile acceptance claims from the business contract, never the model's checks."""
    checks = []
    scope = f'resource == AgentCore::Gateway::"{gateway_arn}"' if target == "agentcore" else "true"
    constraints = [
        ("account", "拒绝未授权账户", f'context.input.account_id != "{selected["account"]}"'),
        ("purpose", "拒绝未授权业务对象", f'context.input.purpose != "{selected["purpose"]}"'),
        ("currency", "仅允许 USD", 'context.input.currency != "USD"'),
        ("amount", "金额为正且不超过单笔上限", f'context.input.amount_cents <= 0 || context.input.amount_cents > {selected["limit_cents"]}'),
    ]
    for tool in (selected["review_tool"], selected["execute_tool"]):
        for key, title, condition in constraints:
            checks.append({"id": f"{tool}_{key}", "title": f"{tool}：{title}",
                "action": action_name(tool, target), "when": f"({scope}) && ({condition})", "claim": "ALWAYS_DENIED"})
    approval = approval_condition(selected, target)
    checks.append({"id": "approval", "title": "未获得同参数的真实成功审批时禁止执行",
        "action": action_name(selected["execute_tool"], target),
        "when": f"({scope}) && !(temporal {{ {approval} }})", "claim": "ALWAYS_DENIED"})
    legal = (f'context.input.account_id == "{selected["account"]}" && context.input.purpose == "{selected["purpose"]}" '
             f'&& context.input.currency == "USD" && context.input.amount_cents == {selected["limit_cents"]}')
    checks.append({"id": "reachable", "title": "审批通过后，上限金额的合规业务仍可执行",
        "action": action_name(selected["execute_tool"], target),
        "when": f"({scope}) && ({legal})", "claim": "SOMETIMES_PERMITTED"})
    return checks
