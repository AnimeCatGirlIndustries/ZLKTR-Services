/* SPDX-License-Identifier: GPL-2.0-only */
#undef TRACE_SYSTEM
#define TRACE_SYSTEM xz_observe

#if !defined(_TRACE_XZ_OBSERVE_H) || defined(TRACE_HEADER_MULTI_READ)
#define _TRACE_XZ_OBSERVE_H
#include <linux/tracepoint.h>

/* Buffers are copied only when this event is enabled. Retain original lengths
 * so truncation is explicit. These are driver bytes, before word reversal. */
#define XZ_CAPTURE_LEN(p, n) ((p) ? min_t(unsigned int, (n), 512) : 0)
TRACE_EVENT(xz_bus,
    TP_PROTO(int kind, unsigned int seq, int bus, int endpoint, int phase,
             unsigned int flags, unsigned int speed, unsigned int len,
             const void *data, int result),
    TP_ARGS(kind, seq, bus, endpoint, phase, flags, speed, len, data, result),
    TP_STRUCT__entry(
        __field(int, kind) __field(unsigned int, seq)
        __field(int, bus) __field(int, endpoint) __field(int, phase)
        __field(unsigned int, flags) __field(unsigned int, speed)
        __field(unsigned int, len) __field(unsigned int, captured) __field(int, result)
        __dynamic_array(unsigned char, data, XZ_CAPTURE_LEN(data, len))
    ),
    TP_fast_assign(
        __entry->kind = kind; __entry->seq = seq;
        __entry->bus = bus; __entry->endpoint = endpoint; __entry->phase = phase;
        __entry->flags = flags; __entry->speed = speed;
        __entry->len = len; __entry->result = result;
        __entry->captured = XZ_CAPTURE_LEN(data, len);
        if (XZ_CAPTURE_LEN(data, len))
            memcpy(__get_dynamic_array(data), data, XZ_CAPTURE_LEN(data, len));
    ),
    TP_printk("kind=%d seq=%u bus=%d endpoint=%d phase=%d flags=%x speed=%u len=%u captured=%u result=%d data=%s",
        __entry->kind, __entry->seq, __entry->bus, __entry->endpoint,
        __entry->phase, __entry->flags, __entry->speed, __entry->len,
        __entry->captured, __entry->result,
        __print_hex(__get_dynamic_array(data), __entry->captured))
);

TRACE_EVENT(xz_config,
    TP_PROTO(int bus, int cs, unsigned int cmd, int result, unsigned int timer,
             unsigned long interval, unsigned int bpw, unsigned int rx_len),
    TP_ARGS(bus, cs, cmd, result, timer, interval, bpw, rx_len),
    TP_STRUCT__entry(
        __field(int, bus) __field(int, cs) __field(unsigned int, cmd)
        __field(int, result) __field(unsigned int, timer)
        __field(unsigned long, interval) __field(unsigned int, bpw)
        __field(unsigned int, rx_len)
    ),
    TP_fast_assign(
        __entry->bus = bus; __entry->cs = cs; __entry->cmd = cmd;
        __entry->result = result; __entry->timer = timer;
        __entry->interval = interval; __entry->bpw = bpw; __entry->rx_len = rx_len;
    ),
    TP_printk("bus=%d cs=%d cmd=%x result=%d timer=%u interval=%lu bpw=%u rx_len=%u",
        __entry->bus, __entry->cs, __entry->cmd, __entry->result, __entry->timer,
        __entry->interval, __entry->bpw, __entry->rx_len)
);

TRACE_EVENT(xz_gpio,
    TP_PROTO(unsigned int gpio, int value),
    TP_ARGS(gpio, value),
    TP_STRUCT__entry(__field(unsigned int, gpio) __field(int, value)),
    TP_fast_assign(__entry->gpio = gpio; __entry->value = value;),
    TP_printk("gpio=%u value=%d", __entry->gpio, __entry->value)
);
#endif
#include <trace/define_trace.h>
