import time
import os

APP_VERSION = "1.0"


def run():
    print("[APP] Started version:", APP_VERSION)
    tick = 0
    while True:
        os.exitpoint()
        tick += 1
        print("[APP v%s] heartbeat %d" % (APP_VERSION, tick))
        time.sleep(2)
