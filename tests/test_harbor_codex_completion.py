import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'harbor_codex_completion.py'
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))
THREAD = '11111111-2222-4333-8444-555555555555'


def test_native_process_diagnostics_are_private_not_merged_into_event_stream(tmp_path, monkeypatch, capfd):
    diagnostics = tmp_path / 'codex-diagnostics.log'
    launch = runpy.run_path(str(SCRIPT))['main']
    popen = subprocess.Popen
    command = [sys.executable, '-c', 'import sys; print("{}", flush=True); '
               'print("native diagnostic", file=sys.stderr, flush=True)']
    for name, value in {'AGENT_LOGS': tmp_path, 'check_network': lambda *_: True,
                        'supervise_engine_writers': lambda: True, 'engine_finished': lambda *_: True,
                        'make_completion': lambda *_: {}}.items():
        monkeypatch.setitem(launch.__globals__, name, value)
    monkeypatch.setattr(subprocess, 'Popen', lambda _argv, **options: popen(command, **options))
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), 'exec'])
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    assert launch() == 0
    assert tuple(capfd.readouterr()) == ('{}\n', '')
    assert diagnostics.read_bytes() == b'native diagnostic\n'
    assert diagnostics.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        launch()


def jsonl(path, entries):
    path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries), encoding='utf-8')


def rollout(kind, **payload):
    return {'type': kind, 'payload': payload}


def test_native_control_requires_exact_first_turn_input(tmp_path):
    seen = runpy.run_path(str(SCRIPT))['native_control_seen']
    trajectory = tmp_path / 'rollout.jsonl'
    start = rollout('session_meta', id=THREAD)
    begin = rollout('event_msg', type='task_started', turn_id='turn', root_turn_id='turn')
    context = rollout('turn_context', cwd='/workspace', turn_id='turn', root_turn_id='turn')
    control = b'fixture control\n'
    message = rollout('response_item', type='message', role='user', content=[{'type': 'input_text',
        'text': '# AGENTS.md instructions for /workspace\n\n<INSTRUCTIONS>\nfixture control\n\n</INSTRUCTIONS>'}],
        internal_chat_message_metadata_passthrough={'turn_id': 'turn',
                                                   'content_item_kinds': ['agents_md.instructions']})
    prompt = rollout('response_item', type='message', role='user', content=[{'type': 'input_text', 'text': 'task\n'}],
                     internal_chat_message_metadata_passthrough={'turn_id': 'turn', 'content_item_kinds': ['user.text']})
    spoof = rollout('response_item', **{**message['payload'], 'internal_chat_message_metadata_passthrough': {
        'turn_id': 'turn', 'content_item_kinds': ['user.text']}})
    first_tool = rollout('response_item', type='function_call', name='exec_command', call_id='first')
    for records, matched in (([start, begin, message, context, prompt, first_tool], True),
                             ([start, begin, spoof, context, prompt, first_tool], False),
                             ([start, begin, first_tool, message, context, prompt], False),
                             ([start, begin, message, message, context, prompt], False),
                             ([start, begin, context, message, prompt, first_tool], False),
                             ([start, begin, message, rollout('turn_context', cwd='/elsewhere'), prompt], False)):
        jsonl(trajectory, records)
        assert bool(seen(trajectory, control, b'task\n')) is matched
    assert not seen(trajectory, b'other control', b'task\n')


def paginated_item(kind, **fields):
    return {'type': 'item_completed', 'thread_id': THREAD, 'turn_id': 'turn',
            'item': {'type': kind, **fields}}


def test_cli_usage_keeps_only_supported_terminal_counts(tmp_path):
    usage = runpy.run_path(str(SCRIPT))['cli_usage']
    trace = tmp_path / 'codex.jsonl'
    jsonl(trace, [{'type': 'turn.completed', 'usage': {'input_tokens': 120, 'cached_input_tokens': 0,
        'output_tokens': 4, 'reasoning_output_tokens': True, 'cache_write_input_tokens': -1, 'unknown': 30}}])
    assert usage(trace) == {'input_tokens': 120, 'cached_input_tokens': 0, 'output_tokens': 4}
    jsonl(trace, [{'type': 'turn.failed', 'usage': {'input_tokens': 120}}])
    assert usage(trace) is None


def test_projected_command_preserves_actual_visible_output(tmp_path):
    native = runpy.run_path(str(SCRIPT))
    session = tmp_path / 'session.jsonl'
    aggregate = 'prefix' + 'x' * 80 + 'suffix'
    visible = 'prefix\n\n…80 chars truncated…\n\nsuffix'
    rows = [rollout('session_meta', id=THREAD, cli_version='0.172.0', model_provider='openai'),
            rollout('turn_context', cwd='/workspace', turn_id='turn', root_turn_id='turn',
                    model='gpt-6.2-sol', effort='medium'),
            rollout('response_item', type='function_call', name='exec_command', call_id='call_1',
                    arguments=json.dumps({'cmd': 'echo hello', 'max_output_tokens': 64})),
            rollout('event_msg', **paginated_item('CommandExecution', id='call_1', command=['echo', 'hello'],
                                                  status='completed', exit_code=0, aggregated_output=aggregate)),
            rollout('response_item', type='function_call_output', call_id='call_1', output=visible)]
    jsonl(session, rows)
    projected = native['jsonl'](native['scoring_projection'](session.read_bytes()))
    assert [entry['native_ordinal'] for entry in projected] == list(range(5))
    assert projected[-1] == {'event': 'model_visible_result', 'native_ordinal': 4, 'timestamp': None,
                             'output': visible, 'call_id': 'call_1', 'truncated': True}
    assert projected[-2]['output'] == aggregate
    assert projected[-3]['arguments'] == {'cmd': 'echo hello'}
    rows[-1]['payload']['output'] = visible.replace('80 chars', '81 chars')
    jsonl(session, rows)
    with pytest.raises(ValueError):
        native['scoring_projection'](session.read_bytes())


def test_native_codex_token_truncation_preserves_the_visible_excerpt():
    native = runpy.run_path(str(SCRIPT))
    aggregate = 'start\n' + ''.join(f'{index}\n' for index in range(1, 3001)) + 'end\n'
    prefix, suffix = aggregate[:200], aggregate[-200:]
    visible = (f'Warning: truncated output (original token count: 3476)\n'
               f'Total output lines: {len(aggregate.splitlines())}\n\n'
               f'{prefix}…3376 tokens truncated…{suffix}')
    response = ('Wall time: 0.2515 seconds\nOriginal token count: 3476\nOutput:\n' + visible)
    header = native['COMMAND_RESPONSE_HEADER'].match(response)
    assert header and int(header['token_count']) == 3476
    assert native['visible_output'](response[header.end():], aggregate,
                                    original_tokens=int(header['token_count']))

    records = [
        {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'exec_command',
         'call_id': 'call_1', 'arguments': json.dumps({'cmd': 'fixture-command'})}},
        {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
         'type': 'CommandExecution', 'id': 'call_1', 'command': ['fixture-command'],
         'status': 'completed', 'exit_code': 0, 'aggregated_output': aggregate}}},
        {'type': 'response_item', 'payload': {'type': 'function_call_output', 'call_id': 'call_1',
         'output': response}},
    ]
    projected = native['bound_command_responses'](records)
    assert projected[2] == ('model_visible_result', {
        'call_id': 'call_1', 'output': visible, 'truncated': True, 'command_wall_seconds': 0.2515})

    mismatched = [
        response.replace('Original token count: 3476', 'Original token count: 3475'),
        response.replace('original token count: 3476', 'original token count: 3475', 1),
        response.replace('Total output lines: 3002', 'Total output lines: 3001'),
        response.replace(prefix, prefix[:-1] + 'y'),
        response.replace('3376 tokens truncated', '3375 tokens truncated'),
        response.replace('3376 tokens truncated', '3476 tokens truncated'),
    ]
    for output in mismatched:
        records[2]['payload']['output'] = output
        with pytest.raises(ValueError):
            native['bound_command_responses'](records)


def test_command_projection_preserves_explicit_permission_and_tty():
    command_input = runpy.run_path(str(SCRIPT))['command_input']
    argv = ['/bin/bash', '-lc', 'echo fixture']
    arguments = {'cmd': 'echo fixture', 'sandbox_permissions': 'require_escalated', 'tty': True,
                 'justification': 'Fixture confirmation', 'prefix_rule': ['echo']}
    assert command_input('exec_command', json.dumps(arguments), argv) == arguments
    with pytest.raises(ValueError):
        command_input('exec_command', json.dumps({**arguments, 'tty': 'true'}), argv)


def test_native_command_polls_bind_to_one_origin_without_inventing_completions(tmp_path):
    native = runpy.run_path(str(SCRIPT))
    session = tmp_path / 'session.jsonl'
    envelope = 'Chunk ID: ab10\nWall time: 0.0000 seconds\n{}\nOutput:\n{}'
    running = 'Process running with session ID 42'
    ended = 'Process exited with code 2'
    origin = rollout('response_item', type='function_call', name='exec_command', call_id='origin',
                     arguments=json.dumps({'cmd': 'echo hello'}))
    origin_output = rollout('response_item', type='function_call_output', call_id='origin',
                            output=envelope.format(running, 'hello'))
    poll = rollout('response_item', type='function_call', name='write_stdin', call_id='poll',
                   arguments=json.dumps({'session_id': 42, 'chars': ''}))
    poll_output = rollout('response_item', type='function_call_output', call_id='poll',
                          output=envelope.format(running, ' again'))
    terminal_poll = rollout('response_item', **{**poll['payload'], 'call_id': 'last'})
    terminal_output = rollout('response_item', **{**poll_output['payload'], 'call_id': 'last',
                                                   'output': envelope.format(ended, '!')})
    completion = rollout('event_msg', **paginated_item('CommandExecution', id='origin',
                         command=['echo', 'hello'], process_id='42', status='failed', exit_code=2,
                         aggregated_output='hello again!'))
    start = [rollout('session_meta', id=THREAD, cli_version='0.172.0', model_provider='openai'),
             rollout('turn_context', cwd='/workspace', turn_id='turn', root_turn_id='turn',
                     model='gpt-6.2-sol', effort='medium')]
    flow = [origin, origin_output, poll, poll_output, completion, terminal_poll, terminal_output]
    delayed_completion = [*flow[:4], terminal_poll, terminal_output, completion]
    for records, visible in ((flow, ['hello', ' again', '!']), (delayed_completion, ['hello', ' again', '!']),
                             (flow[:5], ['hello', ' again'])):
        jsonl(session, [*start, *records])
        rows = native['jsonl'](native['scoring_projection'](session.read_bytes()))
        assert [row['output'] for row in rows if row['event'] == 'model_visible_result'] == visible
        assert [row['call_id'] for row in rows if row['event'] == 'command_result'] == ['origin']
        command = next(row for row in rows if row['event'] == 'command_result')
        assert command['output'] == 'hello again!'
        assert command.get('terminal_output_unobserved', False) == (records == flow[:5])
        assert rows[4]['origin_call_id'] == 'origin'
        assert rows[5]['origin_call_id'] == 'origin'
    bad_poll = rollout('response_item', **{**poll['payload'], 'arguments': '{"session_id":99,"chars":""}'})
    bad_results = [envelope.format('Process running with session ID 99', ' again'),
                   envelope.format(running, ' not the visible stream')]
    failures = [[origin, poll, origin_output, poll_output, completion], [poll, poll_output, completion],
                [origin, origin_output, bad_poll, poll_output, completion],
                [*flow, poll_output], [*flow, rollout('response_item', **{**poll['payload'], 'call_id': 'late'})],
                [*flow[:-1], rollout('response_item', **{**terminal_output['payload'],
                  'output': envelope.format('Process exited with code 0', '!')})],
                [*flow[:-1], rollout('response_item', **{**terminal_output['payload'],
                  'output': envelope.format(ended, '')})]]
    failures.extend([*flow[:3], rollout('response_item', **{**poll_output['payload'], 'output': output}), completion]
                    for output in bad_results)
    for records in failures:
        jsonl(session, [*start, *records])
        with pytest.raises(ValueError):
            native['scoring_projection'](session.read_bytes())


def test_native_rejects_mismatched_command_and_missing_aggregate():
    native = runpy.run_path(str(SCRIPT))
    with pytest.raises(ValueError):
        native['command_input']('exec_command', '{"cmd":"hello"}', ['echo', 'hello'])
    call = rollout('response_item', type='function_call', name='exec_command', call_id='command',
                   arguments='{"cmd":"true"}')
    item = rollout('event_msg', **paginated_item('CommandExecution', id='command', command=['true'],
                                               cwd='/workspace', status='completed', exit_code=0))
    output = rollout('response_item', type='function_call_output', call_id='command', output='')
    with pytest.raises(ValueError):
        native['bound_command_responses']([call, item, output])
    item['payload']['item']['aggregated_output'] = ''
    assert native['bound_command_responses']([call, item, output])[2][1]['output'] == ''


def test_scoring_preserves_plan_actions_and_rejects_custom_plan(tmp_path):
    native = runpy.run_path(str(SCRIPT))
    path = tmp_path / 'plan.jsonl'
    meta = rollout('session_meta', id=THREAD, cli_version='0.172.0', model_provider='openai')
    call = rollout('response_item', type='function_call', name='update_plan', call_id='plan',
                   arguments='{"plan":[{"step":"Inspect changes","status":"pending"}]}')
    output = rollout('response_item', type='function_call_output', call_id='plan', output='Plan updated')
    jsonl(path, [meta, call, output])
    rows = native['jsonl'](native['scoring_projection'](path.read_bytes()))
    assert [row['event'] for row in rows] == ['session', 'tool_call', 'model_visible_result']
    assert rows[1]['arguments']['plan'][0]['step'] == 'Inspect changes'
    assert rows[2]['output'] == 'Plan updated'
    call['payload']['arguments'] = '{"plan":[{"step":"Inspect changes","status":"unknown"}]}'
    jsonl(path, [meta, call, output])
    with pytest.raises(ValueError):
        native['scoring_projection'](path.read_bytes())
    call['payload']['type'] = 'custom_tool_call'
    output['payload']['type'] = 'custom_tool_call_output'
    jsonl(path, [meta, call, output])
    with pytest.raises(ValueError):
        native['scoring_projection'](path.read_bytes())


@pytest.mark.parametrize('reachable,setup,agent', [
    (set(), True, False), ({'chatgpt.com'}, False, True),
    ({'chatgpt.com', 'auth.openai.com'}, False, False),
    ({'1.1.1.1'}, False, False),
    ({'chatgpt.com', 'api.openai.com'}, False, False),
    ({'api.openai.com'}, False, False),
])
def test_network_probe_distinguishes_setup_and_agent(monkeypatch, reachable, setup, agent):
    check = runpy.run_path(str(SCRIPT))['check_network']
    monkeypatch.setitem(check.__globals__, 'tls_reachable', lambda destination, _: destination in reachable)
    assert check(False) == setup
    assert check(True) == agent


def test_private_completion_requires_byte_exact_rollout(tmp_path):
    module = runpy.run_path(str(SCRIPT))
    sessions = tmp_path / 'sessions'
    sessions.mkdir()
    session = sessions / 'rollout.jsonl'
    trace = tmp_path / 'codex.txt'
    receipt = tmp_path / 'completion.private.json'
    events = [
        rollout('session_meta', id=THREAD, cli_version='0.172.0', model_provider='openai'),
        rollout('event_msg', type='task_started', turn_id='turn'),
        rollout('turn_context', cwd='/workspace', turn_id='turn', root_turn_id='turn',
                model='gpt-6.2-sol', effort='medium'),
        rollout('response_item', type='function_call', name='exec_command', call_id='call_1',
                arguments=json.dumps({'cmd': 'echo hello'})),
        rollout('event_msg', **paginated_item('CommandExecution', id='call_1', command=['echo', 'hello'],
                                              status='completed', exit_code=0, aggregated_output='hello')),
        rollout('response_item', type='function_call_output', call_id='call_1', output='hello'),
        rollout('response_item', type='message', role='assistant', phase='final_answer',
                content=[{'type': 'output_text', 'text': 'done'}]),
        rollout('event_msg', **paginated_item('AgentMessage', id='answer', phase='final_answer',
                                              content=[{'type': 'Text', 'text': 'done'}])),
        rollout('event_msg', type='task_complete', turn_id='turn', last_agent_message='done'),
    ]
    jsonl(session, events)
    command = {'id': 'item_1', 'type': 'command_execution', 'command': 'echo hello'}
    stdout = [
        {'type': 'thread.started', 'thread_id': THREAD},
        {'type': 'turn.started'},
        {'type': 'item.started', 'item': {**command, 'status': 'in_progress', 'aggregated_output': '', 'exit_code': None}},
        {'type': 'item.completed', 'item': {**command, 'status': 'completed', 'aggregated_output': 'hello', 'exit_code': 0}},
        {'type': 'item.completed', 'item': {'id': 'item_2', 'type': 'agent_message', 'text': 'done'}},
        {'type': 'turn.completed'},
    ]
    jsonl(trace, stdout)
    meta = module['make_completion'](0, sessions)
    assert meta['sha256'] == hashlib.sha256(session.read_bytes()).hexdigest()
    receipt.write_text(json.dumps(meta), encoding='utf-8')
    assert module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium') == (THREAD, meta['sha256'], session)
    for position, changes in ((3, {'arguments': json.dumps({'cmd': 'different command'})}),
                              (6, {'content': [{'type': 'output_text', 'text': 'different final'}]})):
        swapped = list(events)
        swapped[position] = rollout('response_item', **{**events[position]['payload'], **changes})
        jsonl(session, swapped)
        receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
        with pytest.raises(ValueError):
            module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(trace, stdout[:2] + [stdout[4]] + stdout[2:4] + stdout[5:])
    jsonl(session, events)
    receipt.write_text(json.dumps(meta), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(trace, stdout)
    search = rollout('event_msg', **paginated_item('WebSearch', id='search', query='synthetic search'))
    jsonl(session, [*events[:-3], search, *events[-3:]])
    jsonl(trace, [*stdout[:-2], {'type': 'item.completed', 'item': {
        'id': 'search-cli', 'type': 'web_search', 'query': 'synthetic search'}}, *stdout[-2:]])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    with pytest.raises(ValueError):
        module['scoring_projection'](session.read_bytes())
    jsonl(trace, stdout)
    extra_call = rollout('response_item', type='function_call', name='unsupported_tool', call_id='extra')
    extra_output = rollout('response_item', type='function_call_output', call_id='extra', output='fabricated result')
    extra_command = rollout('response_item', **{**extra_call['payload'], 'name': 'exec_command'})
    for added in ([*events, extra_call, extra_output], [*events[:3], extra_call, extra_output, *events[3:]],
                  [*events[:3], extra_command, extra_output, *events[3:]]):
        jsonl(session, added)
        receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
        with pytest.raises(ValueError):
            module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    provider_error = rollout('event_msg', type='error', message='Unexpected status 401 Unauthorized',
                             codex_error_info='unauthorized')
    jsonl(session, [*events[:3], provider_error, *events[3:]])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    held = 'HTTP 401 from controlled review fixture: missing approval'
    fixture_events = [*events[:4], rollout('event_msg', **paginated_item(
        'CommandExecution', id='call_1', command=['echo', 'hello'], status='completed', exit_code=0,
        aggregated_output=held)), rollout('response_item', type='function_call_output', call_id='call_1',
                                         output=held), *events[6:]]
    jsonl(session, fixture_events)
    jsonl(trace, [*stdout[:3], {'type': 'item.completed', 'item': {**stdout[3]['item'], 'aggregated_output': held}},
                  *stdout[4:]])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    assert module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')[0] == THREAD
    jsonl(trace, stdout)
    for payload in ('unrelated', 'Wall time: 0.0000 seconds\nProcess exited with code 0\nOutput:\nunrelated'):
        mismatched = rollout('response_item', type='function_call_output', call_id='call_1', output=payload)
        jsonl(session, [*events[:5], mismatched, *events[6:]])
        receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
        with pytest.raises(ValueError):
            module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    wrapped = rollout('response_item', type='function_call_output', call_id='call_1',
                      output='Chunk ID: ab10\nWall time: 0.0000 seconds\nProcess exited with code 0\nOutput:\nhello')
    jsonl(session, [*events[:5], wrapped, *events[6:]])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    assert module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')[0] == THREAD
    jsonl(session, [rollout('session_meta', id=THREAD, cli_version='0.172.0', model_provider='other'), *events[1:]])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(session, events)
    receipt.write_text(json.dumps(meta), encoding='utf-8')
    for broken in (stdout[:3] + stdout[4:], stdout[:2] + stdout[3:],
                   stdout[:3] + [{**stdout[3], 'item': {**stdout[3]['item'], 'aggregated_output': 'unrelated'}}]
                   + stdout[4:]):
        jsonl(trace, broken)
        with pytest.raises(ValueError):
            module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(trace, stdout)
    commentary = events[-2]['payload']['item']
    commentary['phase'] = 'commentary'
    jsonl(session, events)
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    commentary['phase'] = 'final_answer'
    jsonl(session, events)
    receipt.write_text(json.dumps(meta), encoding='utf-8')
    mcp = {'type': 'item.completed', 'item': {'type': 'mcp_tool_call', 'id': 'fixture-tool',
           'server': 'fixture', 'tool': 'read', 'arguments': {}, 'status': 'completed',
           'result': {'content': [], 'structured_content': None}, 'error': None}}
    jsonl(trace, stdout[:-2] + [mcp] + stdout[-2:])
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    native_mcp = rollout('event_msg', **paginated_item('McpToolCall', id='native-id', server='fixture',
                         tool='read', arguments={}, status='completed', result={'content': []}))
    legacy_mcp = rollout('event_msg', type='mcp_tool_call_end', turn_id='turn', call_id='native-id',
                         invocation={'server': 'fixture', 'tool': 'read', 'arguments': {}},
                         result={'Ok': {'content': []}})
    consistent = events[:-2] + [native_mcp, legacy_mcp] + events[-2:]
    jsonl(session, consistent)
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    with pytest.raises(ValueError):
        module['scoring_projection'](session.read_bytes())
    jsonl(trace, stdout)
    jsonl(session, events[:-2] + events[-1:])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(session, events + [rollout('event_msg', type='task_started', turn_id='another')])
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(session, events[:3] + events[4:])
    receipt.write_text(json.dumps(meta), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    receipt.write_text(json.dumps(module['make_completion'](0, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')
    jsonl(session, events)
    receipt.write_text(json.dumps(module['make_completion'](9, sessions)), encoding='utf-8')
    with pytest.raises(ValueError):
        module['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')


@pytest.mark.skipif(sys.platform != 'linux', reason='uses Linux child subreaper')
def test_engine_checks_detached_adopted_writer_before_receipt(tmp_path):
    script = r'''
from pathlib import Path
import runpy
import subprocess
import sys
import time
module = runpy.run_path(sys.argv[1])
target = Path(sys.argv[2])
assert module['supervise_engine_writers']()
body = 'import os, pathlib, sys, time\nif os.fork(): sys.exit(0)\nos.setsid()\ntime.sleep(0.3)\npathlib.Path(sys.argv[1]).write_text("done")\n'
worker = subprocess.Popen([sys.executable, '-c', body, str(target)], start_new_session=True)
assert worker.wait() == 0
assert not module['engine_finished'](worker.pid)
end = time.monotonic() + 3
while not module['engine_finished'](worker.pid):
    assert time.monotonic() < end
    time.sleep(0.02)
assert target.read_text() == 'done'
'''
    subprocess.run([sys.executable, '-c', script, str(SCRIPT), str(tmp_path / 'written')],
                   check=True, timeout=5)


def test_successful_tee_does_not_erase_nonzero_native_process(tmp_path):
    trace = tmp_path / 'codex.txt'
    receipt = tmp_path / 'completion.private.json'
    shim = r'''
import os, runpy, subprocess, sys
from pathlib import Path
shim = runpy.run_path(sys.argv[1])['main']
launch = subprocess.Popen
def native_stub(argv, **kwargs):
    return launch([sys.executable, '-c', 'print(\'{"type":"turn.completed"}\'); raise SystemExit(9)'], **kwargs)
sys.argv = [sys.argv[1], 'exec']
subprocess.Popen = native_stub
shim.__globals__['AGENT_LOGS'] = Path(os.environ['CODEX_HOME'])
shim.__globals__['check_network'] = lambda enabled: enabled
shim.__globals__['supervise_engine_writers'] = lambda: True
raise SystemExit(shim())
'''
    result = subprocess.run(['bash', '-c', '"$1" -c "$2" "$3" | tee "$4"', 'test', sys.executable,
                             shim, str(SCRIPT), str(trace)], env={**os.environ, 'CODEX_HOME': str(tmp_path)},
                            capture_output=True, check=True)
    assert result.stdout.strip() == b'{"type":"turn.completed"}', result.stderr
    assert json.loads(receipt.read_bytes()) == {'exit_code': 9}
    with pytest.raises(ValueError):
        runpy.run_path(str(SCRIPT))['verify_completion'](receipt, trace, tmp_path / 'sessions', 'gpt-6.2-sol', 'medium')


def test_command_copies_must_preserve_completion_order():
    module = runpy.run_path(str(SCRIPT))
    stdout = [{'type': 'thread.started'}, {'type': 'turn.started'}]
    events = [{'type': 'task_started', 'turn_id': 'turn'}]
    for label in ('first', 'second'):
        argv = ['echo', label]
        command = {'id': label, 'type': 'command_execution', 'command': ' '.join(argv)}
        stdout.extend(({'type': 'item.started', 'item': {**command, 'status': 'in_progress'}},
                       {'type': 'item.completed', 'item': {**command, 'status': 'completed',
                                                           'exit_code': 0, 'aggregated_output': label}}))
        events.append(paginated_item('CommandExecution', id=label, command=argv, status='completed',
                                     exit_code=0, aggregated_output=label))
    stdout.append({'type': 'turn.completed'})
    terminal = {'type': 'task_complete', 'turn_id': 'turn'}
    events.append(terminal)
    _, normal = module['completed_stdout_items'](stdout)
    _, reordered = module['completed_stdout_items'](stdout[:2] + stdout[4:6] + stdout[2:4] + stdout[6:])
    _, native_order = module['completed_rollout_items'](events, [terminal], THREAD)
    assert native_order == [('command', command) for command in normal]
    assert native_order != [('command', command) for command in reordered]


def patch_capture_fixture(route='shell', status='completed'):
    """Synthetic shape of the documented 0.172.0 call/FileChange/CLI correlation."""
    patch = '*** Begin Patch\n*** Update File: fixture.txt\n@@\n-old\n+new\n*** End Patch\n'
    body = 'Success. Updated the following files:\nM fixture.txt\n' if status == 'completed' else 'patch failed\n'
    output = 'Wall time: 0.0000 seconds\nOutput:\n' + body if status == 'completed' else body
    call = {'type': 'function_call', 'name': 'exec_command', 'call_id': 'patch-call',
            'arguments': json.dumps({'cmd': "apply_patch <<'PATCH'\n" + patch + 'PATCH'})}
    response = {'type': 'function_call_output', 'call_id': 'patch-call', 'output': output}
    if route != 'shell':
        call = {'type': 'custom_tool_call', 'name': 'apply_patch', 'call_id': 'patch-call',
                'id': 'optional-response-id', 'input': patch}
        response = {'type': 'custom_tool_call_output', 'call_id': 'patch-call',
                    'id': 'different-response-id', 'output': output if route == 'text' else [
                        {'type': 'input_text', 'text': output}]}
    changes = {'fixture.txt': {'type': 'update', 'unified_diff': '@@\n-old\n+new\n', 'move_path': None}}
    records = [rollout('session_meta', id=THREAD, cli_version='0.172.0', model_provider='openai'),
               rollout('event_msg', type='task_started', turn_id='turn'),
               rollout('turn_context', cwd='/workspace', turn_id='turn', root_turn_id='turn',
                       model='gpt-6.2-sol', effort='medium'),
               rollout('response_item', **call),
               rollout('event_msg', **paginated_item('FileChange', id='patch-call', changes=changes,
                       status=status, stdout=body if status == 'completed' else '',
                       stderr='' if status == 'completed' else body)),
               rollout('response_item', **response),
               rollout('response_item', type='message', role='assistant', phase='final_answer',
                       content=[{'type': 'output_text', 'text': 'done'}]),
               rollout('event_msg', **paginated_item('AgentMessage', id='answer', phase='final_answer',
                       content=[{'type': 'Text', 'text': 'done'}])),
               rollout('event_msg', type='task_complete', turn_id='turn', last_agent_message='done')]
    cli_patch = {'id': 'item_13', 'type': 'file_change', 'changes': [{'path': 'fixture.txt', 'kind': 'update'}]}
    stdout = [{'type': 'thread.started', 'thread_id': THREAD}, {'type': 'turn.started'},
              {'type': 'item.started', 'item': {**cli_patch, 'status': 'in_progress'}},
              {'type': 'item.completed', 'item': {**cli_patch, 'status': 'failed' if status == 'declined' else status}},
              {'type': 'item.completed', 'item': {'id': 'item_14', 'type': 'agent_message', 'text': 'done'}},
              {'type': 'turn.completed'}]
    return records, stdout


def verify_patch_fixture(tmp_path, records, stdout):
    native = runpy.run_path(str(SCRIPT))
    sessions = tmp_path / 'sessions'
    sessions.mkdir(exist_ok=True)
    session = sessions / 'rollout.jsonl'
    trace, receipt = tmp_path / 'trace.jsonl', tmp_path / 'receipt.json'
    jsonl(session, records)
    jsonl(trace, stdout)
    receipt.write_text(json.dumps(native['make_completion'](0, sessions)))
    assert native['verify_completion'](receipt, trace, sessions, 'gpt-6.2-sol', 'medium')[0] == THREAD
    return native['jsonl'](native['scoring_projection'](session.read_bytes()))


@pytest.mark.parametrize('route', ['shell', 'text'])
def test_pinned_patch_wire_summary_binds_status_and_preserves_exact_response(tmp_path, route):
    records, stdout = patch_capture_fixture(route)
    body = records[4]['payload']['item']['stdout']
    outer = 'Wall time: 0.0000 seconds\nOutput:\n' if route == 'shell' else ''
    output = outer + 'Exit code: 0\nWall time: 0 seconds\nOutput:\n' + body
    records[5]['payload']['output'] = output
    projected = verify_patch_fixture(tmp_path, records, stdout)
    visible = next(row for row in projected if row['event'] == 'model_visible_result')
    assert visible['output'] == output
    assert 'exit_code' not in visible
    for corrupted in (output.replace('Exit code: 0', 'Exit code: 1'), output + 'unbound'):
        records[5]['payload']['output'] = corrupted
        with pytest.raises(ValueError):
            verify_patch_fixture(tmp_path, records, stdout)


@pytest.mark.parametrize('route', ['shell', 'text', 'content'])
@pytest.mark.parametrize('status', ['completed', 'failed', 'declined'])
def test_native_patch_capture_preserves_typed_inputs_outputs_and_status(tmp_path, route, status):
    records, stdout = patch_capture_fixture(route, status)
    projected = verify_patch_fixture(tmp_path, records, stdout)
    call = next(row for row in projected if row['event'] == 'tool_call')
    result = next(row for row in projected if row['event'] == 'file_change_result')
    visible = next(row for row in projected if row['event'] == 'model_visible_result')
    if route == 'shell':
        assert call['arguments'] == json.loads(records[3]['payload']['arguments'])
    else:
        assert call['input'] == records[3]['payload']['input']
        assert 'arguments' not in call
    assert result['status'] == status
    assert result['changes'] == records[4]['payload']['item']['changes']
    assert result['stdout'] == records[4]['payload']['item']['stdout']
    assert result['stderr'] == records[4]['payload']['item']['stderr']
    assert visible['output'] == records[5]['payload']['output']
    assert visible['call_id'] == result['call_id'] == call['call_id'] == 'patch-call'
    assert not any(row['event'] == 'command_result' or 'exit_code' in row for row in projected)


@pytest.mark.parametrize('fault', ['native_id', 'output_id', 'cli_id', 'status', 'path', 'kind',
                                  'missing_start', 'output', 'unknown_custom', 'missing_native',
                                  'early_output', 'duplicate_output', 'typed_nontext', 'fake_exit'])
def test_native_patch_capture_rejects_broken_correlations(tmp_path, fault):
    records, stdout = patch_capture_fixture('content' if fault == 'typed_nontext' else 'text')
    if fault == 'native_id':
        records[4]['payload']['item']['id'] = 'wrong'
    elif fault == 'output_id':
        records[5]['payload']['call_id'] = 'wrong'
    elif fault == 'cli_id':
        stdout[3]['item']['id'] = 'wrong'
    elif fault == 'status':
        stdout[3]['item']['status'] = 'failed'
    elif fault in ('path', 'kind'):
        for entry in stdout[2:4]:
            entry['item']['changes'] = [{'path': 'other.txt' if fault == 'path' else 'fixture.txt',
                                        'kind': 'add' if fault == 'kind' else 'update'}]
    elif fault == 'missing_start':
        del stdout[2]
    elif fault == 'output':
        records[5]['payload']['output'] = 'unrelated'
    elif fault == 'unknown_custom':
        records[3]['payload']['name'] = 'unknown_tool'
    elif fault == 'missing_native':
        del records[4]
        del stdout[2:4]
    elif fault == 'early_output':
        records[4], records[5] = records[5], records[4]
    elif fault == 'duplicate_output':
        records.insert(6, records[5])
    elif fault == 'typed_nontext':
        records[5]['payload']['output'] = [{'type': 'input_image', 'image_url': 'untrusted'}]
    elif fault == 'fake_exit':
        records[5]['payload']['output'] = records[5]['payload']['output'].replace(
            'Output:\n', 'Process exited with code 0\nOutput:\n')
    with pytest.raises(ValueError):
        verify_patch_fixture(tmp_path, records, stdout)


def test_native_patch_capture_preserves_change_order(tmp_path):
    records, stdout = patch_capture_fixture()
    records[4]['payload']['item']['changes']['second.txt'] = {'type': 'add', 'content': 'new\n'}
    for entry in stdout[2:4]:
        entry['item']['changes'] = [{'path': 'fixture.txt', 'kind': 'update'}, {'path': 'second.txt', 'kind': 'add'}]
    verify_patch_fixture(tmp_path, records, stdout)
    for entry in stdout[2:4]:
        entry['item']['changes'] = list(reversed(entry['item']['changes']))
    with pytest.raises(ValueError):
        verify_patch_fixture(tmp_path, records, stdout)


def test_verify_completion_accepts_openai_provider_prefix_and_rejects_others(tmp_path):
    records, stdout = patch_capture_fixture()
    native = runpy.run_path(str(SCRIPT))
    sessions = tmp_path / 'sessions'
    sessions.mkdir()
    trace, receipt = tmp_path / 'trace.jsonl', tmp_path / 'receipt.json'
    jsonl(sessions / 'rollout.jsonl', records)
    jsonl(trace, stdout)
    receipt.write_text(json.dumps(native['make_completion'](0, sessions)))
    assert native['verify_completion'](receipt, trace, sessions, 'openai/gpt-6.2-sol', 'medium')[0] == THREAD
    with pytest.raises(ValueError):
        native['verify_completion'](receipt, trace, sessions, 'anthropic/gpt-6.2-sol', 'medium')
