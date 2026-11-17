# SPDX-License-Identifier: GPL-3.0-only
"""tools/bench/stock_capture.py: the parts that need no unit."""
import subprocess

from tools.bench import stock_capture

SPI = ('  subucom_rdy4.0-468   [000]   190.847357: xz_bus: kind=0 seq=710656 bus=4 endpoint=0 phase={phase} flags=20 '
       'speed=2500000 len=96 captured=96 result=96 data=00 01')
LINES = ['# label: idle', '# image: 31b75832a321  kernel: 3.0.101  uptime: 99.32', '# cpu0: entries: 12 overrun: 0',
         '# bytes: as the driver handed them to the SPI core',
         '              sh-3068  [000]   190.848087: 0: idle begin: nothing touched',
         SPI.format(phase=0), SPI.format(phase=1), SPI.format(phase=1),
         '   MixerCom-2711  [000]   190.947587: xz_bus: kind=2 seq=0 bus=4 endpoint=0 phase=0 flags=1 speed=0 len=96 captured=96 result=0 data=00',
         '     UiThread-2700  [001]   201.250001: xz_gpio: gpio=112 value=1']


def test_counts_separate_the_header_from_the_events_and_count_by_bus():
    found = stock_capture.counts(LINES)
    assert found['events'] == 6
    assert found['by_bus'] == {'kind0 bus4 endpoint0 phase0': 1, 'kind0 bus4 endpoint0 phase1': 2, 'kind2 bus4 endpoint0 phase0': 1}
    assert found['header'] == LINES[1:3]          # the image and the buffer counts; not the label or the byte order


def test_span_is_the_first_and_last_event_clock():
    events = [line for line in LINES if not line.startswith('#')]
    assert stock_capture.span(events) == [190.848087, 201.250001]
    assert stock_capture.span([]) == []


def test_no_address_of_the_unit_leaves_in_a_capture():
    text = 'console=ttymxc0 fec_mac=02:00:5E:10:00:01 xzii.utility.address=192.0.2.2/24 xzii.utility.mac=02:00:5e:10:00:01 ip=none'
    assert stock_capture.redact(text) == ('console=ttymxc0 fec_mac=<redacted> xzii.utility.address=<redacted> '
                                          'xzii.utility.mac=<redacted> ip=none')
    assert stock_capture.redact('Mac: 02:00:5e:10:00:01 was there') == 'Mac: <mac> was there'


def test_the_unit_side_scripts_are_valid_shell():
    for script in (stock_capture.DUMP, stock_capture.BEGIN, stock_capture.STATUS, stock_capture.STREAM_ON, stock_capture.STREAM_OFF):
        assert subprocess.run(['sh', '-n'], input=script.encode()).returncode == 0


def test_a_stream_records_only_the_power_link_and_restores_what_it_changed():
    assert "'bus == 3 && endpoint == 0'" in stock_capture.STREAM_ON
    assert 'echo 0 > $t/events/xz_observe/xz_config/enable' in stock_capture.STREAM_ON
    # afterwards the filter is gone and the event it switched off is back, for the captures that follow
    assert 'echo 0 > $t/events/xz_observe/xz_bus/filter' in stock_capture.STREAM_OFF
    assert 'echo 1 > $t/events/xz_observe/xz_config/enable' in stock_capture.STREAM_OFF


def test_captures_are_written_to_the_ram_disk_not_the_512_kb_var():
    for script in (stock_capture.DUMP,):
        assert '/dev/shm/capture' in script and '/var/' not in script
