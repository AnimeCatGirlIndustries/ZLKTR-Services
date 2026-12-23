# SPDX-License-Identifier: MIT
"""One loader copy from a nand-boot package, from recovery; capture, plan, write/readback, arm.

Only the boot MTD is written, and of it only the package's copy and the FCB blocks, one erase block per
step in the package's order (image/bootloader.py checks that order). Each step's block must hold what the
step says before it is written and is read back raw after. Before the step that takes copy 1 out of the
ROM's sight, the other copy must read through ECC; before the first FCB changes, what is written of this
copy must read through ECC as the package says. An interrupted write resumes from the same package when
the partition is at one of its steps, with at most the next step's block partial. A fresh write needs the
environment as snapshotted; a resumed one only needs it unchanged while it runs. The environment and both
kernel slots are read before and after and must not change. Install and restore are the same operation on
different packages.

Copy 1 may also be written from a running release, the one write a unit needs when its installed loader
cannot reach recovery: the same steps and checks, with the release's own conditions in place of recovery's
(nand_io.release_runtime: the deck held stopped by the supervisor, nothing mounted from a device but UBI
volumes, no share), the bounded writer staged in RAM from the file the caller names, which must be the
package's qualified one, and no named restart: the release has none, so copy 2 is refused there.
"""
from pathlib import Path

from zlktr_services import catalog, unit
from zlktr_services.delivery import device, nand_io, remote
from zlktr_services.delivery.nand_io import CAPTURED, ecc, ecc_counts, ecc_digest, geometry, raw, writer_done
from zlktr_services.image import bootloader as image
from zlktr_services.image import loader
from zlktr_services.util import journal, render
from zlktr_services.util.errors import Refused, require
from zlktr_services.util.hashing import sha256
from zlktr_services.util.render import shell
from zlktr_services.util.store import relative, run_directory

STAGE = '/tmp/xs-loader'


def reads(offset, size, expected=None):
    """Whether `size` bytes of the boot partition at `offset` read through ECC with no uncorrectable page on
    the way, and as `expected` when given. A raw comparison alone would pass a copy whose BCH parity is
    wrong: the ROM, U-Boot and Linux all read a loader through ECC."""
    failures = ecc_counts('boot')[0]
    data = ecc('boot', size, offset)
    return len(data) == size and ecc_counts('boot')[0] == failures and (expected is None or data == expected)


def capture(out):
    out = Path(out)
    require(not out.exists(), 'capture directory already exists')
    g, info = nand_io.running(CAPTURED)
    reads = {}
    for name in CAPTURED:
        first = raw(g, name, g.sizes[name])
        require(first == raw(g, name, g.sizes[name]), f'repeated reads of {name} differ')
        reads[name] = first
    out.mkdir(parents=True)
    for name, data in reads.items():
        (out / f'{name}.raw').write_bytes(data)
    record = dict(geometry=info, layout='mainline GPMI raw data then OOB per page', repeated_reads_equal=True,
                  **{f'{name}_sha256': sha256(data) for name, data in reads.items()})
    render.write(out / 'capture.json', record)
    return record


def position(g, current, files, steps):
    """(steps done, whether the next step's block is partial): where the partition is in the package's steps.
    It must equal the image after some number of steps, or differ from one only in the next step's block."""
    require(len(current) == g.raw(g.sizes['boot']), 'boot raw length differs')
    images = image.states(g, files, steps)
    for done in range(len(steps), -1, -1):
        if current == images[done]:
            return done, False
    for done, step in enumerate(steps):
        at = g.raw(step['offset'])
        if current[:at] == images[done][:at] and current[at + g.raw_block:] == images[done][at + g.raw_block:]:
            return done, True
    raise Refused('the boot partition is at none of the package\'s steps: bytes differ outside the next step\'s block')


def protected(g):
    """{name: sha256} of what a loader write must not change: the environment and both kernel slots, read
    through ECC (a factory copy's marginal cells can change raw bits between reads)."""
    return {name: ecc_digest(name, g.sizes[name]) for name in CAPTURED if name != 'boot'}


def qualified_writer(manifest, writer):
    """The bounded writer's bytes from the file `writer` on this host, refused unless they are the package's."""
    require(writer is not None, 'a release has no block writer of its own: name the recovery build\'s with --writer')
    data = Path(writer).read_bytes()
    require(sha256(data) == manifest['tools_sha256']['writer'], 'the writer named differs from qualified input')
    return data


def plan(path, operation=None, writer=None):
    """Read-only admission on the controller: where the partition is in the package's steps, what is left.
    `writer`: the bounded writer's file on this host, for a write from a release."""
    files, manifest, g = image.read(path, operation)
    copy, steps = manifest['copy'], manifest['steps']
    fetched = loader.of(manifest['contract'])['boot']['file']
    require(fetched == catalog.BOOT, f'this loader fetches {fetched}; xs serves {catalog.BOOT}')
    info, admission = nand_io.preflight(manifest['target'], 'a loader', g, release=True)
    device.placed(manifest['partition'])
    short = remote.scratch(2048)
    require(not short, short)
    if admission == 'release':
        require(copy == 1, 'a release cannot name a restart of the second copy: only copy 1 is written from it')
        qualified_writer(manifest, writer)
        require('noexec' not in unit.text("awk '$2 == \"/tmp\" {print $4}' /proc/mounts").split(','), '/tmp on the controller is noexec: the writer cannot run from it')
    else:
        for name, command in (('writer', 'mtd-block-write'), ('reboot', 'recovery-reboot')):
            require(unit.text(shell('sha256sum', f'/sbin/{command}')).split()[0] == manifest['tools_sha256'][name], f'{command} differs from qualified input')
        require('secondary' in unit.text('cat /sys/class/reboot-mode/syscon-reboot-mode/reboot_modes').split(), 'secondary reboot mode unavailable')
    current, env = raw(g, 'boot', g.sizes['boot']), raw(g, 'env', g.sizes['env'])
    done, partial = position(g, current, files, steps)
    remaining = steps[done:]
    if remaining and done == 0 and not partial:
        require(env == files['env'], 'environment differs from the bound snapshot')
    if not remaining:
        require(reads(*g.copies[copy - 1], files['ecc']),
                f'loader copy {copy} matches raw but does not read back through ECC as the package says: its parity is wrong')
    return dict(ready=True, admission=admission, copy=copy, operation=manifest['operation'], installed=not remaining, resumed=bool(remaining) and (done > 0 or partial),
                done=done, partial=partial, steps=remaining, geometry=info, before_sha256=sha256(current), after_sha256=sha256(files['after']),
                protected=protected(g), boot_before=unit.text('cat /proc/sys/kernel/random/boot_id'), selector_changed=False)


def write(path, operation, say=print, writer=None):
    """Write a nand-boot package's remaining steps. Returns the result, as saved in the store."""
    files, manifest, g = image.read(path, operation)
    copy, steps = manifest['copy'], manifest['steps']
    start, copy_size = g.copies[copy - 1]
    review = plan(path, operation, writer)
    if review['installed']:
        say(f'Loader copy {copy} and all FCB copies already match; nothing written.')
        return review
    saved = run_directory('bootloader')
    current, env_start = raw(g, 'boot', g.sizes['boot']), raw(g, 'env', g.sizes['env'])
    require(sha256(current) == review['before_sha256'], 'NAND changed after preflight')
    (saved / 'boot-before.raw').write_bytes(current)
    (saved / 'env-before.raw').write_bytes(env_start)
    render.write(saved / 'manifest.json', manifest)
    # Stage and check every block before the first erase. No network dependency
    # is introduced between an erase and its program operation. An offset can
    # repeat (copy 1's FCBs: redirected, then returned), so a staged block is named by its step.
    first = review['done']
    staged = remote.stage(STAGE, {f'step-{number}.raw': image.content(g, step, files) for number, step in enumerate(steps[first:], first)})
    admission, tool = review['admission'], nand_io.WRITER_PATH
    if admission == 'release':
        directory, name = nand_io.STAGED_WRITER.rsplit('/', 1)
        tool = remote.stage(directory, {name: qualified_writer(manifest, writer)}, executable=(name,))[name]
        require(unit.text(shell(tool, '--version')) == f'{nand_io.WRITER} v1', 'the staged writer does not run on this release')
    journal.record(f'loader {operation}', copy=copy, before=review['before_sha256'], after=review['after_sha256'], saved=relative(saved))
    images = image.states(g, files, steps)
    completed, copy_checked, other_checked, failure, result = [], False, False, None, {}
    try:
        for number, step in enumerate(steps[first:], first):
            offset, kind = step['offset'], step['kind']
            geometry(g)
            current, env = raw(g, 'boot', g.sizes['boot']), raw(g, 'env', g.sizes['env'])
            require(env == env_start, 'environment changed during the write')
            done, partial = position(g, current, files, steps)
            require(done == number and (not partial or (number == first and review['partial'])), f'the boot partition is not at step {number}')
            require(partial or sha256(g.block(current, offset)) == step['before_sha256'], f'the block at {offset:#x} is not what step {number} starts from')
            require(unit.text('cat /proc/sys/kernel/random/boot_id') == review['boot_before'], 'controller restarted during the write')
            changed = nand_io.runtime(admission)
            require(not changed, 'stopped before step ' + str(number) + ', the controller is no longer as the write needs it: ' + '; '.join(changed))
            if kind == 'fcb-redirect' and not other_checked:
                # From the first redirect until the FCBs return, the ROM starts the other copy: it has to read now.
                other = manifest['other_copy']
                require(reads(g.copies[other['copy'] - 1][0], other['pages'] * g.page),
                        f"loader copy {other['copy']} does not read through ECC; copy {copy} is left as it is")
                other_checked = True
            if kind == 'fcb' and not copy_checked:
                # What the FCBs are about to describe: this copy, all of it.
                span = slice(g.raw(start), g.raw(start + copy_size))
                require(current[span] == files['after'][span], f'loader copy {copy} must be complete before the FCBs change')
                require(reads(start, copy_size, files['ecc']), f'loader copy {copy} does not read back through ECC as the package says; no FCB is changed')
                copy_checked = True
            nand_io.write_block(g, 'boot', offset, staged[f'step-{number}.raw'], step['after_sha256'], tool)
            completed.append(number)
            say(f'Verified step {number}: {kind} at {offset:#08x}.')
        require(reads(start, copy_size, files['ecc']), f'loader copy {copy} does not read back through ECC as the package says')
    except BaseException as error:
        failure = error
        raise
    finally:
        # Read back what is there, but never let a failure of this read hide the one that stopped the write.
        try:
            writer_done()
            after, env = raw(g, 'boot', g.sizes['boot']), raw(g, 'env', g.sizes['env'])
            (saved / 'boot-after.raw').write_bytes(after)
            result |= dict(completed=completed, after_sha256=sha256(after), env_unchanged=env == env_start, complete=after == images[-1],
                           protected_unchanged=protected(g) == review['protected'])
        except Exception as late:
            if failure is None:
                raise
            result |= dict(completed=completed, readback_error=str(late))
        if failure is not None:
            result['error'] = str(failure)
        render.write(saved / 'result.json', result)
    require(result['complete'] and result['protected_unchanged'], 'final NAND bytes differ: the boot partition, or a region that must not change')
    say(f'Loader copy {copy} and FCBs verified; the other copy, the remaining boot bytes, the environment and both kernel slots are byte-identical.')
    journal.record(f'loader {operation} written', copy=copy, after=result['after_sha256'], saved=relative(saved))
    return dict(installed=True, copy=copy, saved=relative(saved), selector_changed=False, **result)


def arm(path, *, mode='secondary'):
    """Stage a named restart in RAM. Linux applies its selector inside RESTART2."""
    require(nand_io.image() != 'release', 'a named restart is recovery\'s: a release restarts the ordinary way')
    review = plan(path)
    require(mode in ('normal', 'secondary'), 'unknown restart mode')
    require(review['installed'], 'the package\'s loader copy must be written and fully verified before arming')
    require(unit.text('test -x /sbin/recovery-reboot && echo available') == 'available', 'named restart tool absent')
    script = ('#!/bin/sh\nset -eu\n' + shell('exec', '/sbin/recovery-reboot', mode) + '\n').encode()
    remote.stage(STAGE, {'restart': script}, executable=('restart',))
    return dict(armed=True, mode=mode, script=f'{STAGE}/restart', selector_changed=False,
                selection='applied by the named warm restart, not by arming', after_sha256=review['after_sha256'])


def restart(path, *, mode='secondary'):
    """Revalidate the installed package, then execute the armed named warm restart."""
    result = arm(path, mode=mode)
    unit.run(shell('nohup', 'sh', '-c', f'sleep 1; {STAGE}/restart') + f' >{shell(STAGE + "/restart.log")} 2>&1 &')
    return result | dict(restart_requested=True, selector_changed=mode == 'secondary')
