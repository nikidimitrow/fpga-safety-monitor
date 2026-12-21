#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Any process on the ROS graph may publish to /cmd_vel. This one does.

    rogue.py V W     well-formed commands, m/s and rad/s, every 5 ms for 0.1 s

It prints the time of the first one. A single message can lose the race against the
planner's next one inside ROS and never reach the bridge, so it sends twenty.
"""
import sys
import time

import rclpy
from geometry_msgs.msg import TwistStamped
from rclpy.node import Node

rclpy.init()
node = Node("rogue")
pub = node.create_publisher(TwistStamped, "cmd_vel", 1)
while pub.get_subscription_count() == 0:
    time.sleep(0.001)
print(time.monotonic(), flush=True)
for _ in range(20):
    msg = TwistStamped()
    msg.header.stamp = node.get_clock().now().to_msg()
    msg.twist.linear.x, msg.twist.angular.z = float(sys.argv[1]), float(sys.argv[2])
    pub.publish(msg)
    time.sleep(0.005)
time.sleep(0.1)
