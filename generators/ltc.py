"""
NDI-USRV - SMPTE LTC Generator

Fixed format:
    25 fps
    48000 Hz
    Non-drop-frame

Audio:
    CH1: LTC
    CH2: LTC
    Stereo float32 planar

Video:
    BGRA
    SMPTE timecode display

Time reference:
    Local Ubuntu system clock

Features:
    80-bit LTC frame
    BCD timecode
    SMPTE sync word
    Biphase-mark encoding
    25 fps phase correction at bit 59
    Continuous output polarity
    Shared video/audio timecode
"""

import math
import time
import datetime

import numpy as np
from PIL import Image, ImageDraw, ImageFont


# ============================================================
# CONFIGURATION
# ============================================================

LTC_FPS = 25
LTC_SAMPLE_RATE = 48000
LTC_BITS = 80

LTC_SAMPLES_PER_FRAME = (
    LTC_SAMPLE_RATE // LTC_FPS
)

LTC_SYNC = 0x3FFD

LTC_LEVEL_DBFS = -18.0

LTC_AMPLITUDE = (
    10 ** (LTC_LEVEL_DBFS / 20.0)
)


# ============================================================
# COLORS
# ============================================================

C_BG = (13, 14, 16, 255)
C_GREEN = (57, 255, 110, 255)
C_DIM = (18, 55, 28, 255)
C_AMBER = (200, 160, 20, 255)
C_GREY = (75, 82, 92, 255)
C_WHITE = (210, 215, 220, 255)
C_DARK = (26, 28, 32, 255)


# ============================================================
# FONTS
# ============================================================

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
]


def _font(size):

    size = max(10, int(size))

    for path in FONT_PATHS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue

    return ImageFont.load_default()


# ============================================================
# LTC FRAME
# ============================================================

def _build_ltc_word(h, m, s, f):

    """
    Build an 80-bit SMPTE LTC frame.

    Format:
        25 fps
        Non-drop-frame

    Bit 59:
        Biphase-mark phase correction.
    """

    if not (
        0 <= h <= 23
        and 0 <= m <= 59
        and 0 <= s <= 59
        and 0 <= f <= 24
    ):
        raise ValueError("Invalid LTC timecode")

    bits = [0] * LTC_BITS

    def pack(value, start, count):

        for i in range(count):
            bits[start + i] = (
                value >> i
            ) & 1

    # Frames
    pack(f % 10, 0, 4)
    pack(f // 10, 8, 2)

    # Drop-frame flag disabled
    bits[10] = 0

    # Seconds
    pack(s % 10, 16, 4)
    pack(s // 10, 24, 3)

    # Minutes
    pack(m % 10, 32, 4)
    pack(m // 10, 40, 3)

    # Hours
    pack(h % 10, 48, 4)
    pack(h // 10, 56, 2)

    # SMPTE sync word
    for i in range(16):
        bits[64 + i] = (
            LTC_SYNC >> i
        ) & 1

    # Phase correction for 25 fps.
    # Ensure an even number of one bits.
    bits[59] = sum(bits) & 1

    return bits


# ============================================================
# BIPHASE MARK ENCODER
# ============================================================

class BiphaseEncoder:

    def __init__(self):

        self.level = 1.0

    def encode(self, bits, sample_count):

        """
        Encode one complete LTC frame.

        Preserves signal polarity between frames.
        """

        output = np.empty(
            sample_count,
            dtype=np.float32
        )

        level = self.level

        total_bits = len(bits)

        for i, bit in enumerate(bits):

            start = round(
                i * sample_count / total_bits
            )

            end = round(
                (i + 1) * sample_count / total_bits
            )

            # Transition at start of bit
            level = -level

            if bit == 0:

                output[start:end] = level

            else:

                middle = round(
                    (i + 0.5)
                    * sample_count
                    / total_bits
                )

                output[start:middle] = level

                # Additional transition
                level = -level

                output[middle:end] = level

        self.level = level

        return output


# ============================================================
# LTC GENERATOR
# ============================================================

class LTCGenerator:

    def __init__(
        self,
        width=1920,
        height=1080,
        fps_n=25,
        fps_d=1,
        sample_rate=48000,
        drop_frame=False,
        label="",
        use_gpu=False,
        **kw
    ):

        # This generator is intentionally fixed to 25 fps.
        if fps_n != 25 or fps_d != 1:
            raise ValueError(
                "LTC generator requires 25 fps"
            )

        if sample_rate != 48000:
            raise ValueError(
                "LTC generator requires 48000 Hz"
            )

        if drop_frame:
            raise ValueError(
                "Drop-frame is not supported at 25 fps"
            )

        self.width = width
        self.height = height

        self.fps_n = 25
        self.fps_d = 1

        self.sample_rate = 48000

        self.drop_frame = False

        self.label = label or "LTC OUTPUT"

        self.use_gpu = use_gpu

        self.spf = LTC_SAMPLES_PER_FRAME

        self.encoder = BiphaseEncoder()

        # Shared frame state
        self._current_frame = None
        self._audio_pending = False

        self._silence = np.zeros(
            self.spf * 2,
            dtype=np.float32
        ).tobytes()

        # Font sizes
        H = height

        self._f_tc = _font(
            max(60, H // 9)
        )

        self._f_meta = _font(
            max(22, H // 30)
        )

        self._f_aud = _font(
            max(16, H // 42)
        )

        self._f_lbl = _font(
            max(16, H // 42)
        )

        self._f_tiny = _font(
            max(13, H // 56)
        )

    # ========================================================
    # TIME REFERENCE
    # ========================================================

    def _system_frame(self):

        """
        Obtain the current local system time
        quantized to a 25 fps frame.
        """

        timestamp_ns = time.time_ns()

        seconds = timestamp_ns // 1_000_000_000

        fraction_ns = (
            timestamp_ns % 1_000_000_000
        )

        frame = (
            fraction_ns * LTC_FPS
        ) // 1_000_000_000

        dt = datetime.datetime.fromtimestamp(
            seconds
        )

        return (
            dt.hour,
            dt.minute,
            dt.second,
            int(frame)
        )

    # ========================================================
    # FRAME CONTROL
    # ========================================================

    def _next_frame(self):

        """
        Use one timecode for video and audio.
        """

        self._current_frame = (
            self._system_frame()
        )

        self._audio_pending = True

        return self._current_frame

    # ========================================================
    # AUDIO
    # ========================================================

    def get_audio_frame(self):

        if self._current_frame is None:
            return self._silence

        if not self._audio_pending:
            return self._silence

        h, m, s, f = self._current_frame

        bits = _build_ltc_word(
            h, m, s, f
        )

        ltc = self.encoder.encode(
            bits,
            self.spf
        )

        ltc *= LTC_AMPLITUDE

        # Stereo planar:
        # CH1 = LTC
        # CH2 = identical LTC

        stereo = np.concatenate(
            (ltc, ltc)
        ).astype(np.float32)

        self._audio_pending = False

        return stereo.tobytes()

    # ========================================================
    # VIDEO
    # ========================================================

    def get_video_frame(self):

        h, m, s, f = self._next_frame()

        W = self.width
        H = self.height

        img = Image.new(
            "RGBA",
            (W, H),
            C_BG
        )

        draw = ImageDraw.Draw(img)

        tc = (
            f"{h:02d}:"
            f"{m:02d}:"
            f"{s:02d}:"
            f"{f:02d}"
        )

        # ----------------------------------------------------
        # TIMECODE BOX
        # ----------------------------------------------------

        bb = draw.textbbox(
            (0, 0),
            tc,
            font=self._f_tc
        )

        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]

        pad = int(H * 0.03)

        cx = W // 2
        cy = H // 2

        bx0 = cx - tw // 2 - pad
        bx1 = cx + tw // 2 + pad

        by0 = cy - th // 2 - pad
        by1 = cy + th // 2 + pad

        draw.rectangle(
            (bx0, by0, bx1, by1),
            fill=C_DARK
        )

        draw.rectangle(
            (bx0, by0, bx1, by1),
            outline=C_GREEN,
            width=2
        )

        # Green accent line
        draw.rectangle(
            (
                bx0,
                by0 - 8,
                bx1,
                by0 - 5
            ),
            fill=C_GREEN
        )

        # Center text by visible bounding box
        tx = cx - (bb[0] + bb[2]) / 2
        ty = cy - (bb[1] + bb[3]) / 2

        draw.text(
            (tx + 2, ty + 2),
            tc,
            font=self._f_tc,
            fill=C_DIM
        )

        draw.text(
            (tx, ty),
            tc,
            font=self._f_tc,
            fill=C_GREEN
        )

        # ----------------------------------------------------
        # METADATA
        # ----------------------------------------------------

        sep_y = by1 + int(H * 0.025)

        meta = (
            "25 FPS  |  SMPTE LTC  |  "
            "NON DROP FRAME"
        )

        draw.text(
            (cx, sep_y),
            meta,
            font=self._f_meta,
            fill=C_AMBER,
            anchor="mt"
        )

        # ----------------------------------------------------
        # AUDIO INFORMATION
        # ----------------------------------------------------

        aud = (
            "CH 1: LTC  |  "
            "CH 2: LTC  |  "
            "48 kHz"
        )

        draw.text(
            (
                cx,
                sep_y + int(H * 0.058)
            ),
            aud,
            font=self._f_aud,
            fill=C_GREY,
            anchor="mt"
        )

        # ----------------------------------------------------
        # BIT VISUALIZER
        # ----------------------------------------------------

        bits = _build_ltc_word(
            h, m, s, f
        )

        bvx0 = int(W * 0.08)
        bvx1 = int(W * 0.92)

        bvy = H - int(H * 0.16)
        bvh = int(H * 0.07)

        bvw = (
            bvx1 - bvx0
        ) / LTC_BITS

        for i, bit in enumerate(bits):

            x0 = int(
                bvx0 + i * bvw
            )

            x1 = int(
                bvx0 + (i + 1) * bvw
            )

            draw.rectangle(
                (
                    x0 + 1,
                    bvy,
                    x1 - 1,
                    bvy + bvh
                ),
                fill=(
                    C_GREEN
                    if bit
                    else C_DARK
                )
            )

        draw.text(
            (
                bvx0,
                bvy + bvh + 5
            ),
            "bit 0",
            font=self._f_tiny,
            fill=C_GREY
        )

        draw.text(
            (
                bvx1 - 28,
                bvy + bvh + 5
            ),
            "79",
            font=self._f_tiny,
            fill=C_GREY
        )

        # ----------------------------------------------------
        # LABEL
        # ----------------------------------------------------

        lbl = self.label.upper()

        draw.text(
            (
                cx,
                int(H * 0.04)
            ),
            lbl,
            font=self._f_lbl,
            fill=C_WHITE,
            anchor="mt"
        )

        # ----------------------------------------------------
        # RGBA TO BGRA
        # ----------------------------------------------------

        arr = np.array(
            img,
            dtype=np.uint8
        )

        arr[:, :, :3] = (
            arr[:, :, [2, 1, 0]]
        )

        return arr.tobytes()

    # ========================================================
    # AUDIO SAMPLE COUNT
    # ========================================================

    @property
    def audio_samples(self):

        return self.spf
