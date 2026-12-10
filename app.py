import time
import os
import sys

from media.sensor import *
from media.display import *
from media.media import *

APP_VERSION = "1.1"


def run():
    print("[APP] Started version:", APP_VERSION)

    sensor = Sensor()
    sensor.reset()
    sensor.set_framesize(width=800, height=480)   # 3.5-inch MIPI LCD resolution
    sensor.set_pixformat(Sensor.RGB565)

    # Center reticle configuration (anchored to 800x480)
    LINE_COLOR = (0, 255, 0)
    THICKNESS = 2

    w = sensor.width()       # 800
    h = sensor.height()      # 480
    cx = w // 2              # 400
    cy = h // 2              # 240

    d1 = w // 8              # 100 px
    d2 = w // 4              # 200 px
    short_tick = int(w * 0.04)
    long_tick = int(w * 0.09)

    Display.init(Display.ST7701, to_ide=True)     # 3.5-inch MIPI LCD + IDE buffer
    MediaManager.init()
    sensor.run()

    clock = time.clock()

    while True:
        os.exitpoint()
        clock.tick()

        img = sensor.snapshot()

        # 1. Full-screen center lines (horizontal & vertical)
        img.draw_line(0, cy, w - 1, cy, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx, 0, cx, h - 1, color=LINE_COLOR, thickness=THICKNESS)

        # 2. Horizontal axis ticks
        img.draw_line(cx - d1, cy - short_tick, cx - d1, cy + short_tick, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx + d1, cy - short_tick, cx + d1, cy + short_tick, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx - d2, cy - long_tick, cx - d2, cy + long_tick, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx + d2, cy - long_tick, cx + d2, cy + long_tick, color=LINE_COLOR, thickness=THICKNESS)

        # 3. Vertical axis ticks
        img.draw_line(cx - short_tick, cy - d1, cx + short_tick, cy - d1, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx - short_tick, cy + d1, cx + short_tick, cy + d1, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx - long_tick, cy - d2, cx + long_tick, cy - d2, color=LINE_COLOR, thickness=THICKNESS)
        img.draw_line(cx - long_tick, cy + d2, cx + long_tick, cy + d2, color=LINE_COLOR, thickness=THICKNESS)

        Display.show_image(img)
        print(clock.fps())
