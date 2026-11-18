# SPDX-License-Identifier: GPL-3.0-only
"""Nothing that is printed or recorded carries an Ethernet or IP address of the controller or this network: they are replaced here."""
import re

MAC = re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b')
IPV4 = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')


def redact(text):
    """The text with every Ethernet address and IPv4 address replaced by a placeholder."""
    return IPV4.sub('<address>', MAC.sub('<mac>', text))
