"""Official Greenlight plugin generation, with no custom model-prompt fallback."""
import hashlib
import json
import os
import re
import uuid
import boto3
from botocore.config import Config
from .schema import action_name

BOX_HOST_CONSTRAINT = (
    'Actual Strands Box deployment feedback: its existing coarse MCP allow policy is a fallback '
    'when no per-tool rule matches. Conditional permits alone therefore do not enforce denials. '
    'For this tool-only schema, author an unconditional permit scoped only to the two named tools '
    'and explicit forbid guards for the business restrictions, including approval history. '
    'Do not use conditional permits for Box. Keep business values and conditions derived from '
    'requirements.md; do not change the requirements. The application refuses conditional Box permits.'
)


def fingerprint(policies):
    return hashlib.sha256(json.dumps(policies, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def validate_policies(policies, selected, target, gateway_arn):
    if not isinstance(policies, list) or not 1 <= len(policies) <= 30:
        raise ValueError("Official Greenlight returned no usable policy set")
    resource = f'resource == AgentCore::Gateway::"{gateway_arn}"' if target == 'agentcore' else 'resource'
    actions = [action_name(selected[key], target) for key in ('review_tool', 'execute_tool')]
    action_pattern = '(?:' + '|'.join(re.escape(value) for value in actions) + ')'
    head = re.compile(r'^(permit|forbid)\s*\(\s*principal\s*,\s*action\s*(?:==\s*' + action_pattern
        + r'|in\s*\[\s*' + action_pattern + r'\s*,\s*' + action_pattern + r'\s*\])\s*,\s*'
        + re.escape(resource).replace(r'\ ', r'\s+') + r'\s*\)')
    identifiers = set()
    permitted_actions = set()
    for rule in policies:
        if (not isinstance(rule, dict) or not re.fullmatch(r'gl_[a-z0-9_]{1,57}', rule.get('id', ''))
            or rule['id'] in identifiers or rule['id'] == 'gl_update_gate'
            or not isinstance(rule.get('title'), str) or len(rule['title']) > 150
            or not isinstance(rule.get('statement'), str) or len(rule['statement']) > 10000
            or '@id' in rule['statement']):
            raise ValueError('Invalid generated policy record')
        identifiers.add(rule['id'])
        if not head.match(rule['statement'].strip()) or rule['statement'].count(';') != 1:
            raise ValueError('Generated policy escapes the selected two tools or target resource')
        match = head.match(rule['statement'].strip())
        if target == 'box' and match.group(1) == 'permit' and rule['statement'].strip()[match.end():].strip() != ';':
            raise ValueError('Box requires explicit forbid guards: conditional permits can fall back to the coarse MCP allow')
        if match.group(1) == 'permit':
            permitted_actions.update(action for action in actions if action in match.group(0))
    if target == 'box' and permitted_actions != set(actions):
        raise ValueError('Box requires unconditional scoped permits for both tools, with explicit business forbids')


def bind_gateway(statement, gateway_arn):
    """Bind a schema-mode policy to the Gateway and that Gateway's event history."""
    bound, changed = re.subn(r',\s*resource\s*\)',
        ', resource == AgentCore::Gateway::"' + gateway_arn + '")', statement, count=1)
    if changed != 1:
        raise ValueError('Official schema policy cannot be bound to the selected Gateway')
    matcher = re.compile(r'(AgentCore::Action::"[a-zA-Z0-9_]+"::(?:request|response|error)\s*\{)([^{}]*)(\})')

    def bind_event(match):
        fields = match.group(2)
        if re.search(r'\beventResource\s*:', fields):
            if not re.search(r'\beventResource\s*:\s*resource\s*(?:,|$)', fields):
                raise ValueError('Unexpected event-resource binding in generated policy')
            return match.group(0)
        fields = fields.rstrip().rstrip(',')
        return match.group(1) + fields + (', ' if fields.strip() else '') + 'eventResource: resource ' + match.group(3)

    bound, count = matcher.subn(bind_event, bound)
    if count != len(re.findall(r'::(?:request|response|error)\s*\{', bound)):
        raise ValueError('Generated event matcher needs an unsupported resource adaptation')
    return bound


def normalize(result, selected, target, gateway_arn):
    provenance = result.get('provenance', {})
    if (provenance.get('generator') != 'AWS Greenlight for Agents' or provenance.get('version') != '0.2.2'
        or not provenance.get('records_sha256')):
        raise ValueError('Missing official Greenlight generation evidence')
    policies = []
    for index, rule in enumerate(result['native_policies']['policies'], 1):
        statement = rule['statement']
        if target == 'agentcore':
            # Schema mode has no concrete Gateway. Bind the head and history, then run
            # independent Greenlight checks on the exact bound policy set.
            statement = bind_gateway(statement, gateway_arn)
        policies.append({'id': f'gl_policy_{index}', 'source_id': rule['id'],
            'title': str(rule.get('title') or rule['id'])[:150], 'statement': statement,
            'generated_statement': rule['statement']})
    validate_policies(policies, selected, target, gateway_arn)
    public_result = {key: value for key, value in result.items() if key != 'native_policies'}
    return {**public_result, 'policies': policies, 'sha256': fingerprint(policies),
        'adaptation': {'ids': 'deployment IDs mapped; source IDs retained',
            'resource': gateway_arn if target == 'agentcore' else None,
            'scope': ('Gateway head and historical event resource binding; business predicates unchanged'
                if target == 'agentcore' else 'Original Greenlight statements; no statement adaptation')},
        'workflow': 'AWS Greenlight official agent-policies → authoring gate → native checks → independent verification → application adapter'}


def generate(selected, target, schema, gateway_arn=None, region='us-east-1', feedback=None, progress=None, config=None):
    deployment = config or json.loads(os.environ.get('GREENLIGHT_DEPLOYMENT', '{}'))
    author = deployment.get('author', {})
    if not author.get('runtime_arn'):
        raise ValueError('Official Greenlight generation Runtime is not configured')
    session = str(uuid.uuid4())
    client = boto3.client('bedrock-agentcore', region_name=region,
        config=Config(connect_timeout=15, read_timeout=180, retries={'max_attempts': 0}))
    result = None
    response = None
    host_feedback = '\n'.join(value for value in (
        BOX_HOST_CONSTRAINT if target == 'box' else None, feedback) if value)
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=author['runtime_arn'], runtimeSessionId=session,
            payload=json.dumps({'scenario': selected['id'], 'limit_cents': selected['limit_cents'],
                'target': target, 'gateway_arn': gateway_arn, 'feedback': host_feedback or None}).encode(),
            contentType='application/json', accept='text/event-stream')
        for line in response['response'].iter_lines(chunk_size=1):
            text = line.decode() if isinstance(line, bytes) else line
            if not text.startswith('data:'):
                continue
            event = json.loads(text[5:].strip())
            if isinstance(event, str):
                event = json.loads(event)
            if 'error' in event:
                raise ValueError(event['error'])
            if 'progress' in event and progress:
                progress(event['progress'])
            if 'proposal' in event:
                result = event['proposal']
        if result is None:
            raise ValueError('Official Greenlight generation returned no proposal')
        if result['input']['schema'] != schema:
            raise ValueError('Generation and enforcement schemas differ')
        if (result['input']['requirements'] != selected['requirements']
                or result['input'].get('business_context') != selected['business_context']):
            raise ValueError('Greenlight generation used different business requirements or object mappings')
        result['provenance'].update(runtime_arn=author['runtime_arn'], runtime_version=author['runtime_version'])
        result['input']['deployment_feedback'] = host_feedback or None
        return normalize(result, selected, target, gateway_arn)
    finally:
        if response:
            response['response'].close()
        client.stop_runtime_session(agentRuntimeArn=author['runtime_arn'], runtimeSessionId=session)
