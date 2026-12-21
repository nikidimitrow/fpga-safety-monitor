#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""/cmd_vel to frames on a serial port, in the two ways people write it.

    bridge.py PORT new-commands   the contract: one frame per new command, and the
                                  counter advances only when the stamp does
    bridge.py PORT timer          the tempting one: a 50 Hz timer sends the latest
                                  command and counts its own transmissions
"""
import os
import sys

import rclpy
import serial
from geometry_msgs.msg import TwistStamped
from rclpy.node import Node

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host"))
from frame import encode  # noqa: E402

port = serial.Serial(sys.argv[1], 100_000)
mode = sys.argv[2]
rclpy.init()
node = Node("bridge")
seq, last_stamp, latest = 0, (0, 0), None


def send(twist):
    global seq
    seq = (seq + 1) & 0xFFFF
    port.write(encode(seq, round(twist.linear.x * 1000), round(twist.angular.z * 1000)))


def on_command(msg):
    global last_stamp, latest
    stamp = (msg.header.stamp.sec, msg.header.stamp.nanosec)
    if stamp <= last_stamp:                    # not newer, so not a sign of life
        return
    last_stamp, latest = stamp, msg.twist
    if mode == "new-commands":
        send(latest)


node.create_subscription(TwistStamped, "cmd_vel", on_command, 1)
if mode == "timer":
    node.create_timer(0.02, lambda: latest is not None and send(latest))
rclpy.spin(node)
