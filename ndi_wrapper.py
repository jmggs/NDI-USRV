"""
NDI Wrapper - NDI SDK via ctypes.

- NDI SDK 6
- Video BGRA
- Audio float32 planar
- Buffers reutilizaveis por sender
- Envio sincrono
- Modo MOCK
"""

import ctypes
import logging
import os
import time

log = logging.getLogger("ndi_wrapper")

MOCK_MODE = os.environ.get("NDI_MOCK", "0") == "1"


# ============================================================
# NDI STRUCTURES
# ============================================================

class NDIlib_send_create_t(ctypes.Structure):
    _fields_ = [
        ("p_ndi_name", ctypes.c_char_p),
        ("p_groups", ctypes.c_char_p),
        ("clock_video", ctypes.c_bool),
        ("clock_audio", ctypes.c_bool),
    ]


class NDIlib_video_frame_v2_t(ctypes.Structure):
    _fields_ = [
        ("xres", ctypes.c_int),
        ("yres", ctypes.c_int),
        ("FourCC", ctypes.c_int),
        ("frame_rate_N", ctypes.c_int),
        ("frame_rate_D", ctypes.c_int),
        ("picture_aspect_ratio", ctypes.c_float),
        ("frame_format_type", ctypes.c_int),
        ("timecode", ctypes.c_int64),
        ("p_data", ctypes.c_void_p),
        ("line_stride_or_size", ctypes.c_int),
        ("p_metadata", ctypes.c_char_p),
        ("timestamp", ctypes.c_int64),
    ]


class NDIlib_audio_frame_v3_t(ctypes.Structure):
    _fields_ = [
        ("sample_rate", ctypes.c_int),
        ("no_channels", ctypes.c_int),
        ("no_samples", ctypes.c_int),
        ("timecode", ctypes.c_int64),
        ("FourCC", ctypes.c_int),
        ("p_data", ctypes.c_void_p),
        ("channel_stride_or_data_size", ctypes.c_int),
        ("p_metadata", ctypes.c_char_p),
        ("timestamp", ctypes.c_int64),
    ]


FOURCC_VIDEO_BGRA = 0x41524742
FOURCC_AUDIO_FLTP = 0x70544C46

NDI_TIMECODE_SYNTHESIZE = -9223372036854775808

_lib = None


# ============================================================
# SDK INITIALIZATION
# ============================================================

def _try_load():
    global _lib

    if MOCK_MODE:
        log.info("NDI MOCK mode enabled")
        return

    candidates = [
        "libndi.so.6",
        "libndi.so",
        "/usr/local/lib/libndi.so.6",
        "/usr/local/lib/libndi.so",
    ]

    for name in candidates:
        try:
            lib = ctypes.CDLL(name)

            lib.NDIlib_initialize.restype = ctypes.c_bool
            lib.NDIlib_initialize.argtypes = []

            lib.NDIlib_destroy.restype = None
            lib.NDIlib_destroy.argtypes = []

            lib.NDIlib_send_create.restype = ctypes.c_void_p
            lib.NDIlib_send_create.argtypes = [
                ctypes.POINTER(NDIlib_send_create_t)
            ]

            lib.NDIlib_send_destroy.restype = None
            lib.NDIlib_send_destroy.argtypes = [
                ctypes.c_void_p
            ]

            lib.NDIlib_send_send_video_v2.restype = None
            lib.NDIlib_send_send_video_v2.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(NDIlib_video_frame_v2_t)
            ]

            lib.NDIlib_send_send_audio_v3.restype = None
            lib.NDIlib_send_send_audio_v3.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(NDIlib_audio_frame_v3_t)
            ]

            if not lib.NDIlib_initialize():
                raise RuntimeError(
                    "NDIlib_initialize failed"
                )

            _lib = lib

            log.info("NDI SDK loaded: %s", name)
            return

        except Exception as e:
            log.debug("NDI load attempt %s: %s", name, e)

    log.warning("NDI SDK unavailable - MOCK mode")


# ============================================================
# NDI SENDER
# ============================================================

class NDISender:

    def __init__(self, name: str, clock_video: bool = True):

        self.name = name

        self._handle = None
        self._mock = MOCK_MODE or (_lib is None)

        self._frame_count = 0
        self._last_log = 0.0

        # Reusable buffers
        self._buf = None
        self._buf_size = 0

        self._abuf = None
        self._abuf_size = 0

        if not self._mock:
            try:
                sc = NDIlib_send_create_t()

                sc.p_ndi_name = name.encode("utf-8")
                sc.p_groups = None

                sc.clock_video = clock_video
                sc.clock_audio = False

                self._handle = _lib.NDIlib_send_create(
                    ctypes.byref(sc)
                )

                if not self._handle:
                    raise RuntimeError(
                        "NDIlib_send_create returned NULL"
                    )

                log.info("NDI sender created: %s", name)

            except Exception as e:
                log.error(
                    "Failed to create sender %s: %s",
                    name,
                    e
                )

                self._mock = True

    # ========================================================
    # BUFFER MANAGEMENT
    # ========================================================

    def _ensure_video_buffer(self, size):

        if self._buf is None or self._buf_size < size:

            self._buf = ctypes.create_string_buffer(size)
            self._buf_size = size

            log.debug(
                "Video buffer allocated: %s bytes",
                size
            )

    def _ensure_audio_buffer(self, size):

        if self._abuf is None or self._abuf_size < size:

            self._abuf = ctypes.create_string_buffer(size)
            self._abuf_size = size

            log.debug(
                "Audio buffer allocated: %s bytes",
                size
            )

    # ========================================================
    # VIDEO
    # ========================================================

    def send_video(
        self,
        frame_bgra: bytes,
        width: int,
        height: int,
        fps_n: int = 25,
        fps_d: int = 1
    ):

        if self._mock:
            self._mock_log("video", width, height)
            self._frame_count += 1
            return

        expected_size = width * height * 4

        if len(frame_bgra) != expected_size:
            raise ValueError(
                "Invalid BGRA frame size: "
                f"{len(frame_bgra)} != {expected_size}"
            )

        # Allocate only when required
        self._ensure_video_buffer(expected_size)

        # Copy into existing buffer
        ctypes.memmove(
            self._buf,
            frame_bgra,
            expected_size
        )

        vf = NDIlib_video_frame_v2_t()

        vf.xres = width
        vf.yres = height

        vf.FourCC = FOURCC_VIDEO_BGRA

        vf.frame_rate_N = fps_n
        vf.frame_rate_D = fps_d

        vf.picture_aspect_ratio = width / height
        vf.frame_format_type = 1

        vf.timecode = NDI_TIMECODE_SYNTHESIZE

        vf.p_data = ctypes.addressof(self._buf)

        vf.line_stride_or_size = width * 4

        vf.p_metadata = None
        vf.timestamp = 0

        # Synchronous send
        _lib.NDIlib_send_send_video_v2(
            self._handle,
            ctypes.byref(vf)
        )

        self._frame_count += 1

    # ========================================================
    # AUDIO
    # ========================================================

    def send_audio(
        self,
        samples_f32_planar: bytes,
        num_channels: int,
        num_samples: int,
        sample_rate: int = 48000
    ):

        if self._mock:
            return

        expected_size = (
            num_channels * num_samples * 4
        )

        if len(samples_f32_planar) != expected_size:
            raise ValueError(
                "Invalid audio buffer size: "
                f"{len(samples_f32_planar)} != {expected_size}"
            )

        self._ensure_audio_buffer(expected_size)

        ctypes.memmove(
            self._abuf,
            samples_f32_planar,
            expected_size
        )

        af = NDIlib_audio_frame_v3_t()

        af.sample_rate = sample_rate
        af.no_channels = num_channels
        af.no_samples = num_samples

        af.timecode = NDI_TIMECODE_SYNTHESIZE

        af.FourCC = FOURCC_AUDIO_FLTP

        af.p_data = ctypes.addressof(self._abuf)

        af.channel_stride_or_data_size = (
            num_samples * 4
        )

        af.p_metadata = None
        af.timestamp = 0

        _lib.NDIlib_send_send_audio_v3(
            self._handle,
            ctypes.byref(af)
        )

    # ========================================================
    # CLEANUP
    # ========================================================

    def destroy(self):

        if self._handle and not self._mock:
            try:
                _lib.NDIlib_send_destroy(
                    self._handle
                )
            except Exception:
                log.exception(
                    "Failed to destroy NDI sender"
                )

        self._handle = None

        self._buf = None
        self._buf_size = 0

        self._abuf = None
        self._abuf_size = 0

    # ========================================================
    # STATUS
    # ========================================================

    @property
    def frame_count(self):
        return self._frame_count

    def _mock_log(self, kind, *args):

        now = time.time()

        if now - self._last_log > 5:
            log.debug(
                "[MOCK] %s: %s %s",
                self.name,
                kind,
                args
            )

            self._last_log = now


# ============================================================
# GLOBAL FUNCTIONS
# ============================================================

def initialize():
    _try_load()


def shutdown():

    global _lib

    if _lib:
        try:
            _lib.NDIlib_destroy()
        except Exception:
            log.exception("NDI SDK shutdown failed")

        _lib = None
