"""
NDI-USRV - SMPTE LTC Generator

Frame rates (non-drop): 23.976, 24, 25, 29.97, 30, 50, 59.94, 60.
Sample rate 48000 Hz. CH1: LTC, CH2: identical LTC. Stereo float32 planar.

Samples per frame are exact for every rate. At 29.97 and 59.94 the count
alternates between two lengths so the average matches the real rate.

LTC word layout (SMPTE 12M / ST 12-1):
    24 and 30 fps      bit 27 = polarity correction (even number of ones)
    25 fps             bit 59 = polarity correction (PAL layout)
    50 fps             frame pairs: frame field holds floor(frame/2),
                       bit 59 carries the frame LSB (PAL layout)
    60 fps             frame pairs: frame field holds floor(frame/2),
                       bit 27 carries the frame LSB

Time reference:
    A frame counter that advances at the real frame rate, kept modulo one
    day of labels, and compared with the local clock at the same rate.
    Integer rates therefore show time of day. Fractional rates run at their
    real rate, so they drift from the clock the way non-drop timecode does.
    If the counter drifts more than one second from the clock (clock step,
    DST change) it is re-synchronised and a warning is logged.
"""

import logging
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("ltc")


# ============================================================
# CONFIGURATION
# ============================================================

LTC_SAMPLE_RATE = 48000
LTC_BITS = 80
LTC_SYNC = 0x3FFD
LTC_LEVEL_DBFS = -18.0

LTC_AMPLITUDE = (
    10 ** (LTC_LEVEL_DBFS / 20.0)
)

# Nominal frame rates the LTC word can carry
LTC_NOMINAL_RATES = (24, 25, 30, 50, 60)

SECONDS_PER_DAY = 24 * 60 * 60

# Re-synchronise to the clock when the counter drifts further than this
RESYNC_THRESHOLD_SECONDS = 1.0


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

def _fps_text(fps_n, fps_d):

    """Frame rate as shown on screen: 25, 29.97, 59.94, ..."""

    if fps_d == 1:
        return str(fps_n)

    return f"{fps_n / fps_d:.3f}".rstrip("0").rstrip(".")


def _ltc_layout(nominal):

    """
    (polarity bit, frame-pair encoding) for a nominal frame rate.
    PAL layout (25 and 50 fps) uses bit 59, the others bit 27.
    Above 30 fps the word carries frame pairs.
    """

    polarity_bit = 59 if nominal in (25, 50) else 27

    return polarity_bit, nominal > 30


def _build_ltc_word(h, m, s, f, nominal=25):

    """
    Build an 80-bit SMPTE LTC frame.

    f is the frame label, 0 .. nominal-1. Above 30 fps the word carries
    frame pairs: the frame field holds f // 2 and the polarity bit
    position carries the least significant bit of f.
    """

    if not (
        0 <= h <= 23
        and 0 <= m <= 59
        and 0 <= s <= 59
        and 0 <= f < nominal
    ):
        raise ValueError("Invalid LTC timecode")

    polarity_bit, frame_pair = _ltc_layout(nominal)

    bits = [0] * LTC_BITS

    def pack(value, start, count):

        for i in range(count):
            bits[start + i] = (
                value >> i
            ) & 1

    if frame_pair:
        word_frame = f // 2
        frame_lsb = f & 1
    else:
        word_frame = f

    # Frames
    pack(word_frame % 10, 0, 4)
    pack(word_frame // 10, 8, 2)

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

    # SMPTE sync word, transmitted most significant bit first
    # (bit 64 first): 0011 1111 1111 1101
    for i in range(16):
        bits[64 + i] = (
            LTC_SYNC >> (15 - i)
        ) & 1

    if frame_pair:
        bits[polarity_bit] = frame_lsb
    else:
        # Polarity correction: even number of one bits in the word
        bits[polarity_bit] = 0
        bits[polarity_bit] = sum(bits) & 1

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

        if sample_rate != LTC_SAMPLE_RATE:
            raise ValueError(
                "LTC generator requires 48000 Hz"
            )

        if drop_frame:
            raise ValueError(
                "Drop-frame timecode is not supported"
            )

        fps_n = int(fps_n)
        fps_d = int(fps_d)

        if fps_n <= 0 or fps_d <= 0:
            raise ValueError(
                "Invalid frame rate"
            )

        self.nominal = round(fps_n / fps_d)

        if self.nominal not in LTC_NOMINAL_RATES:
            raise ValueError(
                f"LTC generator does not support {fps_n}/{fps_d} fps"
            )

        self.width = width
        self.height = height

        self.fps_n = fps_n
        self.fps_d = fps_d

        self.sample_rate = LTC_SAMPLE_RATE

        self.drop_frame = False

        self.label = label or "LTC OUTPUT"

        self.use_gpu = use_gpu

        self._fps_text = _fps_text(fps_n, fps_d)

        self.encoder = BiphaseEncoder()

        # Shared frame state
        self._current_frame = None
        self._audio_pending = False

        # Video frames generated so far (audio of frame k follows video of frame k)
        self._video_seq = 0

        # Frame counter (labels since the start of the day)
        self._frame_index = None
        self.resync_count = 0

        self._last_samples = self._samples_for(0)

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

        # Static parts of the picture, drawn once
        self._template = self._build_template()

    # ========================================================
    # AUDIO SAMPLES PER FRAME
    # ========================================================

    def _samples_for(self, k):

        """
        Audio samples for video frame k. The cumulative count is exact,
        so fractional rates never drift.
        """

        rate = LTC_SAMPLE_RATE * self.fps_d

        return (
            (rate * (k + 1)) // self.fps_n
            - (rate * k) // self.fps_n
        )

    # ========================================================
    # TIME REFERENCE
    # ========================================================

    @staticmethod
    def _reference_index(nominal, fps_n, fps_d):

        """
        Local time as a frame count at the real frame rate, modulo one day
        of labels. The counter advances at the same real rate, so the two
        stay aligned without correction.
        """

        now_ns = time.time_ns()

        offset_s = time.localtime(
            now_ns // 1_000_000_000
        ).tm_gmtoff

        local_ns = now_ns + offset_s * 1_000_000_000

        frames = (
            local_ns * fps_n
        ) // (fps_d * 1_000_000_000)

        return frames % (nominal * SECONDS_PER_DAY)

    @staticmethod
    def _index_to_hmsf(index, nominal):

        index %= nominal * SECONDS_PER_DAY

        f = index % nominal
        index //= nominal

        s = index % 60
        index //= 60

        m = index % 60
        h = index // 60

        return (h, m, s, f)

    def _advance_counter(self):

        """
        Advance the counter by exactly one frame, re-synchronising
        if it drifts more than RESYNC_THRESHOLD_SECONDS from the clock.
        """

        modulus = self.nominal * SECONDS_PER_DAY

        ref = self._reference_index(
            self.nominal,
            self.fps_n,
            self.fps_d
        )

        if self._frame_index is None:
            self._frame_index = ref
            return

        self._frame_index = (
            self._frame_index + 1
        ) % modulus

        # Signed drift of the clock relative to the counter,
        # wrapped to +/- half a day
        drift = (
            (ref - self._frame_index + modulus // 2)
            % modulus
        ) - modulus // 2

        threshold = (
            self.fps_n / self.fps_d
        ) * RESYNC_THRESHOLD_SECONDS

        if abs(drift) > threshold:

            log.warning(
                "LTC counter drifted %+d frames from the clock; "
                "re-synchronising",
                drift,
            )

            self._frame_index = ref
            self.resync_count += 1

    # ========================================================
    # FRAME CONTROL
    # ========================================================

    def _next_frame(self):

        """
        Advance the counter and use one timecode for video and audio.
        """

        self._advance_counter()

        self._video_seq += 1

        self._current_frame = (
            self._index_to_hmsf(self._frame_index, self.nominal)
        )

        self._audio_pending = True

        return self._current_frame

    # ========================================================
    # AUDIO
    # ========================================================

    def get_audio_frame(self):

        if self._current_frame is None or not self._audio_pending:

            count = self._samples_for(self._video_seq)
            self._last_samples = count

            return np.zeros(
                2 * count,
                dtype=np.float32
            ).tobytes()

        count = self._samples_for(self._video_seq - 1)

        h, m, s, f = self._current_frame

        bits = _build_ltc_word(
            h, m, s, f, self.nominal
        )

        ltc = self.encoder.encode(
            bits,
            count
        )

        ltc *= LTC_AMPLITUDE

        # Stereo planar:
        # CH1 = LTC
        # CH2 = identical LTC

        stereo = np.concatenate(
            (ltc, ltc)
        ).astype(np.float32)

        self._audio_pending = False
        self._last_samples = count

        return stereo.tobytes()

    # ========================================================
    # VIDEO
    # ========================================================

    def _build_template(self):

        """
        Draw everything that does not depend on the timecode.
        Label and bit captions sit at fixed positions, so they are
        drawn once here and copied for every frame.
        """

        W = self.width
        H = self.height

        img = Image.new("RGBA", (W, H), C_BG)
        draw = ImageDraw.Draw(img)

        cx = W // 2

        draw.text(
            (cx, int(H * 0.04)),
            self.label.upper(),
            font=self._f_lbl,
            fill=C_WHITE,
            anchor="mt"
        )

        bvx0 = int(W * 0.08)
        bvx1 = int(W * 0.92)
        bvy = H - int(H * 0.16)
        bvh = int(H * 0.07)

        draw.text(
            (bvx0, bvy + bvh + 5),
            "bit 0",
            font=self._f_tiny,
            fill=C_GREY
        )

        draw.text(
            (bvx1 - 28, bvy + bvh + 5),
            "79",
            font=self._f_tiny,
            fill=C_GREY
        )

        return img

    def get_video_frame(self):

        h, m, s, f = self._next_frame()

        W = self.width
        H = self.height

        # Start from the pre-drawn static parts
        img = self._template.copy()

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
        # METADATA (position depends on the digits, so per frame)
        # ----------------------------------------------------

        sep_y = by1 + int(H * 0.025)

        draw.text(
            (cx, sep_y),
            f"{self._fps_text} FPS  |  SMPTE LTC  |  NON DROP FRAME",
            font=self._f_meta,
            fill=C_AMBER,
            anchor="mt"
        )

        draw.text(
            (cx, sep_y + int(H * 0.058)),
            "CH 1: LTC  |  CH 2: LTC  |  48 kHz",
            font=self._f_aud,
            fill=C_GREY,
            anchor="mt"
        )

        # ----------------------------------------------------
        # BIT VISUALIZER
        # ----------------------------------------------------

        bits = _build_ltc_word(
            h, m, s, f, self.nominal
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

        # PIL writes BGRA directly (no numpy channel swap)
        return img.tobytes("raw", "BGRA")

    # ========================================================
    # AUDIO SAMPLE COUNT
    # ========================================================

    @property
    def audio_samples(self):

        """Samples in the audio chunk returned by the last get_audio_frame()."""

        return self._last_samples
