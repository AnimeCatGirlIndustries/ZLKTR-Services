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
    # nothing published is ever removed: the one removal is of the selection's own temporary name
    assert [line for line in lines if line.startswith('rm ')] == ['rm -f xdj/boot.img.new']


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


def tftp_server(answer):
    """A one-request TFTP server on localhost: answer(request) gives the packet to send back. Returns (port, what it saw)."""
    import socket
    import threading
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.bind(('127.0.0.1', 0))
    link.settimeout(5)
    seen = []

    def serve():
        request, client = link.recvfrom(600)
        seen.append(request)
        link.sendto(answer(request), client)
        try:
            seen.append(link.recvfrom(600)[0])   # the client's refusal of the rest
        except OSError:
            pass
        link.close()

    threading.Thread(target=serve, daemon=True).start()
    return link.getsockname()[1], seen


def test_the_first_block_is_read_and_the_rest_refused():
    start = bytes(range(256)) * 2
    port, seen = tftp_server(lambda request: b'\0\3\0\1' + start)
    assert deploy.tftp_first_block('127.0.0.1', 'xdj/boot.img', port=port, seconds=5) == start
    import time
    for _ in range(50):
        if len(seen) == 2:
            break
        time.sleep(0.02)
    assert seen[0] == b'\0\1xdj/boot.img\0octet\0'
    assert seen[1][:2] == b'\0\5'          # an error packet: the server sends no more of a 35 MB file


def test_a_refused_name_and_a_silent_service_are_failures():
    port, _ = tftp_server(lambda request: b'\0\5\0\1File not found\0')
    with pytest.raises(RuntimeError, match='File not found'):
        deploy.tftp_first_block('127.0.0.1', 'xdj/none.img', port=port, seconds=5)
    import socket
    quiet = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    quiet.bind(('127.0.0.1', 0))
    with pytest.raises(RuntimeError, match='did not answer'):
        deploy.tftp_first_block('127.0.0.1', 'xdj/boot.img', port=quiet.getsockname()[1], seconds=0.3)
    quiet.close()


def test_every_served_name_must_answer_with_its_own_first_block():
    blocks = {'xdj/a.img': b'aaaa', 'xdj/b.img': b'bbbb', 'xdj/c.img': b'cccc'}

    def read(host, name):
        if name == 'xdj/c.img':
            raise RuntimeError('the TFTP service did not answer for xdj/c.img')
        return b'aaaa'                         # the service hands out a.img's bytes for every name
    assert deploy.first_blocks_wrong('relay', blocks, read) == ['xdj/b.img: another first block',
                                                               'the TFTP service did not answer for xdj/c.img']
    assert deploy.first_blocks_wrong('relay', {'xdj/a.img': b'aaaa'}, read) == []


def test_the_selection_is_flushed_before_the_tool_reports_it():
    script = deploy.select_script('xdj/slot-abc.img', {'file': 'xdj/slot-abc.img', 'sha256': 'abc'})
    assert script.rstrip().endswith('sync')


def test_selecting_the_selected_image_leaves_no_extra_name():
    script = deploy.select_script('xdj/slot-abc.img', {'file': 'xdj/slot-abc.img', 'sha256': 'abc'})
    lines = script.splitlines()
    moved = lines.index('mv -f xdj/boot.img.new xdj/boot.img')
    assert 'rm -f xdj/boot.img.new' in lines[moved + 1:moved + 5]
