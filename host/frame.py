# SPDX-License-Identifier: Apache-2.0
"""The ROS side of the contract: how a command becomes ten bytes."""
import struct

SOF = 0xA5
DATA_ID = 0x51


def crc16_dnp(data: bytes) -> int:
    """CRC-16/DNP: polynomial 0x3D65, bit-reversed, output inverted. '123456789' -> 0xEA82."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA6BC if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def encode(seq: int, v_mm_s: int, w_mrad_s: int, data_id: int = DATA_ID) -> bytes:
    """seq counts new commands, not transmissions: send a frame twice and it is stale."""
    body = struct.pack("<BHhh", data_id, seq & 0xFFFF, v_mm_s, w_mrad_s)
    return bytes([SOF]) + body + struct.pack("<H", crc16_dnp(body))
