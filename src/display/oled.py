"""SH1106 128x64 I2C OLED output for the puzzle-rig session state."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


WIDTH = 128
HEIGHT = 64
DATA_CHUNK = 16
SH1106_COLUMN_OFFSET = 2
FONT_CANDIDATES = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
)


def _font(size: int):
    for path in FONT_CANDIDATES:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _fit_font(lines: list[str], maximum_width: int, maximum_height: int):
    for size in range(34, 7, -1):
        font = _font(size)
        boxes = [font.getbbox(line or " ") for line in lines]
        widths = [box[2] - box[0] for box in boxes]
        heights = [box[3] - box[1] for box in boxes]
        if max(widths) <= maximum_width and sum(heights) + max(0, len(lines) - 1) * 3 <= maximum_height:
            return font, boxes
    font = _font(8)
    return font, [font.getbbox(line or " ") for line in lines]


def render_text(text: str, flip: bool = False) -> bytes:
    """Render one or two centred lines and return SH1106 page-formatted bytes."""
    lines = text.splitlines()[:2] or [""]
    image = Image.new("1", (WIDTH, HEIGHT), 0)
    draw = ImageDraw.Draw(image)
    font, boxes = _fit_font(lines, WIDTH - 4, HEIGHT - 4)
    heights = [box[3] - box[1] for box in boxes]
    total_height = sum(heights) + max(0, len(lines) - 1) * 3
    y = (HEIGHT - total_height) // 2
    for line, box, line_height in zip(lines, boxes, heights):
        line_width = box[2] - box[0]
        draw.text(((WIDTH - line_width) // 2 - box[0], y - box[1]), line, font=font, fill=1)
        y += line_height + 3
    if flip:
        image = image.transpose(Image.Transpose.ROTATE_180)
    packed = bytearray()
    for page in range(HEIGHT // 8):
        for column in range(WIDTH):
            value = 0
            for bit in range(8):
                if image.getpixel((column, page * 8 + bit)):
                    value |= 1 << bit
            packed.append(value)
    return bytes(packed)


class OLEDSessionRenderer:
    """Translate dashboard session states into readable OLED frames."""

    def __init__(self, result_hold_s: float = 20, notice_s: float = 2.4, flip: bool = False):
        self.result_hold_s = max(0, result_hold_s)
        self.notice_s = max(0, notice_s)
        self.flip = flip
        self._key = None
        self._changed = 0.0

    @staticmethod
    def _timer(elapsed_s) -> str:
        seconds = min(5999, max(0, int(elapsed_s or 0)))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def render(self, session: dict, now: float) -> dict:
        state = session["state"]
        key = (
            state,
            session.get("started_at"),
            session.get("stopped_at"),
            session.get("message"),
            session.get("feedback_revision", 0),
        )
        if key != self._key:
            self._key = key
            self._changed = now
        age = max(0, now - self._changed)
        message = session.get("message", "").lower()
        verification = session.get("verification") or {}

        mode = "message"
        if state in {"running", "verifying_stop", "saving_complete"}:
            text, mode = self._timer(session.get("elapsed_s")), "timer"
            if state == "running" and age < self.notice_s:
                if "next player" in message:
                    text, mode = "NEXT\nPLAYER", "handoff"
                elif "incomplete" in message:
                    text, mode = "NOT\nDONE", "notice"
                elif any(word in message for word in ("fail", "error", "not ready", "cannot")):
                    text, mode = "ERROR", "notice"
        elif state == "complete" and verification.get("state") == "error":
            text = "ERROR"
        elif state == "complete" and age < self.result_hold_s:
            text, mode = f"DONE\n{self._timer(session.get('elapsed_s'))}", "final_time"
        elif state == "validating_start":
            text = "CHECKING"
        elif state == "saving_abandoned":
            text = "SAVING"
        else:
            if "timed out" in message and age < self.result_hold_s:
                text = "TIME\nOUT"
            elif "could not be saved" in message:
                text = "SAVE\nERROR"
            elif verification.get("state") == "complete":
                text = "RESET\nPUZZLE"
            else:
                text = "START\nPUZZLE"

        return {"text": text, "colon": False, "mode": mode, "buffer": render_text(text, self.flip)}


class SH1106OLED:
    """Minimal SH1106 I2C driver using lgpio; the display owns no GPIO input."""

    def __init__(self, bus: int = 1, address: int = 0x3C, contrast: int = 0x7F):
        import lgpio

        self.io = lgpio
        self.handle = lgpio.i2c_open(bus, address)
        self._last_frame = None
        try:
            self._command(
                0xAE, 0x20, 0x10, 0xB0, 0xC8, 0x00, 0x10, 0x40, 0xA1, 0xA6,
                0xA8, 0x3F, 0xA4, 0xD3, 0x00, 0xD5, 0xF0, 0xD9, 0x22,
                0xDA, 0x12, 0xDB, 0x20, 0x8D, 0x14,
            )
            self._command(0x81, min(255, max(0, int(contrast))))
            self.show(bytes(WIDTH * HEIGHT // 8))
            self._command(0xAF)
        except Exception:
            self.io.i2c_close(self.handle)
            raise

    def _command(self, *values: int) -> None:
        self.io.i2c_write_device(self.handle, bytes([0x00, *values]))

    def _data(self, values: bytes) -> None:
        for start in range(0, len(values), DATA_CHUNK):
            self.io.i2c_write_device(self.handle, bytes([0x40]) + values[start:start + DATA_CHUNK])

    def show(self, frame: bytes) -> None:
        if len(frame) != WIDTH * HEIGHT // 8:
            raise ValueError("SH1106 frame must contain exactly 1024 bytes")
        if frame == self._last_frame:
            return
        for page in range(HEIGHT // 8):
            self._command(0xB0 + page, SH1106_COLUMN_OFFSET, 0x10)
            self._data(frame[page * WIDTH:(page + 1) * WIDTH])
        self._last_frame = frame

    def clear(self) -> None:
        self.show(bytes(WIDTH * HEIGHT // 8))

    def close(self) -> None:
        try:
            self.clear()
            self._command(0xAE)
        finally:
            self.io.i2c_close(self.handle)
