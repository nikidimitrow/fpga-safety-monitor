#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Stands in for the navigation stack: a stamped velocity command every 20 ms.

    planner.py [V] [W]     m/s and rad/s; starts from standstill
"""
import sys

import rclpy
from geometry_msgs.msg import TwistStamped
from rclpy.node import Node

V, W = (float(x) for x in (sys.argv[1:3] or ("0.8", "0.2")))

rclpy.init()
node = Node("planner")
pub = node.create_publisher(TwistStamped, "cmd_vel", 1)
count = 0


def tick():
    global count
    msg = TwistStamped()
    msg.header.stamp = node.get_clock().now().to_msg()
    if count >= 25:                            # half a second of standstill first
        msg.twist.linear.x, msg.twist.angular.z = V, W
    pub.publish(msg)
    count += pub.get_subscription_count() > 0  # and not before somebody listens


node.create_timer(0.02, tick)
rclpy.spin(node)
