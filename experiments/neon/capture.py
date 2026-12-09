"""Drive a real PTY and turn its screen cells into PNG and plain captures."""

import argparse
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time

from PIL import Image, ImageDraw, ImageFont
import pyte


SAMPLE_PERIOD = 0.02
ACQUIRE_TTY = (
    "import fcntl,os,sys,termios; "
    "fcntl.ioctl(0,termios.TIOCSCTTY,0); os.execv(sys.argv[1],sys.argv[1:])"
)
COLORS = {
    "black": "#1a202c", "red": "#ff686f", "green": "#81dfb1", "brown": "#e6bc78",
    "blue": "#719df6", "magenta": "#ca92ff", "cyan": "#75e4eb", "white": "#dde7f9",
    "brightblack": "#687891", "brightred": "#ff8891", "brightgreen": "#a0f5c3",
    "brightbrown": "#ffe19b", "brightblue": "#a0b7ff", "brightmagenta": "#e2afff",
    "brightcyan": "#9df8ff", "brightwhite": "#ffffff",
}


def resize(fd, width, height):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))


def stats(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        usage = (int(raw[11]) + int(raw[12])) / os.sysconf("SC_CLK_TCK")
        with Path(f"/proc/{pid}/status").open() as stream:
            rss = next(int(line.split()[1]) for line in stream if line.startswith("VmRSS:"))
        return usage, rss
    except (OSError, StopIteration, ValueError, IndexError):
        return None, None


def color(name, default):
    if name in COLORS:
        return COLORS[name]
    if len(name) == 6 and all(char in "0123456789abcdefABCDEF" for char in name):
        return "#" + name
    return default


def paint(screen):
    fontpath = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
    font = ImageFont.truetype(fontpath, 15)
    bold = ImageFont.truetype(fontpath.replace("Mono.ttf", "Mono-Bold.ttf"), 15)
    pad, cw, ch = 19, 9, 19
    background, foreground = "#101725", "#e1e9f4"
    image = Image.new("RGB", (screen.columns * cw + 2 * pad, screen.lines * ch + 2 * pad), background)
    draw = ImageDraw.Draw(image)
    for y in range(screen.lines):
        row = screen.buffer[y]
        for x in range(screen.columns):
            data = row[x]
            fg, bg = color(data.fg, foreground), color(data.bg, background)
            if data.reverse:
                bg, fg = fg, bg
            box = pad + x * cw, pad + y * ch
            if bg != background:
                draw.rectangle((box[0], box[1], box[0] + cw - 1, box[1] + ch - 1), fill=bg)
            if len(data.data) == 1 and 0x2800 <= ord(data.data) <= 0x28ff:
                pattern = ord(data.data) - 0x2800
                for index, (column, dot_row) in enumerate(((0, 0), (0, 1), (0, 2), (1, 0),
                                                       (1, 1), (1, 2), (0, 3), (1, 3))):
                    if pattern & (1 << index):
                        dx, dy = box[0] + 1 + 4 * column, box[1] + 2 + 4 * dot_row
                        draw.ellipse((dx, dy, dx + 2, dy + 2), fill=fg)
            elif data.data and data.data != " ":
                draw.text((box[0], box[1] + 1), data.data, font=bold if data.bold else font, fill=fg)
    return image


def screenshot(screen, path):
    paint(screen).save(path.with_suffix(".png"))
    path.with_suffix(".txt").write_text("\n".join(line.rstrip() for line in screen.display) + "\n")


def trial(args):
    width, height = (int(part) for part in args.size.split("x"))
    master, slave = pty.openpty()
    read_trace, write_trace = os.pipe()
    resize(slave, width, height)
    before = termios.tcgetattr(slave)
    screen = pyte.Screen(width, height)
    stream = pyte.ByteStream(screen)
    for fd in (master, read_trace):
        os.set_blocking(fd, False)
    env = {**os.environ, "TERM": args.term, "PYTHONUNBUFFERED": "1"}
    for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "MOONRAKER_URL", "NO_COLOR", "PYTHONPATH"):
        env.pop(key, None)
    if args.term == "xterm-256color":
        env["COLORTERM"] = "truecolor"
    else:
        env.pop("COLORTERM", None)
    if args.no_color:
        env["NO_COLOR"] = "1"
    command = [args.python, args.launcher, "--seed", "42", "--scenario", args.scenario,
               "--fps", str(args.fps), "--theme", args.theme, "--trace-fd", str(write_trace)]
    if args.ascii:
        command.append("--ascii")
    start = time.monotonic()
    child = subprocess.Popen(
        [args.python, "-c", ACQUIRE_TTY, *command], stdin=slave, stdout=slave, stderr=slave,
        env=env, pass_fds=(write_trace,), start_new_session=True,
    )
    os.close(write_trace)
    rss_values, records = [], []
    trace_partial = b""
    output_bytes = 0
    first_at = keys_sent = resize_at = exit_at = signal_at = sent_at = next_sample = 0.0
    seen_at = 0.0
    raw_tail = b""
    before_action = ""
    previous_usage = None
    captured = False
    animation = []
    next_image = 0.0
    actions = args.step
    action_cursor = 0
    try:
        while time.monotonic() - start < max(8, args.duration + 5):
            now = time.monotonic()
            withheld = (first_at and args.reader_delay and
                        .3 <= now - first_at < .3 + args.reader_delay)
            descriptors = (read_trace,) if withheld else (master, read_trace)
            ready = select.select(descriptors, (), (), SAMPLE_PERIOD)[0]
            for fd in ready:
                try:
                    block = os.read(fd, 65536)
                except OSError as error:
                    if error.errno in (errno.EIO, errno.EAGAIN):
                        continue
                    raise
                if fd == master:
                    output_bytes += len(block)
                    raw_tail = (raw_tail + block)[-131072:]
                    stream.feed(block)
                    if not first_at and any(label in "".join(screen.display).upper() for label in ("SIM", "SYNTHETIC")):
                        first_at = time.monotonic()
                    if sent_at and not seen_at and args.visible and args.visible in "\n".join(screen.display):
                        seen_at = time.monotonic()
                elif block:
                    trace_partial += block
                    *lines, trace_partial = trace_partial.split(b"\n")
                    for line in lines:
                        try:
                            records.append(json.loads(line))
                        except ValueError:
                            continue
            now = time.monotonic()
            if now >= next_sample:
                usage, rss = stats(child.pid)
                if rss is not None:
                    rss_values.append(rss)
                    previous_usage = usage
                next_sample = now + SAMPLE_PERIOD
            if child.poll() is not None:
                exit_at = now
                break
            if first_at and args.key_hex and not keys_sent and now - first_at >= .35:
                before_action = "\n".join(screen.display)
                payload = bytes.fromhex(args.key_hex)
                os.write(master, payload)
                keys_sent = sent_at = now
            if first_at and action_cursor < len(actions) and now - first_at >= actions[action_cursor][0]:
                os.write(master, actions[action_cursor][1])
                action_cursor += 1
            if (args.animation and first_at and not signal_at and len(animation) < 40
                    and now >= next_image):
                animation.append(paint(screen).convert("P", palette=Image.Palette.ADAPTIVE, colors=160))
                next_image = now + .24
            if first_at and args.resize and not resize_at and now - first_at >= args.duration * .62:
                changed_width, changed_height = map(int, args.resize.split("x"))
                resize(slave, changed_width, changed_height)
                screen.resize(lines=changed_height, columns=changed_width)
                resize_at = now
            if not captured and first_at and now - first_at >= args.duration and not signal_at:
                if args.capture:
                    screenshot(screen, Path(args.capture))
                captured = True
                signal_at = time.monotonic()
                if args.quit == "key":
                    os.write(master, bytes.fromhex(args.quit_hex))
                else:
                    child.send_signal(getattr(signal, "SIG" + args.quit.upper()))
            if signal_at and now - signal_at > 2.2:
                break
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
        if not exit_at:
            exit_at = time.monotonic()
        # Exit can race the final PTY read. Collect queued teardown bytes before
        # checking the alternate-screen marker without waiting for the open slave.
        for _ in range(16):
            if not select.select((master,), (), (), 0)[0]:
                break
            try:
                block = os.read(master, 65536)
            except OSError as error:
                if error.errno not in (errno.EIO, errno.EAGAIN):
                    raise
                break
            if not block:
                break
            output_bytes += len(block)
            raw_tail = (raw_tail + block)[-131072:]
        after = termios.tcgetattr(slave)
        if args.capture and not captured:
            screenshot(screen, Path(args.capture))
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
        for fd in (master, slave, read_trace):
            os.close(fd)

    def duration_after(event, timestamp):
        eligible = [record["ns"] / 1e9 - timestamp for record in records
                    if record.get("event") == event and record.get("ns", 0) / 1e9 >= timestamp]
        return round(min(eligible) * 1000, 3) if timestamp and eligible else None

    if args.animation and animation:
        animation[0].save(args.animation, save_all=True, append_images=animation[1:],
                          duration=240, loop=0, optimize=True)
    return {
        "size": args.size, "scenario": args.scenario, "fps_configured": args.fps,
        "elapsed_s": round(exit_at - start, 4),
        "start_ms": round((first_at - start) * 1000, 3) if first_at else None,
        "input_handled_ms": duration_after("input", sent_at),
        "input_visible_ms": round((seen_at - sent_at) * 1000, 3)
        if seen_at and args.visible not in before_action else None,
        "resize_handled_ms": duration_after("resize", resize_at),
        "exit_ms": round((exit_at - signal_at) * 1000, 3) if signal_at else None,
        "rss_samples": len(rss_values), "peak_rss_kib": max(rss_values, default=0),
        "cpu_s": previous_usage,
        "output_bytes": output_bytes, "frames": sum(item.get("event") == "frame" for item in records),
        "terminal_restored": before == after, "alternate_exited": b"\x1b[?1049l" in raw_tail,
        "exit": child.returncode, "synthetic_seen": bool(first_at),
        "mock_requests": sum(item.get("event") == "submit" for item in records),
        "mock_sizes": [item.get("size") for item in records if item.get("event") == "submit"],
        "animation_frames": len(animation),
        "capture_completed": captured,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python")
    parser.add_argument("launcher")
    parser.add_argument("--size", default="120x36")
    parser.add_argument("--scenario", default="ready")
    parser.add_argument("--theme", default="neon")
    parser.add_argument("--term", default="xterm-256color")
    parser.add_argument("--ascii", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--fps", type=int, default=5)
    parser.add_argument("--duration", type=float, default=1.7)
    parser.add_argument("--key-hex")
    parser.add_argument("--visible")
    parser.add_argument("--reader-delay", type=float, default=0, help="timed PTY reader pause after startup")
    parser.add_argument("--resize")
    parser.add_argument("--quit", choices=("key", "int", "term"), default="key")
    parser.add_argument("--quit-hex", default="71")
    parser.add_argument("--capture")
    parser.add_argument("--animation")
    parser.add_argument("--step", action="append", default=[], metavar="SECONDS:HEX")
    parser.add_argument("--single-cpu", action="store_true")
    args = parser.parse_args()
    try:
        args.step = sorted((float(offset), bytes.fromhex(payload))
                           for offset, payload in (item.split(":", 1) for item in args.step))
    except ValueError:
        parser.error("--step expects SECONDS:HEX")
    if args.single_cpu:
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    data = trial(args)
    print(json.dumps(data, sort_keys=True))
    return 0 if data["synthetic_seen"] and data["terminal_restored"] and data["capture_completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
