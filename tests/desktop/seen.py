"""Print what the tests saw on the screen into the log, as text: that's the
one place it can be looked at from anywhere. `python seen.py log.txt folder`
turns it back into pictures."""
import base64
import io
import re
import sys
from pathlib import Path

LINE = 180


def show(folder: Path) -> None:
    from PIL import Image
    for p in sorted(folder.glob("*.png")):
        img = Image.open(p).convert("RGB")
        img.thumbnail((1300, 1300))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        text = base64.b64encode(buf.getvalue()).decode("ascii")
        print(f"SEEN {p.stem}")
        for i in range(0, len(text), LINE):
            print("SEEN: " + text[i:i + LINE])
        print("SEEN.")


def back(log: Path, folder: Path) -> None:
    name, text = "", ""
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if m := re.search(r"SEEN ([\w -]+)$", line):
            name, text = m.group(1), ""
        elif m := re.search(r"SEEN: (\S+)$", line):
            text += m.group(1)
        elif re.search(r"SEEN\.$", line) and name:
            (folder / f"{name}.jpg").write_bytes(base64.b64decode(text))
            print(folder / f"{name}.jpg")


if __name__ == "__main__":
    back(Path(sys.argv[1]), Path(sys.argv[2])) if len(sys.argv) > 2 else show(Path(__file__).with_name("seen"))
