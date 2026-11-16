import hashlib
import importlib.util
from pathlib import Path

import pytest

# tools/relay-tftp is not a package name Python can import; load the script by path
SCRIPT = Path(__file__).resolve().parents[3] / 'tools' / 'relay-tftp' / 'deploy.py'
spec = importlib.util.spec_from_file_location('relay_deploy', SCRIPT)
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)

SERVICE = {'dnsmasq.conf': 'c1', 'xdj-tftp.init': 'i1'}
ON_RELAY = {'/etc/xdj-tftp.conf': 'c1', '/etc/init.d/xdj-tftp': 'i1'}


def prepared(**served):
    return {'served': served, 'service': SERVICE}


def test_new_files_are_added_and_identical_ones_left():
    add, same, refuse = deploy.compare(prepared(**{'xdj/a': '1', 'xdj/b': '2'}), ON_RELAY | {'xdj/a': '1', 'xdj/old': '9'})
    assert (add, same, refuse) == (['xdj/b'], ['xdj/a'], [])


def test_a_published_name_with_other_contents_is_refused():
    _, _, refuse = deploy.compare(prepared(**{'xdj/a': '1'}), ON_RELAY | {'xdj/a': 'other'})
    assert refuse == ['xdj/a is on the relay with different contents']


def test_a_different_or_missing_service_file_is_refused():
    _, _, refuse = deploy.compare(prepared(), {'/etc/xdj-tftp.conf': 'changed'})
    assert len(refuse) == 2 and 'separate, reviewed step' in refuse[0] and 'not installed' in refuse[1]


def test_a_prepared_directory_is_checked_against_its_sums(tmp_path):
    (tmp_path / 'root' / 'xdj').mkdir(parents=True)
    for name in deploy.SERVICE_FILES:
        (tmp_path / name).write_bytes(b'service')
    (tmp_path / 'root' / 'xdj' / 'manifest-1.json').write_bytes(b'{}')
    good = hashlib.sha256(b'{}').hexdigest()
    (tmp_path / 'SHA256SUMS').write_text(f'{good}  xdj/manifest-1.json\n')
    assert deploy.load(tmp_path)['served'] == {'xdj/manifest-1.json': good}
    (tmp_path / 'root' / 'xdj' / 'manifest-1.json').write_bytes(b'{ }')
    with pytest.raises(SystemExit):
        deploy.load(tmp_path)


def test_select_script_links_and_records_by_rename():
    script = deploy.select_script('xdj/slot-abc.img', {'file': 'xdj/slot-abc.img', 'sha256': 'abc'})
    lines = script.splitlines()
    assert 'ln -f xdj/slot-abc.img xdj/boot.img.new' in lines and 'mv -f xdj/boot.img.new xdj/boot.img' in lines
    assert 'mv -f xdj/boot.json.new xdj/boot.json' in lines
    assert lines.index('test -f xdj/slot-abc.img') < lines.index('ln -f xdj/slot-abc.img xdj/boot.img.new')
    assert not any(line.startswith('rm ') for line in lines)


def test_select_needs_a_publish_record_that_passed(tmp_path):
    import json
    record = tmp_path / 'deploy.json'
    assert deploy.unpublished(None, 'manifest-a.json')
    assert deploy.unpublished(record, 'manifest-a.json')                      # no such file
    record.write_text(json.dumps({'manifest': 'manifest-a.json', 'passed': False}))
    assert 'did not pass' in deploy.unpublished(record, 'manifest-a.json')    # the 2026-11-15 case: a timed-out transfer
    record.write_text(json.dumps({'manifest': 'manifest-b.json', 'passed': True}))
    assert deploy.unpublished(record, 'manifest-a.json')
    record.write_text(json.dumps({'manifest': 'manifest-a.json', 'passed': True}))
    assert deploy.unpublished(record, 'manifest-a.json') is None


def test_a_publication_is_not_staged_beside_another_or_into_too_little_memory():
    mib = 1024 * 1024
    assert deploy.stage_refusal(200 * 1024, [], 33 * mib) is None
    assert 'already' in deploy.stage_refusal(400 * 1024, ['/tmp/xdj-tftp-stage-20261116-123946'], 33 * mib)
    # the relay on 2026-11-16 after its first stage: about 100 MB available, a second 33 MB stage refused
    assert 'available' in deploy.stage_refusal(100 * 1024, [], 33 * mib)
    assert deploy.stage_refusal((33 + 96) * 1024, [], 33 * mib) is None
