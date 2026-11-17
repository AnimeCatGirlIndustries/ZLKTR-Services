#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Apply bounded observation hooks to a disposable copy of the vendor tree.

Kind 0: actual SPI submission/completion, including the ready-line fast path.
Kind 1: I2C adapter attempts (endpoint=address, flags=I2C flags, speed=message index).
Kind 2: accepted subucom TX descriptors (seq=multi, phase=part, flags=part count).
Phase 0 is submission; phase 1 is completion for kinds 0 and 1. Sequence counters
are independent for SPI and I2C. Neither timestamp is an electrical edge time.
"""
from pathlib import Path
import difflib
import shutil
import sys

tree, out = map(Path, sys.argv[1:])
recipe = Path(__file__).parent
patches = []


def edit(name, replacements):
    path = tree / name
    before = path.read_bytes().decode('latin1')
    after = before
    for old, new in replacements:
        if after.count(old) != 1:
            raise SystemExit(f'{name}: expected one occurrence of {old!r}')
        after = after.replace(old, new)
    path.write_bytes(after.encode('latin1'))
    patches.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                       fromfile='a/' + name, tofile='b/' + name))


include = '#include <trace/events/xz_observe.h>\n'
shutil.copyfile(recipe / 'xz_observe.h', tree / 'include/trace/events/xz_observe.h')
edit('drivers/spi/spi_imx.c', [
    ('static int spi_imx_transfer(struct spi_device *spi,',
     '#define CREATE_TRACE_POINTS\n' + include +
     'static atomic_t xz_spi_sequence = ATOMIC_INIT(0);\n\n'
     'static int spi_imx_transfer(struct spi_device *spi,'),
    ('\tclk_enable(spi_imx->clk);\n\tspi_imx->tx_buf = transfer->tx_buf;',
     '\tunsigned int seq = atomic_inc_return(&xz_spi_sequence);\n'
     '\tunsigned int bpw = transfer->bits_per_word ?: spi->bits_per_word;\n'
     '\tunsigned int hz = transfer->speed_hz ?: spi->max_speed_hz;\n'
     '\ttrace_xz_bus(0, seq, spi->master->bus_num, spi->chip_select, 0,\n'
     '\t\t bpw, hz, transfer->len, transfer->tx_buf, 0);\n'
     '\tclk_enable(spi_imx->clk);\n\tspi_imx->tx_buf = transfer->tx_buf;'),
    ('\tclk_disable(spi_imx->clk);\n\n\treturn transfer->len;',
     '\tclk_disable(spi_imx->clk);\n'
     '\ttrace_xz_bus(0, seq, spi->master->bus_num, spi->chip_select, 1,\n'
     '\t\t bpw, hz, transfer->len, transfer->rx_buf, transfer->len);\n'
     '\n\treturn transfer->len;'),
])

for name in ('subucom_spi.c', 'subucom_spi_rdy.c'):
    edit('arch/arm/mach-mx6/' + name, [
        ('#include <linux/module.h>', '#include <linux/module.h>\n' + include),
        ('\t\tmemcpy(&tx->ioc, ioc, sizeof(struct subucom_ioc_transfer));',
         '\t\ttrace_xz_bus(2, ioc->multi_id, priv->spi->master->bus_num,\n'
         '\t\t\tpriv->spi->chip_select, ioc->part_id, ioc->part_num,\n'
         '\t\t\t0, ioc->bytes, dest, 0);\n'
         '\t\tmemcpy(&tx->ioc, ioc, sizeof(struct subucom_ioc_transfer));'),
        ('\tspi_dev_put(spi);\n\treturn retval;',
         '\ttrace_xz_config(spi->master->bus_num, spi->chip_select, cmd, retval,\n'
         '\t\tpriv->timer_status, priv->timer_interval, spi->bits_per_word, priv->rx_bytes);\n'
         '\tspi_dev_put(spi);\n\treturn retval;'),
    ])

edit('drivers/i2c/i2c-core.c', [
    ('int i2c_transfer(struct i2c_adapter *adap, struct i2c_msg *msgs, int num)',
     include + 'static atomic_t xz_i2c_sequence = ATOMIC_INIT(0);\n\n'
     'int i2c_transfer(struct i2c_adapter *adap, struct i2c_msg *msgs, int num)'),
    ('\t\t\tret = adap->algo->master_xfer(adap, msgs, num);',
     '\t\t\tunsigned int seq = atomic_inc_return(&xz_i2c_sequence);\n'
     '\t\t\tint i;\n'
     '\t\t\tfor (i = 0; i < num; i++)\n'
     '\t\t\t\ttrace_xz_bus(1, seq, adap->nr, msgs[i].addr, 0, msgs[i].flags,\n'
     '\t\t\t\t\ti, msgs[i].len, (msgs[i].flags & I2C_M_RD) ? NULL : msgs[i].buf, 0);\n'
     '\t\t\tret = adap->algo->master_xfer(adap, msgs, num);\n'
     '\t\t\tfor (i = 0; i < num; i++)\n'
     '\t\t\t\ttrace_xz_bus(1, seq, adap->nr, msgs[i].addr, 1, msgs[i].flags,\n'
     '\t\t\t\t\ti, msgs[i].len, ((msgs[i].flags & I2C_M_RD) && ret > i) ? msgs[i].buf : NULL, ret);'),
])
edit('arch/arm/mach-mx6/gpiodrv.c', [
    ('#include "gpiodrv.h"', '#include "gpiodrv.h"\n' + include),
    ('\tgpio_direction_output(gpio, value);',
     '\tgpio_direction_output(gpio, value);\n\ttrace_xz_gpio(gpio, value);'),
])
(out / 'instrumentation.patch').write_bytes(''.join(patches).encode('latin1'))
