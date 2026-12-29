"""
NDI Broadcast Clock - Broadcast Minimal

- Fundo preto
- 60 pontos exteriores com preenchimento progressivo vermelho
- Reset do anel a cada minuto
- 12 pontos interiores vermelhos discretos
- Horas, segundos e data em DSEG7 Classic
- Data no formato DD.MM.AAAA
- Fuso horario em DejaVu Sans
- Texto centrado pela largura de avanco da fonte
- Hora local do servidor Ubuntu
- Resolucao e frame rate configuraveis
- Pip de 1 kHz a cada segundo
- Audio stereo float32 planar
- Video BGRA para NDI
"""

import math
import os
import time
import datetime

import numpy as np
from PIL import Image, ImageDraw, ImageFont


# ============================================================
# CORES
# ============================================================

C_BG = (0, 0, 0, 255)
C_WHITE = (235, 238, 242, 255)
C_GREY = (145, 150, 155, 255)
C_DOT_GREY = (90, 95, 100, 255)
C_RED = (255, 30, 30, 255)
C_RED_SOFT = (155, 38, 38, 255)


# ============================================================
# AUDIO
# ============================================================

PIP_FREQUENCY = 1000.0
PIP_LEVEL_DBFS = -18.0
PIP_DURATION = 0.050
PIP_FADE = 0.005


# ============================================================
# FONTES
# ============================================================

FONT_BOLD = [
    "/usr/share/fonts/truetype/dseg/DSEG7Classic-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]

FONT_MONO = [
    "/usr/share/fonts/truetype/dseg/DSEG7Classic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
]

FONT_REGULAR = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
]


def _font(size, style="regular"):

    size = max(10, int(size))

    if style == "bold":
        paths = FONT_BOLD
    elif style == "mono":
        paths = FONT_MONO
    else:
        paths = FONT_REGULAR

    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue

    return ImageFont.load_default()


# ============================================================
# FUSO HORARIO
# ============================================================

def _get_timezone_name():

    tz_env = os.environ.get("TZ")

    if tz_env:
        return tz_env.lstrip(":")

    try:
        with open("/etc/timezone", "r") as f:
            name = f.read().strip()

        if name:
            return name

    except OSError:
        pass

    try:
        path = os.path.realpath("/etc/localtime")
        marker = "/zoneinfo/"

        if marker in path:
            return path.split(marker, 1)[1]

    except OSError:
        pass

    return (
        datetime.datetime.now()
        .astimezone()
        .tzname()
        or "LOCAL"
    )


# ============================================================
# GERADOR
# ============================================================

class ClockGenerator:

    def __init__(
        self,
        width=1920,
        height=1080,
        fps_n=25,
        fps_d=1,
        sample_rate=48000,
        label="",
        use_gpu=False,
        **kw
    ):

        self.width = width
        self.height = height

        self.fps_n = fps_n
        self.fps_d = fps_d
        self.sample_rate = sample_rate

        self.label = label or "NDI CLOCK"
        self.use_gpu = use_gpu

        self.spf = int(
            round(sample_rate * fps_d / fps_n)
        )

        self._silence = np.zeros(
            self.spf * 2,
            dtype=np.float32
        ).tobytes()

        self._frame_time_ns = None
        self._last_audio_time_ns = None

        self.cx = width // 2
        self.cy = height // 2

        self.radius = int(
            min(width * 0.46, height * 0.46)
        )

        self.pip_amplitude = (
            10 ** (PIP_LEVEL_DBFS / 20.0)
        )

    # ========================================================
    # GEOMETRIA
    # ========================================================

    def _polar(self, radius, degrees):

        angle = math.radians(degrees - 90)

        return (
            self.cx + radius * math.cos(angle),
            self.cy + radius * math.sin(angle)
        )

    def _dot(self, draw, x, y, radius, color):

        draw.ellipse(
            (
                x - radius,
                y - radius,
                x + radius,
                y + radius
            ),
            fill=color
        )

    # ========================================================
    # TEXTO CENTRALIZADO
    # ========================================================

    def _text(
        self,
        draw,
        text,
        y,
        size,
        color,
        max_width=None,
        style="regular"
    ):

        size = max(10, int(size))
        font = _font(size, style)

        if max_width is not None:

            while size > 10:

                bbox = draw.textbbox(
                    (0, 0),
                    text,
                    font=font
                )

                if bbox[2] - bbox[0] <= max_width:
                    break

                size -= 2
                font = _font(size, style)

        # Centrar pela largura de avanco da fonte
        text_width = draw.textlength(text, font=font)

        bbox = draw.textbbox(
            (0, 0),
            text,
            font=font
        )

        x = self.cx - text_width / 2
        y_pos = y - (bbox[1] + bbox[3]) / 2

        draw.text(
            (x, y_pos),
            text,
            font=font,
            fill=color
        )

    # ========================================================
    # ANEL EXTERIOR: 60 SEGUNDOS
    # ========================================================

    def _draw_seconds_ring(self, draw, now):

        R = self.radius
        current_second = now.second

        for second in range(60):

            angle = second * 6

            x, y = self._polar(
                R,
                angle
            )

            if second % 15 == 0:
                dot_radius = max(
                    4,
                    int(R * 0.025)
                )

            elif second % 5 == 0:
                dot_radius = max(
                    3,
                    int(R * 0.020)
                )

            else:
                dot_radius = max(
                    2,
                    int(R * 0.014)
                )

            if second < current_second:
                color = C_RED
            else:
                color = C_DOT_GREY

            self._dot(
                draw,
                x,
                y,
                dot_radius,
                color
            )

    # ========================================================
    # ANEL INTERIOR: 12 HORAS
    # ========================================================

    def _draw_hours_ring(self, draw):

        R = self.radius * 0.93

        dot_radius = max(
            2,
            int(self.radius * 0.012)
        )

        for hour in range(12):

            angle = hour * 30

            x, y = self._polar(
                R,
                angle
            )

            self._dot(
                draw,
                x,
                y,
                dot_radius,
                C_RED_SOFT
            )

    # ========================================================
    # INFORMACAO DIGITAL
    # ========================================================

    def _draw_digital(self, draw, now):

        R = self.radius

        hour = now.strftime("%H:%M")
        seconds = now.strftime("%S")
        date_text = now.strftime("%d.%m.  %Y")
        timezone_name = _get_timezone_name()

        # Horas e minutos
        self._text(
            draw,
            hour,
            self.cy - R * 0.23,
            R * 0.32,
            C_WHITE,
            max_width=R * 1.50,
            style="bold"
        )

        # Segundos
        self._text(
            draw,
            seconds,
            self.cy + R * 0.04,
            R * 0.12,
            C_RED,
            max_width=R * 0.65,
            style="mono"
        )

        # Data
        self._text(
            draw,
            date_text,
            self.cy + R * 0.27,
            R * 0.075,
            C_GREY,
            max_width=R * 1.30,
            style="mono"
        )

        # Fuso horario
        self._text(
            draw,
            timezone_name,
            self.cy + R * 0.41,
            R * 0.055,
            C_GREY,
            max_width=R * 1.40,
            style="regular"
        )

    # ========================================================
    # VIDEO
    # ========================================================

    def get_video_frame(self):

        self._frame_time_ns = time.time_ns()

        now = datetime.datetime.fromtimestamp(
            self._frame_time_ns / 1_000_000_000
        )

        img = Image.new(
            "RGBA",
            (self.width, self.height),
            C_BG
        )

        draw = ImageDraw.Draw(img)

        self._draw_seconds_ring(draw, now)
        self._draw_hours_ring(draw)
        self._draw_digital(draw, now)

        arr = np.array(
            img,
            dtype=np.uint8
        )

        # RGBA para BGRA
        arr[:, :, :3] = arr[:, :, [2, 1, 0]]

        return arr.tobytes()

    # ========================================================
    # AUDIO: PIP SINCRONIZADO
    # ========================================================

    def get_audio_frame(self):

        if self._frame_time_ns is None:
            return self._silence

        count = self.spf
        sample_rate = self.sample_rate

        start_ns = self._frame_time_ns

        if self._last_audio_time_ns is not None:
            start_ns = max(
                start_ns,
                self._last_audio_time_ns
            )

        sample_index = np.arange(
            count,
            dtype=np.int64
        )

        offsets_ns = np.rint(
            sample_index * (
                1_000_000_000 / sample_rate
            )
        ).astype(np.int64)

        phase_ns = (
            (start_ns % 1_000_000_000)
            + offsets_ns
        ) % 1_000_000_000

        phase = phase_ns.astype(
            np.float64
        ) / 1_000_000_000

        samples = np.zeros(
            count,
            dtype=np.float32
        )

        mask = phase < PIP_DURATION

        if np.any(mask):

            t = phase[mask]
            envelope = np.ones_like(t)

            # Fade in
            fade_in = t < PIP_FADE

            envelope[fade_in] = (
                0.5
                - 0.5 * np.cos(
                    np.pi * t[fade_in] / PIP_FADE
                )
            )

            # Fade out
            fade_out = (
                t > PIP_DURATION - PIP_FADE
            )

            envelope[fade_out] = (
                0.5
                - 0.5 * np.cos(
                    np.pi
                    * (PIP_DURATION - t[fade_out])
                    / PIP_FADE
                )
            )

            tone = (
                self.pip_amplitude
                * np.sin(
                    2 * np.pi
                    * PIP_FREQUENCY
                    * t
                )
                * envelope
            )

            samples[mask] = tone.astype(
                np.float32
            )

        self._last_audio_time_ns = (
            start_ns
            + round(
                count * 1_000_000_000
                / sample_rate
            )
        )

        return np.concatenate(
            [samples, samples]
        ).tobytes()

    # ========================================================
    # AUDIO SAMPLES
    # ========================================================

    @property
    def audio_samples(self):
        return self.spf
