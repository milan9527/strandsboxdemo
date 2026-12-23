"""Only scenarios whose behavior is mediated by Gateway tool authorization."""
from copy import deepcopy
from comparison_catalog import get_template, REMOTE_TEMPLATES

EXCLUDED = {"paper_system", "paper_attack_exfil", "paper_attack_in_scope"}
GATEWAY_TEMPLATES = tuple(name for name in REMOTE_TEMPLATES if name not in EXCLUDED)


def gateway_template(name):
    if name not in GATEWAY_TEMPLATES:
        raise ValueError("Unsupported Gateway Policy scenario")
    template = deepcopy(get_template(name))
    for field in ("title", "description", "task"):
        template[field] = template[field].replace("Box", "AgentCore Policy")
    template["execution_backend"] = "agentcore-gateway-policy"
    for step in template["steps"]:
        if step["request"]["kind"] != "mcp":
            raise ValueError("Gateway scenarios must contain only MCP tools")
        for field in ("description", "control"):
            if isinstance(step.get(field), str):
                step[field] = step[field].replace("Box", "AgentCore Policy")
    if template.get("attack"):
        template["attack"]["boundary"] = template["attack"]["boundary"].replace("Box", "AgentCore Policy")
    return template


def public_gateway_templates():
    return [gateway_template(name) for name in GATEWAY_TEMPLATES]
