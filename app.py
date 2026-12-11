# What it does: Snapshot-Only UV fluorescent glow counter triggered by Photoresistor (LDR on ADC0) or KEY button (GPIO21)
# Wiring:       LDR: Pin 1 (3.3V) -> [1kΩ x3] -> Pin 32 (ADC0) -> [LDR] -> Pin 34 (GND)
#               LED: Pin 7 (IO2) -> [220Ω] -> LED (+) | LED (-) -> Pin 9 (GND)
# Expected output: Waits quietly (not live mode); on trigger snaps 1 frame, detects & counts UV glow, lights LED on IO2 only when UV is found, updates QC dashboard, and emits @DATA
# Tested on:    01Studio CanMV-K230 / CanMV-K230 mini / CM-K230

import time
import os
import sys
import gc
import network
import socket
import ssl
import ujson
import _thread
from machine import Pin, ADC, FPIOA
try:
    from machine import TOUCH
except Exception:
    TOUCH = None
try:
    import uselect
except Exception:
    uselect = None

from media.sensor import *
from media.display import *
from media.media import *
import image

# ===================== 1. ตั้งค่าระบบ, LDR Trigger และสี UV =====================
LINE_ID      = "UV-01"
DISPLAY_MODE = "auto"     # "auto", "hdmi", "lcd3_5", "virt"
TO_IDE       = True

# ตั้งค่าโหมด Snapshot + LDR Trigger
LIVE_PREVIEW       = False  # False = รอเงียบไม่สตรีม Live ตลอด, True = เปิด Live Preview ช่วยเล็งกล้อง
AUTO_CALIBRATE     = True   # True = วัดแสงห้องอัตโนมัติตอนเปิดเครื่อง (ย้ายห้องมืด/สว่างได้ไม่ต้องแก้เลข)
TRIGGER_DELTA_V    = 0.40   # ต้องบังแสงให้แรงดันสูงกว่าแสงห้องตั้งต้นอย่างน้อยเท่านี้ถึงจะ Trigger
MANUAL_THRESHOLD_V = 1.95   # ค่าเกณฑ์คงที่ (ใช้เมื่อ AUTO_CALIBRATE = False)
HYSTERESIS         = 0.15   # ต้องปล่อย LDR จนต่ำกว่า threshold - HYSTERESIS ก่อนจึงพร้อมรับรอบถัดไป
CALIB_SAMPLES      = 15     # จำนวนรอบสุ่มวัดแสงห้องตอนเริ่ม (~0.3 วิ)
FLUSH_FRAMES       = 4      # ล้างเฟรมเก่าค้างบัฟเฟอร์ก่อน Snap จริง
EXT_LED_IO         = 2      # ขา GPIO Output สำหรับไฟ LED แจ้งเตือนเมื่อเจอ UV (IO2 = Pin 7)
EXT_LED_MS         = 50     # ระยะเวลาติดพัลส์เมื่อเจอ UV (ms) — 50ms = ติดสั้นๆ แล้วดับทันที

# ตั้งค่าบันทึกภาพหลักฐานลงพาร์ติชัน /data (พื้นที่ว่างเยอะกว่า /sdcard; บันทึกภาพดิบก่อนวาด Sidebar/กรอบ)
SAVE_PHOTO   = True
SAVE_DIR     = "/data/uv_shots"
JPG_QUALITY  = 92

# ตั้งค่าส่งข้อมูล + ภาพที่จับได้ขึ้น Server (uv_ingest_server) ผ่าน Wi-Fi
ENABLE_SERVER      = True
WIFI_SSID          = ""             # โหลดจาก /sdcard/config.json
WIFI_PW            = ""             # โหลดจาก /sdcard/config.json
SERVER_HOST        = ""             # โหลดจาก /sdcard/config.json
SERVER_PORT        = 443
USE_HTTPS          = True           # True = HTTPS (443), False = HTTP
SERVER_TOKEN       = ""             # โหลดจาก /sdcard/config.json
SEND_FRAME         = True           # True = ส่งภาพช็อตที่ถ่ายขึ้นแสดงบนหน้า Dashboard ด้วย
FRAME_TMP_PATH     = "/data/uvframe.jpg"
FRAME_JPG_Q        = 65
QUEUE_PATH         = "/data/uv_queue.jsonl"
HEARTBEAT_SEC      = 0              # 0 = ไม่ส่ง heartbeat วนๆ (ส่งขึ้น Server เฉพาะทุกครั้งที่เกิด Trigger เท่านั้น)
SOCKET_TIMEOUT_SEC = 5.0            # เผื่อเวลา SSL handshake กับ Cloud Run

# ล็อกแสงกล้อง (ช่วยลดพื้นขาวฟุ้งเวลาส่องไฟ UV — เปิด True เมื่อจัดระยะไฟนิ่งแล้ว)
LOCK_EXPOSURE = False
EXPOSURE_US   = 6000

# ช่วงสีเรืองแสง UV โทนฟ้าอมเขียว (จูนจากภาพถ่ายจริงบนฝา: L=65..100, A=-60..-3, B=-45..8)
UV_GLOW_LAB  = (65, 100, -60, -3, -45, 8)

# ตัวกรองขนาดและความทึบของก้อนเรืองแสง (อ้างอิง 1920x1080 ปรับสเกลอัตโนมัติตามขนาดจอ)
BASE_W, BASE_H      = 800, 480
UV_REF_W, UV_REF_H  = 1920, 1080
BASE_MIN_PIXELS     = 1500   # ลดเหลือ ~800 ได้หากจับจุดแต้มเล็กๆ
MIN_DENSITY         = 0.15   # 0.15 รองรับรอยที่มีตัวหนังสือพาดกลาง (ยังตัดขอบวงกลมกลวง ~0.06 ออกได้)
BASE_MERGE_GAP      = 30
USE_CENTER_ROI      = True
SHOW_RETICLE        = True
DEBUG_AREA          = False
LONG_PRESS_MS       = 2000

# สีของเส้นเล็งและกรอบผลลัพธ์
RETICLE_COLOR = (0, 255, 0)    # สีเขียว (เส้น Mark Center)
BOX_COLOR     = (255, 255, 0)  # สีเหลือง (กรอบพื้นที่เรืองแสง)
CROSS_COLOR   = (255, 0, 0)    # สีแดง (จุดกึ่งกลางพื้นที่เรืองแสง)

W, H        = BASE_W, BASE_H
MY_ROI      = (288, 40, 312, 400)
MIN_PIXELS  = 648
MERGE_GAP   = 12

APP_VERSION = "1.2"
CONFIG_PATH = "/sdcard/config.json"


def _apply_config(path=CONFIG_PATH):
    global LINE_ID, DISPLAY_MODE, TO_IDE
    global LIVE_PREVIEW, AUTO_CALIBRATE, TRIGGER_DELTA_V, MANUAL_THRESHOLD_V
    global HYSTERESIS, CALIB_SAMPLES, FLUSH_FRAMES, EXT_LED_IO, EXT_LED_MS, LONG_PRESS_MS
    global SAVE_PHOTO, SAVE_DIR, JPG_QUALITY
    global ENABLE_SERVER, WIFI_SSID, WIFI_PW, SERVER_HOST, SERVER_PORT, USE_HTTPS
    global SERVER_TOKEN, SEND_FRAME, FRAME_JPG_Q, HEARTBEAT_SEC, SOCKET_TIMEOUT_SEC
    global LOCK_EXPOSURE, EXPOSURE_US
    global UV_GLOW_LAB, BASE_MIN_PIXELS, MIN_DENSITY, BASE_MERGE_GAP
    global USE_CENTER_ROI, SHOW_RETICLE, DEBUG_AREA

    try:
        with open(path, "r") as f:
            cfg = ujson.load(f)
        print("[CFG] Loaded:", path)
    except Exception as e:
        print("[CFG] Skip %s (%s)" % (path, e))
        cfg = {}

    LINE_ID = str(cfg.get("line_id", LINE_ID))

    wifi = cfg.get("wifi", {})
    WIFI_SSID = str(wifi.get("ssid", WIFI_SSID))
    WIFI_PW = str(wifi.get("pass", WIFI_PW))

    srv = cfg.get("server", {})
    ENABLE_SERVER = bool(srv.get("enable", ENABLE_SERVER))
    SERVER_HOST = str(srv.get("host", SERVER_HOST))
    SERVER_PORT = int(srv.get("port", SERVER_PORT))
    USE_HTTPS = bool(srv.get("use_https", USE_HTTPS))
    SERVER_TOKEN = str(srv.get("token", SERVER_TOKEN))
    SEND_FRAME = bool(srv.get("send_frame", SEND_FRAME))
    FRAME_JPG_Q = int(srv.get("frame_jpg_q", FRAME_JPG_Q))
    HEARTBEAT_SEC = int(srv.get("heartbeat_sec", HEARTBEAT_SEC))
    SOCKET_TIMEOUT_SEC = float(srv.get("socket_timeout_sec", SOCKET_TIMEOUT_SEC))

    disp = cfg.get("display", {})
    DISPLAY_MODE = str(disp.get("mode", DISPLAY_MODE))
    TO_IDE = bool(disp.get("to_ide", TO_IDE))
    LIVE_PREVIEW = bool(disp.get("live_preview", LIVE_PREVIEW))
    SHOW_RETICLE = bool(disp.get("show_reticle", SHOW_RETICLE))
    DEBUG_AREA = bool(disp.get("debug_area", DEBUG_AREA))

    trig = cfg.get("trigger", {})
    AUTO_CALIBRATE = bool(trig.get("auto_calibrate", AUTO_CALIBRATE))
    TRIGGER_DELTA_V = float(trig.get("trigger_delta_v", TRIGGER_DELTA_V))
    MANUAL_THRESHOLD_V = float(trig.get("manual_threshold_v", MANUAL_THRESHOLD_V))
    HYSTERESIS = float(trig.get("hysteresis", HYSTERESIS))
    CALIB_SAMPLES = int(trig.get("calib_samples", CALIB_SAMPLES))
    FLUSH_FRAMES = int(trig.get("flush_frames", FLUSH_FRAMES))
    EXT_LED_IO = int(trig.get("ext_led_io", EXT_LED_IO))
    EXT_LED_MS = int(trig.get("ext_led_ms", EXT_LED_MS))
    LONG_PRESS_MS = int(trig.get("long_press_ms", LONG_PRESS_MS))

    cam = cfg.get("camera", {})
    LOCK_EXPOSURE = bool(cam.get("lock_exposure", LOCK_EXPOSURE))
    EXPOSURE_US = int(cam.get("exposure_us", EXPOSURE_US))
    SAVE_PHOTO = bool(cam.get("save_photo", SAVE_PHOTO))
    SAVE_DIR = str(cam.get("save_dir", SAVE_DIR))
    JPG_QUALITY = int(cam.get("jpg_quality", JPG_QUALITY))

    uv = cfg.get("uv_detect", {})
    if "glow_lab" in uv and len(uv["glow_lab"]) == 6:
        UV_GLOW_LAB = tuple(int(v) for v in uv["glow_lab"])
    BASE_MIN_PIXELS = int(uv.get("base_min_pixels", BASE_MIN_PIXELS))
    MIN_DENSITY = float(uv.get("min_density", MIN_DENSITY))
    BASE_MERGE_GAP = int(uv.get("base_merge_gap", BASE_MERGE_GAP))
    USE_CENTER_ROI = bool(uv.get("use_center_roi", USE_CENTER_ROI))

    if ENABLE_SERVER and (not SERVER_HOST):
        print("[CFG] SERVER_HOST is empty -> server disabled")
        ENABLE_SERVER = False


_apply_config()

# ตัวแปรนับยอดสะสม
total_sum     = 0
total_defects = 0
last_count    = 0
sheet_no      = 0
ok_sheets     = 0
ng_sheets     = 0
last_status   = "-"
hud_msg       = "Standby..."
UI            = {}

# ===================== เครือข่าย & Worker Thread ส่งขึ้น Server =====================
BOOT_SEQ_PATH = "/data/uv_boot_seq.txt"


def _next_boot_seq():
    """นับเลขรอบการเปิดโปรแกรมเพิ่มทีละ 1 บน /data เพื่อให้ event_id ไม่ซ้ำข้ามรอบรีบูต"""
    seq = 0
    try:
        with open(BOOT_SEQ_PATH, "r") as f:
            seq = int(f.read().strip() or "0")
    except Exception:
        seq = 0
    seq += 1
    try:
        with open(BOOT_SEQ_PATH, "w") as f:
            f.write(str(seq))
    except Exception:
        pass
    return seq


BOOT_SEQ     = _next_boot_seq()
NET_LOCK     = _thread.allocate_lock()
INGEST_QUEUE = []
PENDING_HB   = False
PENDING_JPG  = None
WIFI_OK      = False
WORKER_STOP  = False
EVENT_SEQ    = 0


def _has_ip(wlan):
    try:
        if not wlan.isconnected():
            return False
        ip = wlan.ifconfig()[0]
        return bool(ip and ip != "0.0.0.0")
    except Exception:
        return False


def wifi_connect(max_tries=3):
    global WIFI_OK
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if _has_ip(wlan):
        WIFI_OK = True
        return wlan
    for i in range(max_tries):
        print("WiFi connecting (%d/%d)..." % (i + 1, max_tries))
        try:
            if wlan.isconnected():
                wlan.disconnect()
                time.sleep_ms(300)
            wlan.connect(WIFI_SSID, WIFI_PW)
        except Exception as e:
            print("WiFi err:", e)
        for _ in range(20):
            if _has_ip(wlan):
                break
            time.sleep_ms(400)
        if _has_ip(wlan):
            WIFI_OK = True
            print("WiFi OK:", wlan.ifconfig())
            return wlan
    WIFI_OK = False
    print("WiFi FAIL - offline queue active")
    return None


def _open_socket():
    ai = socket.getaddrinfo(SERVER_HOST, SERVER_PORT)[0][-1]
    s = socket.socket()
    try:
        s.settimeout(SOCKET_TIMEOUT_SEC)
    except Exception:
        pass
    s.connect(ai)
    if USE_HTTPS:
        return ssl.wrap_socket(s, server_hostname=SERVER_HOST), s
    return s, s


def _stream_write(stream, data):
    if hasattr(stream, "sendall"):
        stream.sendall(data)
    else:
        stream.write(data)


def _stream_read(stream, n):
    if hasattr(stream, "recv"):
        return stream.recv(n)
    return stream.read(n)


def _http_post_bytes(path, content_type, body_bytes):
    stream = None
    raw_sock = None
    try:
        stream, raw_sock = _open_socket()
        if (USE_HTTPS and SERVER_PORT == 443) or ((not USE_HTTPS) and SERVER_PORT == 80):
            host_hdr = SERVER_HOST
        else:
            host_hdr = "%s:%d" % (SERVER_HOST, SERVER_PORT)
        head = (
            "POST " + path + " HTTP/1.1\r\n"
            "Host: " + host_hdr + "\r\n"
            "Content-Type: " + content_type + "\r\n"
            "Content-Length: " + str(len(body_bytes)) + "\r\n"
            "Connection: close\r\n\r\n"
        )
        _stream_write(stream, head.encode())
        _stream_write(stream, body_bytes)
        resp = _stream_read(stream, 128)
        return bool(resp and (b" 200 " in resp[:32] or b" 201 " in resp[:32]))
    except Exception as e:
        print("HTTP err:", path, e)
        return False
    finally:
        for obj in (stream, raw_sock):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass


def _post_json(path, payload):
    return _http_post_bytes(path, "application/json", ujson.dumps(payload).encode())


def _save_queue_to_disk():
    try:
        with open(QUEUE_PATH, "w") as f:
            for item in INGEST_QUEUE:
                f.write(ujson.dumps(item) + "\n")
    except Exception:
        pass


def _load_queue_from_disk():
    try:
        with open(QUEUE_PATH, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    INGEST_QUEUE.append(ujson.loads(line))
        if INGEST_QUEUE:
            print("Loaded offline queue:", len(INGEST_QUEUE))
    except Exception:
        pass


def enqueue_ingest(defect, seq):
    if not ENABLE_SERVER:
        return
    event_id = "%s-b%d-e%d-%x" % (LINE_ID, BOOT_SEQ, seq, time.ticks_us() & 0xFFFF)
    item = {
        "payload": {
            "token": SERVER_TOKEN,
            "line": LINE_ID,
            "defect": int(defect),
            "event_id": event_id,
        },
        "created_ms": time.ticks_ms(),
    }
    with NET_LOCK:
        INGEST_QUEUE.append(item)
        _save_queue_to_disk()


def enqueue_frame(jpg_bytes):
    global PENDING_JPG
    if not (ENABLE_SERVER and SEND_FRAME):
        return
    with NET_LOCK:
        PENDING_JPG = jpg_bytes


def enqueue_heartbeat():
    global PENDING_HB
    if not ENABLE_SERVER:
        return
    with NET_LOCK:
        PENDING_HB = True


def server_worker_loop():
    global PENDING_HB, PENDING_JPG, WIFI_OK
    wlan = network.WLAN(network.STA_IF)
    last_reconnect_ms = 0
    while not WORKER_STOP:
        try:
            if not _has_ip(wlan):
                WIFI_OK = False
                now = time.ticks_ms()
                if time.ticks_diff(now, last_reconnect_ms) > 10000:
                    last_reconnect_ms = now
                    wifi_connect(max_tries=2)
                time.sleep_ms(300)
                continue

            WIFI_OK = True

            # 1) ส่งคิวยอดจบแผ่น (/ingest) ก่อนเสมอ
            item = None
            with NET_LOCK:
                if INGEST_QUEUE:
                    item = INGEST_QUEUE[0]
            if item is not None:
                payload = dict(item["payload"])
                age_sec = max(0.0, time.ticks_diff(time.ticks_ms(), item["created_ms"]) / 1000.0)
                if age_sec > 2.0:
                    payload["age_sec"] = round(age_sec, 1)
                if _post_json("/ingest", payload):
                    print("-> [SERVER] INGEST OK:", payload["line"], "defect=%d" % payload["defect"], "id=%s" % payload["event_id"])
                    with NET_LOCK:
                        if INGEST_QUEUE and INGEST_QUEUE[0]["payload"]["event_id"] == payload["event_id"]:
                            INGEST_QUEUE.pop(0)
                            _save_queue_to_disk()
                else:
                    time.sleep_ms(1000)
                continue

            # 2) ส่งภาพช็อตที่จับได้ (/frame)
            jpg_data = None
            with NET_LOCK:
                if PENDING_JPG is not None:
                    jpg_data = PENDING_JPG
                    PENDING_JPG = None
            if jpg_data is not None:
                if _http_post_bytes("/frame?token=" + SERVER_TOKEN + "&line=" + LINE_ID, "image/jpeg", jpg_data):
                    print("-> [SERVER] FRAME OK (%d bytes)" % len(jpg_data))

            # 3) ส่งสัญญาณชีพ (/heartbeat)
            do_hb = False
            with NET_LOCK:
                if PENDING_HB:
                    do_hb = True
                    PENDING_HB = False
            if do_hb:
                _post_json("/heartbeat", {"token": SERVER_TOKEN, "line": LINE_ID})

        except Exception as e:
            print("Server worker err:", e)
        time.sleep_ms(80)


def ensure_dir(path):
    try:
        os.stat(path)
    except OSError:
        os.mkdir(path)


def next_shot_id(folder):
    max_id = 0
    try:
        for name in os.listdir(folder):
            if name.startswith("shot_") and name.endswith(".jpg"):
                parts = name.split("_")
                if len(parts) >= 2:
                    try:
                        n = int(parts[1])
                        if n > max_id:
                            max_id = n
                    except Exception:
                        pass
    except Exception:
        pass
    return max_id


def read_ldr_volt(adc, samples=3):
    uv_sum = 0
    for _ in range(samples):
        uv_sum += adc.read_uv()
    return (uv_sum / samples) / 1000000.0 * 2.0


def calibrate_ldr_threshold(adc):
    """วัดแสงห้องปกติตอนเปิดเครื่อง เพื่อตั้งเกณฑ์ Trigger อัตโนมัติ (ปรับช่วงตามความสว่างห้อง)"""
    if not AUTO_CALIBRATE:
        return MANUAL_THRESHOLD_V
    total = 0.0
    for _ in range(CALIB_SAMPLES):
        total += read_ldr_volt(adc, samples=3)
        time.sleep_ms(20)
    base_v = total / float(CALIB_SAMPLES)
    # ถ้าห้องสลัว/มืด ช่องว่างถึง 3.3V จะแคบลง จึงปรับ delta ให้เหมาะสมอัตโนมัติ
    delta = min(TRIGGER_DELTA_V, max(0.18, (3.25 - base_v) * 0.40))
    thresh_v = min(3.22, base_v + delta)
    if base_v > 2.95:
        print("WARN: ห้องมืดมาก (Base=%.2fV) แนะนำส่องไฟเพิ่มที่หัว LDR เพื่อให้จับความต่างได้" % base_v)
    print("LDR Auto-Calibrate: Base=%.2fV -> Threshold=%.2fV (Reset<%.2fV)" % (
        base_v, thresh_v, thresh_v - HYSTERESIS
    ))
    return thresh_v


def capture_fresh_frame(sensor, flush=FLUSH_FRAMES):
    """ล้างเฟรมค้างในบัฟเฟอร์แล้วคืนเฟรมล่าสุด ณ ตอน Trigger"""
    img = None
    for _ in range(max(1, flush)):
        img = sensor.snapshot()
    return img


def show_still_on_display(img):
    """ส่งภาพนิ่งขึ้น Display หลายรอบเล็กน้อยเพื่อดันบัฟเฟอร์ให้จอ IDE แสดงผลทันที"""
    for _ in range(3):
        Display.show_image(img)
        time.sleep_ms(30)


def merge_nearby_boxes(boxes, gap):
    """รวมกรอบพื้นที่เรืองแสงที่อยู่ใกล้กันในระยะ gap พิกเซลให้เป็นก้อนเดียว"""
    merged = True
    while merged and len(boxes) > 1:
        merged = False
        out = []
        used = [False] * len(boxes)
        for i in range(len(boxes)):
            if used[i]:
                continue
            x1, y1, x2, y2, px = boxes[i]
            for j in range(i + 1, len(boxes)):
                if used[j]:
                    continue
                bx1, by1, bx2, by2, bpx = boxes[j]
                if not (bx1 > x2 + gap or bx2 < x1 - gap or by1 > y2 + gap or by2 < y1 - gap):
                    x1 = min(x1, bx1)
                    y1 = min(y1, by1)
                    x2 = max(x2, bx2)
                    y2 = max(y2, by2)
                    px += bpx
                    used[j] = True
                    merged = True
            out.append([x1, y1, x2, y2, px])
        boxes = out
    return boxes


def detect_glow_targets(img):
    """ตรวจหาก้อนเรืองแสง UV จากภาพดิบในกรอบ MY_ROI (ยังไม่วาดกราฟิกลงภาพ)"""
    raw_blobs = img.find_blobs(
        [UV_GLOW_LAB],
        roi=MY_ROI,
        pixels_threshold=MIN_PIXELS,
        area_threshold=MIN_PIXELS,
        merge=False,
    )

    valid_boxes = []
    if raw_blobs:
        for b in raw_blobs:
            bx, by, bw, bh = b.rect()
            px = b.pixels()
            dens = px / float(bw * bh) if (bw * bh) > 0 else 0.0
            if px >= MIN_PIXELS and dens >= MIN_DENSITY:
                valid_boxes.append([bx, by, bx + bw, by + bh, px])

    targets = merge_nearby_boxes(valid_boxes, MERGE_GAP)
    if DEBUG_AREA and targets:
        print("glow pixels:", [t[4] for t in targets])
    return targets


def draw_glow_targets(img, targets):
    """วาดกรอบสีเหลือง กากบาทแดง และป้ายขนาดพิกเซลรอบจุดเรืองแสง"""
    u = UI
    th = u["box_th"]
    csize = u["cross_sz"]
    f_lbl = u["f18"]
    y_off = u["lbl_off"]

    for idx, (x1, y1, x2, y2, px) in enumerate(targets, 1):
        bw = x2 - x1
        bh = y2 - y1
        gx = x1 + (bw // 2)
        gy = y1 + (bh // 2)

        img.draw_rectangle(x1, y1, bw, bh, color=BOX_COLOR, thickness=th)
        img.draw_cross(gx, gy, color=CROSS_COLOR, size=csize, thickness=th)
        img.draw_string_advanced(
            x1, max(4, y1 - y_off), f_lbl,
            "GLOW #%d px:%d" % (idx, px),
            color=BOX_COLOR,
        )


def draw_reticle(img):
    """วาดเส้นเล็ง Mark Center กลางภาพเต็มจอ"""
    if not SHOW_RETICLE:
        return
    u = UI
    th = u["th"]
    cx = W // 2
    cy = H // 2
    d1 = W // 8
    d2 = W // 4
    short_tick = int(W * 0.04)
    long_tick = int(W * 0.09)

    img.draw_line(0, cy, W - 1, cy, color=RETICLE_COLOR, thickness=th)
    img.draw_line(cx, 0, cx, H - 1, color=RETICLE_COLOR, thickness=th)

    for dx, tick in ((cx - d1, short_tick), (cx + d1, short_tick), (cx - d2, long_tick), (cx + d2, long_tick)):
        if 0 <= dx < W:
            img.draw_line(dx, cy - tick, dx, cy + tick, color=RETICLE_COLOR, thickness=th)

    for dy, tick in ((cy - d1, short_tick), (cy + d1, short_tick), (cy - d2, long_tick), (cy + d2, long_tick)):
        if 0 <= dy < H:
            img.draw_line(max(0, cx - tick), dy, min(W - 1, cx + tick), dy, color=RETICLE_COLOR, thickness=th)


def serial_emit(tag, status=None, sheet_defects=None):
    st = last_status if status is None else status
    sd = last_count if sheet_defects is None else sheet_defects
    print(
        '@%s,{"line":"%s","sheet":%d,"status":"%s","sheet_defects":%d,"ok":%d,"ng":%d,"total":%d,"total_defects":%d}'
        % (tag, LINE_ID, sheet_no, st, sd, ok_sheets, ng_sheets, ok_sheets + ng_sheets, total_defects)
    )


def reset_counters(source="KEY"):
    global total_sum, total_defects, last_count, sheet_no, ok_sheets, ng_sheets
    global last_status, hud_msg

    total_sum = 0
    total_defects = 0
    last_count = 0
    sheet_no = 0
    ok_sheets = 0
    ng_sheets = 0
    last_status = "-"
    hud_msg = "SUM cleared"
    print("-> [RESET:%s] รีเซ็ตประวัติยอดรวมบนบอร์ดกลับเป็น 0" % source)
    serial_emit("RESET", status="-", sheet_defects=0)


def commit(count, why):
    global total_sum, total_defects, last_count, sheet_no, ok_sheets, ng_sheets
    global last_status, hud_msg, EVENT_SEQ

    sheet_no += 1
    EVENT_SEQ += 1
    last_count = count

    if count == 0:
        ok_sheets += 1
        total_sum = ok_sheets + ng_sheets
        last_status = "OK"
        hud_msg = "Sheet #%d OK" % sheet_no
        print("-> [%s] Sheet #%d | Status: OK | Glow: 0 | TOTAL = %d (OK:%d, NG:%d) | Defects = %d"
              % (why, sheet_no, total_sum, ok_sheets, ng_sheets, total_defects))
    else:
        ng_sheets += 1
        total_sum = ok_sheets + ng_sheets
        total_defects += count
        last_status = "NG"
        hud_msg = "Sheet #%d NG(%d)" % (sheet_no, count)
        print("-> [%s] Sheet #%d | Status: NG | Glow: %d | TOTAL = %d (OK:%d, NG:%d) | Defects = %d"
              % (why, sheet_no, count, total_sum, ok_sheets, ng_sheets, total_defects))

    serial_emit("DATA")
    enqueue_ingest(count, EVENT_SEQ)


def update_layout(w, h):
    global W, H, MY_ROI, MIN_PIXELS, MERGE_GAP, UI
    W, H = int(w), int(h)

    sx = W / float(BASE_W)
    sy = H / float(BASE_H)
    sf = min(sx, sy)
    px = lambda v: int(v * sx)
    py = lambda v: int(v * sy)
    pf = lambda v: max(12, int(v * sf))

    MIN_PIXELS = max(100, int(BASE_MIN_PIXELS * (W * H) / float(UV_REF_W * UV_REF_H)))
    MERGE_GAP = max(5, int(BASE_MERGE_GAP * (W / float(UV_REF_W))))

    if USE_CENTER_ROI:
        cx = W // 2
        cy = H // 2
        d2 = W // 4
        x1 = max(px(8), cx - d2)
        y1 = max(py(8), cy - d2)
        x2 = min(W - px(8), cx + d2)
        y2 = min(H - py(8), cy + d2)
        MY_ROI = (x1, y1, max(10, x2 - x1), max(10, y2 - y1))
    else:
        MY_ROI = (px(8), py(8), W - px(16), H - py(16))

    # กล่อง UI กะทัดรัดมุมซ้ายบน (Sheet No. + Status + OK / NG / Total / Defect)
    box_w = px(198)
    box_x = px(10)
    box_y = py(10)
    hdr_h = py(34)
    row_h = py(28)
    box_h = hdr_h + row_h * 4 + py(8)

    UI = {
        "th": max(1, int(2 * sf)),
        "box_th": max(2, int(3 * sf)),
        "cross_sz": max(8, int(12 * sf)),
        "lbl_off": max(20, int(24 * sf)),
        "f18": pf(18),
        "f16": pf(16),
        "f20": pf(20),
        "bx": box_x, "by": box_y, "bw": box_w, "bh": box_h,
        "hdr_h": hdr_h, "row_h": row_h,
        "lx": box_x + px(12),
        "vx": box_x + px(118),
        "pad_t": py(7),
        "pad_r": py(5),
    }


def draw_hud(img):
    """วาดกรอบ UI กะทัดรัดมุมซ้ายบน: Sheet No., Status, OK, NG, Total, Defect"""
    u = UI
    bx, by, bw, bh = u["bx"], u["by"], u["bw"], u["bh"]
    hdr_h, row_h = u["hdr_h"], u["row_h"]
    lx, vx = u["lx"], u["vx"]

    # พื้นหลังกล่อง + ขอบ
    img.draw_rectangle(bx, by, bw, bh, color=(26, 30, 36), fill=True)
    img.draw_rectangle(bx, by, bw, bh, color=(110, 118, 130), thickness=u["th"])

    # แถบหัวกล่องแสดง Sheet No. และสถานะใบล่าสุด
    if last_status == "OK":
        hdr_col = (0, 165, 55)
        st_txt = "OK"
    elif last_status == "NG":
        hdr_col = (220, 40, 40)
        st_txt = "NG (%d)" % last_count
    else:
        hdr_col = (85, 92, 102)
        st_txt = "WAIT"

    img.draw_rectangle(bx, by, bw, hdr_h, color=hdr_col, fill=True)
    img.draw_string_advanced(lx, by + u["pad_t"], u["f18"], "#%d  %s" % (sheet_no, st_txt), color=(255, 255, 255))

    # แถวข้อมูล: OK, NG, Total, Defect
    rows = (
        ("OK", str(ok_sheets), (80, 255, 130)),
        ("NG", str(ng_sheets), (255, 100, 100)),
        ("Total", str(ok_sheets + ng_sheets), (255, 240, 80)),
        ("Defect", str(total_defects), (255, 185, 70)),
    )
    y0 = by + hdr_h + u["pad_r"]
    for idx, (label, val, col) in enumerate(rows):
        ry = y0 + idx * row_h
        if idx > 0:
            img.draw_line(bx + 6, ry - 2, bx + bw - 6, ry - 2, color=(58, 64, 74))
        img.draw_string_advanced(lx, ry + 2, u["f18"], label, color=col)
        img.draw_string_advanced(vx, ry + 2, u["f20"], val, color=(255, 255, 255))


def render_frame_ui(img, glow_targets, include_hud=True):
    """วาดกรอบ ROI, เส้นเล็ง, กรอบจุด UV และ (ถ้าเปิด) UI มุมซ้ายบน"""
    img.draw_rectangle(MY_ROI, color=(100, 150, 255), thickness=1)
    draw_reticle(img)
    draw_glow_targets(img, glow_targets)
    if include_hud:
        draw_hud(img)


def _has_lcd3_5():
    if TOUCH is None:
        return False
    try:
        tp = TOUCH(0)
        tp.read(1)
        return True
    except BaseException as e:
        print("LCD 3.5 touch probe failed (%s)" % e)
        return False


def _init_lcd3_5():
    if not _has_lcd3_5():
        raise RuntimeError("LCD 3.5 not detected")
    Display.init(Display.ST7701, width=BASE_W, height=BASE_H, to_ide=TO_IDE, quality=50)


def init_display():
    if DISPLAY_MODE == "hdmi":
        Display.init(Display.LT9611, to_ide=TO_IDE)
        return "HDMI (LT9611)", 1920, 1080
    if DISPLAY_MODE == "lcd3_5":
        Display.init(Display.ST7701, width=BASE_W, height=BASE_H, to_ide=TO_IDE, quality=50)
        return "LCD 3.5 (ST7701)", BASE_W, BASE_H
    if DISPLAY_MODE == "virt":
        Display.init(Display.VIRT, BASE_W, BASE_H, to_ide=True)
        return "IDE (VIRT)", BASE_W, BASE_H

    for name, w, h, fn in (
        ("HDMI (LT9611)", 1920, 1080, lambda: Display.init(Display.LT9611, to_ide=TO_IDE)),
        ("LCD 3.5 (ST7701)", BASE_W, BASE_H, _init_lcd3_5),
        ("IDE (VIRT)", BASE_W, BASE_H, lambda: Display.init(Display.VIRT, BASE_W, BASE_H, to_ide=True)),
    ):
        try:
            fn()
            return name, w, h
        except BaseException as e:
            print("Display %s unavailable (%s)" % (name, e))
            try:
                Display.deinit()
            except Exception:
                pass
    raise RuntimeError("No display backend available")


# ===================== 2. เริ่มต้นฮาร์ดแวร์และลูปรอ Trigger =====================
def run():
    global WORKER_STOP
    print("[APP] Started UV LDR Trigger v%s | Line: %s" % (APP_VERSION, LINE_ID))
    sensor = None
    led = None
    ext_led = None
    try:
        os.exitpoint(os.EXITPOINT_ENABLE)
        shot_id = 0
        if SAVE_PHOTO:
            ensure_dir(SAVE_DIR)
            shot_id = next_shot_id(SAVE_DIR)

        if ENABLE_SERVER:
            ensure_dir("/data")
            _load_queue_from_disk()
            wifi_connect(max_tries=2)
            if HEARTBEAT_SEC > 0:
                enqueue_heartbeat()
            _thread.start_new_thread(server_worker_loop, ())

        fpioa = FPIOA()
        fpioa.set_function(52, FPIOA.GPIO52)
        fpioa.set_function(21, FPIOA.GPIO21)
        fpioa.set_function(EXT_LED_IO, getattr(FPIOA, "GPIO%d" % EXT_LED_IO))
        led = Pin(52, Pin.OUT)
        ext_led = Pin(EXT_LED_IO, Pin.OUT)
        KEY = Pin(21, Pin.IN, Pin.PULL_UP)
        led.value(0)
        ext_led.value(0)
        adc = ADC(0)  # Pin 32 (ADC0)

        sensor = Sensor()
        sensor.reset()

        active_display, disp_w, disp_h = init_display()
        update_layout(disp_w, disp_h)
        sensor.set_framesize(width=W, height=H)
        sensor.set_pixformat(Sensor.RGB565)

        if LOCK_EXPOSURE:
            try:
                sensor.set_auto_exposure(False, exposure=EXPOSURE_US)
                sensor.set_auto_whitebal(False)
            except Exception as e:
                print("Exposure lock skip:", e)

        MediaManager.init()
        sensor.run()

        serial_poll = None
        if uselect is not None:
            try:
                serial_poll = uselect.poll()
                serial_poll.register(sys.stdin, uselect.POLLIN)
            except Exception:
                serial_poll = None

        threshold_v = calibrate_ldr_threshold(adc)
        print("Ready:", LINE_ID, "| Display:", active_display, "(%dx%d)" % (W, H),
              "| Snapshot Mode | THRESHOLD=%.2fV | ROI:" % threshold_v, MY_ROI, "| min_px:", MIN_PIXELS)
        serial_emit("READY")

        # แสดงภาพนิ่งตั้งต้น 1 เฟรมบนจอ IDE แล้วปล่อยคืนบัฟเฟอร์ทันที (ไม่ค้างตัวแปรภาพไว้กัน VB เต็ม)
        if not LIVE_PREVIEW:
            boot_img = capture_fresh_frame(sensor, FLUSH_FRAMES)
            render_frame_ui(boot_img, [])
            show_still_on_display(boot_img)
            del boot_img
            gc.collect()

        ldr_triggered = False
        loop_idx = 0
        last_hb_ms = time.ticks_ms()

        while True:
            os.exitpoint()
            now = time.ticks_ms()
            volt = read_ldr_volt(adc)

            if ENABLE_SERVER and HEARTBEAT_SEC > 0 and time.ticks_diff(now, last_hb_ms) >= HEARTBEAT_SEC * 1000:
                last_hb_ms = now
                enqueue_heartbeat()

            trig_source = None
            need_redraw_still = False

            # 1) ตรวจ Trigger จาก LDR (บังแสงจนแรงดันสูงกว่า threshold_v)
            if (not ldr_triggered) and volt > threshold_v:
                ldr_triggered = True
                trig_source = "LDR"
            elif ldr_triggered and volt < (threshold_v - HYSTERESIS):
                ldr_triggered = False
                print("-> [LDR] Ready for next trigger (V=%.2fV < %.2fV)" % (volt, threshold_v - HYSTERESIS))

            # 2) ตรวจปุ่ม KEY (GPIO21): กดสั้น = Snap & นับทันที, กดค้าง 2 วิ = รีเซ็ตยอดรวม + Calibrate แสงห้องใหม่
            if KEY.value() == 0:
                t_down = time.ticks_ms()
                time.sleep_ms(15)
                if KEY.value() == 0:
                    while KEY.value() == 0:
                        os.exitpoint()
                        time.sleep_ms(10)
                    held = time.ticks_diff(time.ticks_ms(), t_down)
                    if held >= LONG_PRESS_MS:
                        reset_counters("KEY")
                        threshold_v = calibrate_ldr_threshold(adc)
                        ldr_triggered = False
                        need_redraw_still = True
                    else:
                        trig_source = "KEY"

            # 3) รับคำสั่งผ่าน Serial Terminal (STATUS / RESET)
            if serial_poll is not None:
                try:
                    if serial_poll.poll(0):
                        cmd = sys.stdin.readline().strip().upper()
                        if cmd == "STATUS":
                            serial_emit("STATUS")
                        elif cmd == "RESET":
                            reset_counters("SERIAL")
                            need_redraw_still = True
                except Exception:
                    pass

            # 4) เมื่อเกิด Trigger -> Snap 1 เฟรมสด + นับ UV + เซฟภาพ + ส่งขึ้นจอ IDE
            if trig_source is not None:
                img = capture_fresh_frame(sensor, 1 if LIVE_PREVIEW else FLUSH_FRAMES)

                # ตรวจจับสีเรืองแสง UV บนภาพดิบก่อนวาดกราฟิก
                glow_targets = detect_glow_targets(img)
                num = len(glow_targets)

                # บันทึกภาพดิบ (ถ้าเปิด SAVE_PHOTO)
                if SAVE_PHOTO:
                    shot_id += 1
                    tag_st = "OK" if num == 0 else ("NG%d" % num)
                    shot_path = "%s/shot_%04d_s%d_%s.jpg" % (SAVE_DIR, shot_id, sheet_no + 1, tag_st)
                    img.save(shot_path, quality=JPG_QUALITY)
                    print("   Saved raw photo:", shot_path)

                # อัปเดตยอดนับ OK/NG และส่ง @DATA ออก Serial
                commit(num, trig_source)

                # ส่งสัญญาณ LED ที่ IO2 เป็นพัลส์ 50ms เฉพาะตอนเจอ UV (num > 0)
                if num > 0:
                    ext_led.value(1)
                    time.sleep_ms(EXT_LED_MS)
                    ext_led.value(0)

                # วาดเฉพาะกรอบ ROI + เส้นเล็ง + กรอบจุด UV ก่อนส่งขึ้น Server (ไม่มีกล่อง UI มุมซ้ายบน)
                led.value(1)
                render_frame_ui(img, glow_targets, include_hud=False)
                if ENABLE_SERVER and SEND_FRAME:
                    try:
                        img.save(FRAME_TMP_PATH, quality=FRAME_JPG_Q)
                        with open(FRAME_TMP_PATH, "rb") as f:
                            jpg_bytes = f.read()
                        if len(jpg_bytes) > 2 and jpg_bytes[0] == 0xFF and jpg_bytes[1] == 0xD8:
                            enqueue_frame(jpg_bytes)
                    except Exception as e:
                        print("Frame encode err:", e)

                # ค่อยวาดกล่อง UI มุมซ้ายบนสำหรับแสดงบนจอ IDE / LCD ของบอร์ด
                draw_hud(img)
                show_still_on_display(img)
                del img
                time.sleep_ms(80)
                led.value(0)
                gc.collect()

            elif LIVE_PREVIEW:
                img = sensor.snapshot()
                glow_targets = detect_glow_targets(img)
                ext_led.value(1 if len(glow_targets) > 0 else 0)
                render_frame_ui(img, glow_targets)
                Display.show_image(img)
                del img
            else:
                # ถ้าเพิ่งสั่ง RESET ในโหมด Snapshot ให้จับภาพอัปเดต UI รีเซ็ตและดับ LED IO2
                if need_redraw_still:
                    ext_led.value(0)
                    rst_img = capture_fresh_frame(sensor, FLUSH_FRAMES)
                    render_frame_ui(rst_img, [])
                    show_still_on_display(rst_img)
                    del rst_img
                    gc.collect()

                # โหมดรอเงียบ (ไม่สตรีม Live และไม่พ่น log ระหว่างรอ) เช็ก LDR ทุก 30ms
                time.sleep_ms(30)

            loop_idx += 1
            if loop_idx % 200 == 0:
                gc.collect()

    except KeyboardInterrupt:
        print("ผู้ใช้หยุดโปรแกรม")
    except BaseException as e:
        print("Error:", e)
    finally:
        WORKER_STOP = True
        if led is not None:
            try:
                led.value(0)
            except Exception:
                pass
        if ext_led is not None:
            try:
                ext_led.value(0)
            except Exception:
                pass
        try:
            if sensor is not None:
                sensor.stop()
        except Exception:
            pass
        try:
            Display.deinit()
        except Exception:
            pass
        try:
            os.exitpoint(os.EXITPOINT_ENABLE_SLEEP)
        except Exception:
            pass
        time.sleep_ms(100)
        try:
            MediaManager.deinit()
        except Exception:
            pass
        print("ปิดระบบเรียบร้อย | ตรวจสอบสะสมทั้งหมด: %d แผ่น (OK: %d, NG: %d) | Defects สะสม: %d"
              % (ok_sheets + ng_sheets, ok_sheets, ng_sheets, total_defects))

if __name__ == "__main__":
    run()
